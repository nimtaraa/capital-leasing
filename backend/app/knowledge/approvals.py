"""Admin-only production approvals. No work is started until confirmation."""

import json
import logging
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from app.knowledge.development import skip_reason
from app.knowledge.service import Branch, Review
from app.knowledge.validity import Period, ReviewError, expiry, extracted, sensitive

logger = logging.getLogger(__name__)


class Edit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    approved_text: str | None = Field(None, max_length=60000)
    category: str | None = Field(None, pattern='^[a-z_]{2,50}$')
    branches: list[Branch] = Field(default_factory=list, max_length=200)


class Batch(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    action: Literal['approve', 'reject', 'renew', 'retry'] = 'approve'
    document_ids: list[PositiveInt] = Field(min_length=1, max_length=1000)
    reviewer: str | None = Field(None, min_length=2, max_length=80)
    period: Period = 'default'
    edit: Edit | None = None
    confirmed: bool = False

    @model_validator(mode='after')
    def validate_edit(self):
        self.document_ids = list(dict.fromkeys(self.document_ids))
        if self.edit and (len(self.document_ids) != 1 or self.action != 'approve'):
            raise ValueError('Edits apply to a single approval only.')
        return self


def failure(exc):
    if isinstance(exc, ReviewError):
        return exc.status, str(exc)
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 429:
            return 429, 'Gemini rate limit reached. Wait and retry failed documents.'
        if code in (400, 401, 403, 404):
            return (
                502,
                'Gemini rejected the request. Check the API key and embedding model access.',
            )
        return 502, f'Gemini returned HTTP {code}. Retry later.'
    if isinstance(exc, httpx.HTTPError):
        return 502, 'Could not reach Gemini. Check connectivity and retry.'
    return 503, 'Knowledge operation failed. Check PostgreSQL and the backend logs.'


DOCS = """
SELECT d.*,s.source_url,s.source_type,s.trust_level,s.status AS source_status,
 NOT EXISTS(SELECT 1 FROM knowledge_documents n WHERE n.source_id=d.source_id
 AND n.version>d.version) AS latest,
 EXISTS(SELECT 1 FROM knowledge_chunks c WHERE c.document_id=d.id
 AND c.embedding_model=:model) AS embedded,
 d.effective_until <= now() AS expired
FROM knowledge_documents d JOIN knowledge_sources s ON s.id=d.source_id
"""

SOURCE_WARNINGS = {
    'historical_or_report': 'Historical reports are excluded from publication.',
    'untrusted_source': 'The source is outside the trusted website list.',
    'non_html': 'Review the PDF text and page references individually.',
    'manual_review_only': 'This category needs individual review.',
    'other_company_page': 'Check the relevance and date of this company page.',
    'invalid_length': 'Check the length of the extracted text.',
}


def warning(d, settings):
    if not d['latest']:
        return 'Superseded by a newer version'
    reason = skip_reason(d, settings.knowledge_allowed_domains.split(','))
    if reason:
        return SOURCE_WARNINGS[reason]
    if d['source_status'] != 'ok' or d['expired']:
        return 'Check the source and validity dates.'
    flags = d['metadata'].get('review', [])
    if any(
        flag.startswith('Check ') or 'conflict' in flag.lower() or 'against document' in flag
        for flag in flags
    ):
        return 'Conflicting values. Compare sources before approving.'
    if any('changed version' in flag.lower() for flag in flags):
        return 'Compare with the previous version'
    return ''


def summary(d, settings):
    status = d['approval_status']
    failed = d['metadata'].get('approval_failure') if status == 'pending_review' else None
    text = d['metadata'].get('approved_text') or extracted(d['clean_content'])
    return {
        'id': d['id'],
        'title': d['title'],
        'category': d['category'],
        'source_url': d['source_url'],
        'status': 'expired' if status == 'approved' and d['expired'] else status,
        'embedded': d['embedded'],
        'expires': d['effective_until'],
        'version': d['version'],
        'warning': warning(d, settings) if status == 'pending_review' else '',
        'sensitive': sensitive(d, d['category'], text),
        'failure': failed and failed['message'],
    }


async def documents(k, ids=None):
    sql = DOCS
    params = {'model': k.s.embedding_model}
    if ids is not None:
        sql += ' WHERE d.id=ANY(CAST(:ids AS bigint[]))'
        params['ids'] = ids
    return await k.db.rows(sql + ' ORDER BY d.id', **params)


def prepare(d, batch, settings, now):
    """Build the exact approval/renewal used by both the dry run and the worker."""
    status = d['approval_status']
    if batch.action == 'reject':
        if status != 'pending_review':
            raise ReviewError('Only pending documents can be rejected.')
        return None, None
    if not d['latest']:
        raise ReviewError('A newer version exists.')
    if batch.action == 'renew':
        if status not in ('approved', 'expired') or not d['embedded']:
            raise ReviewError('Renew a previously approved, embedded document.')
        text = d['metadata'].get('approved_text')
        if not text:
            raise ReviewError('Review the missing approved text before renewal.')
        limited = sensitive(d, d['category'], text)
        return None, expiry(settings, now, limited, batch.period)
    if status != 'pending_review':
        raise ReviewError('Already processed. Select a pending document.')
    edit = batch.edit
    period = batch.period
    if batch.action == 'retry':
        previous = d['metadata'].get('approval_failure')
        if not previous:
            raise ReviewError('No failed approval to retry.')
        if previous['edit'] is not None:
            edit = Edit.model_validate(previous['edit'])
        period = previous['period']
    elif not edit and d['metadata'].get('approval_failure'):
        raise ReviewError('Use Retry Failed or open the saved draft in Preview.')
    reason = warning(d, settings)
    if reason and (
        not edit
        or skip_reason(d, settings.knowledge_allowed_domains.split(','))
        in ('historical_or_report', 'untrusted_source')
    ):
        raise ReviewError(reason)
    review = Review(
        reviewer=batch.reviewer,
        period=period,
        conflicts_checked=True,
        **(edit or Edit()).model_dump(),
    )
    resolved = review.resolve(d, settings, now)
    return review, resolved.expires


async def plan(k, batch):
    rows = {d['id']: d for d in await documents(k, batch.document_ids)}
    now = datetime.now(UTC)
    results, work = [], []
    for id in batch.document_ids:
        d = rows.get(id)
        item = {'id': id, 'title': d['title'] if d else 'Missing document', 'status': 'queued'}
        results.append(item)
        try:
            if not d:
                raise ReviewError('Document not found.')
            review, end = prepare(d, batch, k.s, now)
            if batch.action != 'reject':
                item['expires'] = end
                if end and (end - now).days <= 7:
                    item['notice'] = 'Short validity. Verify current terms.'
            work.append((item, review, end, d['updated_at']))
        except ReviewError as exc:
            item.update(status='skipped', message=str(exc))
    report = {
        'id': str(uuid4()),
        'action': batch.action,
        'running': False,
        'total': len(results),
        'successful': 0,
        'failed': 0,
        'skipped': len(results) - len(work),
        'items': results,
    }
    return report, work


async def update_status(k, batch, id, end, updated):
    if batch.action == 'reject':
        changes = "approval_status='rejected',metadata=metadata-'approval_failure'"
        condition = "approval_status='pending_review'"
        params = {}
    else:
        changes = """approval_status='approved',effective_until=:end,
            metadata=metadata || cast(:meta AS jsonb)"""
        condition = """approval_status IN ('approved','expired') AND NOT EXISTS (
            SELECT 1 FROM knowledge_documents n WHERE n.source_id=d.source_id AND n.version>d.version)"""
        params = {
            'end': end,
            'meta': json.dumps(
                {
                    'validity': 'never' if end is None else 'dated',
                    'renewed_by': batch.reviewer or k.s.knowledge_reviewer,
                    'renewed_at': datetime.now(UTC).isoformat(),
                }
            ),
        }
    if not await k.db.rows(
        f"""UPDATE knowledge_documents d SET {changes},updated_at=now()
        WHERE d.id=:id AND updated_at=:updated AND {condition} RETURNING id""",
        id=id,
        updated=updated,
        **params,
    ):
        raise ReviewError('Status changed. Refresh and try again.', 409)


async def remember_failure(k, review, id, message):
    # Keep the exact edit for retries. Never replace a reviewed summary with raw text.
    edit = review.model_dump(include={'category', 'approved_text', 'branches'})
    if not any(edit.values()):
        edit = None
    data = {'approval_failure': {'message': message, 'period': review.period, 'edit': edit}}
    await k.db.rows(
        """UPDATE knowledge_documents SET metadata=metadata || cast(:data AS jsonb)
        WHERE id=:id AND approval_status='pending_review'""",
        id=id,
        data=json.dumps(data),
    )


async def run_batch(k, batch, report, work):
    # One batch per worker. Provider requests happen outside the DB transaction.
    try:
        async with k.lock:
            for item, review, end, updated in work:
                item['status'] = 'processing'
                try:
                    if review:
                        item['chunks'] = await k.index(item['id'], review)
                    else:
                        await update_status(k, batch, item['id'], end, updated)
                    item['status'] = 'successful'
                except Exception as exc:  # noqa: BLE001 - isolate each item in a partial batch
                    code, message = failure(exc)
                    logger.warning('Approval document=%d error=%s', item['id'], type(exc).__name__)
                    item.update(status='skipped' if code == 409 else 'failed', message=message)
                    if review and code not in (409, 422):
                        try:
                            await remember_failure(k, review, item['id'], message)
                        except Exception as err:  # noqa: BLE001 - a failed audit write must not stall the job
                            logger.warning(
                                'Retry record unavailable document=%d error=%s',
                                item['id'],
                                type(err).__name__,
                            )
                            item['message'] += (
                                ' Retry record unavailable. Select the document again.'
                            )
                report[item['status']] += 1
    finally:
        report['running'] = False
