import asyncio
import json
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Search(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=1200)
    category: str = Field(default='', pattern='^[a-z_]{0,50}$')


class Transfer(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    department: Literal['general', 'leasing', 'auto_loan', 'fixed_deposit']
    reason: str = Field(min_length=1, max_length=120)
    summary: str = Field(default='', max_length=300)


REGISTRY = {
    'search_knowledge': (Search, 'Find approved information when provided evidence is incomplete.'),
    'transfer_to_human': (Transfer, 'Suggest officer assistance. This does not connect a call.'),
}


def declarations():
    result = []
    for name, (schema, description) in REGISTRY.items():
        fields = schema.model_json_schema()
        props = {
            k: {a: b for a, b in v.items() if a in ('type', 'enum')}
            for k, v in fields['properties'].items()
        }
        result.append(
            dict(
                name=name,
                description=description,
                parameters={'type': 'object', 'properties': props, 'required': fields['required']},
            )
        )
    return result


class Executor:
    def __init__(self, s, k):
        self.s, self.k = s, k
        self.cache = {}
        self.suggestion = None
        self.calls = []
        self.usage = {'input_tokens': 0, 'output_tokens': 0}
        self.timings = {'tool_ms': 0, 'retrieval_ms': 0}
        self.evidence = {}

    async def search(self, query, category=''):
        key = (query.strip().lower(), category)
        if key not in self.cache:
            start = perf_counter()
            async with asyncio.timeout(self.s.tool_timeout_seconds):
                rows = await self.k.search(query, category)
            self.timings['retrieval_ms'] += round((perf_counter() - start) * 1000)
            self.cache[key] = rows
            for row in rows:
                self.evidence[(row['document_id'], row.get('chunk_index'))] = row
        return self.cache[key]

    async def execute(self, name, args):
        start = perf_counter()
        self.calls.append(name if name in REGISTRY else 'unknown')
        try:
            if name not in REGISTRY:
                return {'error': 'unknown_tool'}
            if len(json.dumps(args, ensure_ascii=False)) > self.s.max_tool_argument_length:
                return {'error': 'invalid_arguments'}
            obj = REGISTRY[name][0].model_validate(args)
            if isinstance(obj, Transfer):
                self.suggestion = self.suggestion or obj
                return {'status': 'confirmation_required'}
            rows = await self.search(obj.query, obj.category)
            return {'found': bool(rows), 'results': rows}
        except ValidationError:
            return {'error': 'invalid_arguments'}
        except Exception:
            return {'error': 'unavailable'}
        finally:
            self.timings['tool_ms'] += round((perf_counter() - start) * 1000)
