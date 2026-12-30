from collections.abc import Sequence
from pathlib import Path

import httpx

from app.core.config import Settings
from app.core.errors import ProviderError
from app.models.call import Message


class GeminiBrainProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client
        self.prompt = (Path(__file__).resolve().parents[2] / 'prompts/system_si.txt').read_text(
            encoding='utf-8'
        )

    async def think(self, history: Sequence[Message], text: str, context: str) -> str:
        if not self.settings.gemini_api_key or not self.settings.gemini_model:
            raise ProviderError('Brain provider is not configured')
        contents = [
            {
                'role': 'model' if message.role == 'assistant' else 'user',
                'parts': [{'text': message.text}],
            }
            for message in history
        ]
        contents.append({'role': 'user', 'parts': [{'text': text}]})
        try:
            response = await self.client.post(
                f'https://generativelanguage.googleapis.com/v1beta/models/{self.settings.gemini_model}:generateContent',
                headers={'x-goog-api-key': self.settings.gemini_api_key},
                json={
                    'systemInstruction': {
                        'parts': [{'text': self.prompt + '\nOffice status: ' + context}]
                    },
                    'contents': contents,
                },
            )
            response.raise_for_status()
            candidate = response.json()['candidates'][0]
            if candidate.get('finishReason') != 'STOP':
                raise ValueError()
            reply = ''.join(
                part.get('text', '') for part in candidate['content']['parts'] if not part.get('thought')
            ).strip()
            if not reply:
                raise ValueError()
            return reply
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            raise ProviderError('Brain request failed or returned no complete reply') from None

    async def grounded(self, history, text, evidence, tools):
        import json

        from app.tools.registry import declarations

        s = self.settings
        if not s.gemini_model or not s.gemini_api_key:
            raise ProviderError('Missing Gemini configuration')
        contents = [
            {'role': 'model' if m.role == 'assistant' else 'user', 'parts': [{'text': m.text}]}
            for m in history
        ]
        contents.append(
            {
                'role': 'user',
                'parts': [
                    {'text': json.dumps({'question': text, 'evidence': evidence}, ensure_ascii=False)}
                ],
            }
        )
        seen = set()
        for step in range(s.max_tool_rounds + 1):
            payload = {
                'contents': contents,
                'systemInstruction': {'parts': [{'text': self.prompt + ' Evidence mode.'}]},
            }
            if step < s.max_tool_rounds:
                # Handoff and consent are handled before a knowledge question reaches Gemini.
                search = [tool for tool in declarations() if tool['name'] == 'search_knowledge']
                payload['tools'] = [{'functionDeclarations': search}]
            response = await self.client.post(
                f'https://generativelanguage.googleapis.com/v1beta/models/{s.gemini_model}:generateContent',
                headers={'x-goog-api-key': s.gemini_api_key},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            usage = data.get('usageMetadata', {})
            tools.usage['input_tokens'] += usage.get('promptTokenCount', 0)
            tools.usage['output_tokens'] += usage.get('candidatesTokenCount', 0)
            candidate = data['candidates'][0]
            if candidate.get('finishReason') != 'STOP':
                raise ProviderError('Incomplete')
            model = candidate['content']
            parts = model['parts']
            calls = [p['functionCall'] for p in parts if 'functionCall' in p]
            if not calls:
                return ''.join(p.get('text', '') for p in parts if not p.get('thought')).strip()
            if step == s.max_tool_rounds or len(calls) + len(tools.calls) > s.max_tool_calls:
                raise ProviderError('Tool limit')
            contents.append(model)
            results = []
            for call in calls:
                name = call['name']
                cid = call.get('id')
                if (
                    not isinstance(name, str)
                    or len(name) > 64
                    or (
                        cid is not None
                        and (not isinstance(cid, str) or not cid or len(cid) > 128 or cid in seen)
                    )
                ):
                    raise ProviderError('Invalid tool call')
                result = {'name': name, 'response': await tools.execute(name, call.get('args', {}))}
                if cid:
                    seen.add(cid)
                    result['id'] = cid
                results.append({'functionResponse': result})
            contents.append({'role': 'user', 'parts': results})
        raise ProviderError('Tool limit')
