from collections.abc import Sequence
from pathlib import Path

import httpx

from app.core.config import Settings
from app.core.errors import ProviderError
from app.models.call import Message


class GeminiBrainProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client
        self.prompt = (Path(__file__).resolve().parents[2] / 'prompts/system_si.txt').read_text(encoding='utf-8')

    async def think(self, history: Sequence[Message], text: str, context: str) -> str:
        if not self.settings.gemini_api_key or not self.settings.gemini_model:
            raise ProviderError('Brain provider is not configured')
        contents = [
            {'role': 'model' if message.role == 'assistant' else 'user',
             'parts': [{'text': message.text}]} for message in history
        ]
        contents.append({'role': 'user', 'parts': [{'text': text}]})
        try:
            response = await self.client.post(
                f'https://generativelanguage.googleapis.com/v1beta/models/{self.settings.gemini_model}:generateContent',
                headers={'x-goog-api-key': self.settings.gemini_api_key},
                json={'systemInstruction': {'parts': [{'text': self.prompt + '\nOffice status: ' + context}]},
                      'contents': contents, 'generationConfig': {'temperature': 0.2}},
            )
            response.raise_for_status()
            candidate = response.json()['candidates'][0]
            if candidate.get('finishReason') != 'STOP':
                raise ValueError()
            reply = ''.join(part.get('text', '') for part in candidate['content']['parts']
                            if not part.get('thought')).strip()
            if not reply:
                raise ValueError()
            return reply
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            raise ProviderError('Brain request failed or returned no complete reply') from None
