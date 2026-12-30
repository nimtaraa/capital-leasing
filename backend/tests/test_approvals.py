"""Isolated tests. No live Gemini requests or edits to the configured application DB."""

import json
import os
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.knowledge.approvals import Batch, prepare, warning
from app.knowledge.service import Knowledge, Review
from app.knowledge.validity import ReviewError, expiry
from app.main import create_app

NOW = datetime(2028, 2, 29, 12, tzinfo=UTC)
ADMIN = {'X-Admin-Key': 'local-test'}
KB = '/admin/knowledge/'
BODY = 'A list of things that you may need to bring to the branch for your application.'


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        admin_api_key='local-test',
        knowledge_enabled=True,
        human_transfer_enabled=False,
        database_url='',
        gemini_api_key='fake',
        gemini_model='fake',
        knowledge_expiry_days=365,
        knowledge_sensitive_days=7,
    )


def doc(**values):
    return dict(
        {
            'id': 1,
            'version': 1,
            'clean_content': '0%\nSkip to main content\n' + BODY,
            'title': 'Vehicle loans',
            'source_url': 'https://www.capitalleasing.lk/auto-loan/',
            'source_type': 'html',
            'trust_level': 'official',
            'source_status': 'ok',
            'category': 'auto_loans',
            'approval_status': 'pending_review',
            'latest': True,
            'metadata': {},
            'updated_at': NOW,
            'expired': False,
            'effective_until': None,
            'embedded': False,
        },
        **values,
    )


@pytest.mark.parametrize('period', ['1', '2', '3', '5'])
def test_years(settings, period):
    assert expiry(settings, NOW, False, period) == datetime(
        2028 + int(period), 2, 28, 12, tzinfo=UTC
    )


def test_durations_and_fallbacks(settings):
    review = Review(conflicts_checked=True)
    resolved = review.resolve(doc(), settings, NOW)
    assert resolved.reviewer == 'Admin' and resolved.category == 'auto_loans'
    assert resolved.approved_text == BODY
    assert resolved.expires == NOW + timedelta(days=365)
    settings.knowledge_expiry_days = 120
    assert review.resolve(doc(), settings, NOW).expires == NOW + timedelta(days=120)
    assert expiry(settings, NOW, False, 'never') is None
    with pytest.raises(ReviewError, match='future'):
        expiry(settings, NOW, False, explicit=NOW)
    with pytest.raises(ReviewError, match='7 days'):
        expiry(settings, NOW, True, explicit=NOW + timedelta(days=9))
    with pytest.raises(ReviewError, match='Confirm'):
        Review().resolve(doc(), settings, NOW)
    with pytest.raises(ValidationError):
        Batch(document_ids=[1, 2], edit={'approved_text': BODY})


@pytest.mark.parametrize(
    'body',
    [
        'Processing fees apply',
        'Interest is 10%',
        'Exchange rate',
        'ගාස්තු පරීක්ෂා කරන්න',
        'Discounts valid until Friday',
    ],
)
def test_sensitive(settings, body):
    end = (
        Review(period='never', conflicts_checked=True)
        .resolve(doc(clean_content=body), settings, NOW)
        .expires
    )
    assert end == NOW + timedelta(days=7)
    _, end = prepare(
        doc(category='fixed_deposits'), Batch(document_ids=[1], period='5'), settings, NOW
    )
    assert end == NOW + timedelta(days=7)


def test_review_flags(settings):
    assert warning(doc(latest=False), settings)
    assert warning(doc(source_type='pdf'), settings)
    assert warning(doc(category='historical_reports'), settings)
    assert warning(doc(trust_level='unknown'), settings)
    d = doc(metadata={'review': ['Check fee against document 3']})
    with pytest.raises(ReviewError, match='Conflicting'):
        prepare(d, Batch(document_ids=[1]), settings, NOW)
    review, _ = prepare(d, Batch(document_ids=[1], edit={'approved_text': BODY}), settings, NOW)
    assert review.approved_text == BODY


def test_api(settings):
    with TestClient(create_app(settings)) as c:
        k = c.app.state.knowledge
        k.db = AsyncMock()
        k.db.rows.return_value = [doc()]
        k.index = AsyncMock(return_value=2)
        data = {'document_ids': [1, 1, 2], 'period': 'never'}
        assert c.get(KB + 'dashboard').status_code == 403
        assert c.post(KB + 'bulk-jobs', json=data).status_code == 403
        c.headers.update(ADMIN)
        assert c.get(KB + 'dashboard').json()['documents'][0]['warning'] == ''
        response = c.post(KB + 'bulk-preview', json=data).json()
        assert response['total'] == 2 and response['skipped'] == 1
        assert response['items'][0]['expires'] is None
        assert c.post(KB + 'bulk-jobs', json=data).status_code == 422
        k.index.assert_not_awaited()
        data['confirmed'] = True
        k.approval_job = {'running': True}
        assert c.post(KB + 'bulk-jobs', json=data).status_code == 409
        k.approval_job = None
        assert c.post(KB + 'bulk-jobs', json=data).status_code == 202
        report = c.get(KB + 'bulk-jobs/latest').json()
        assert not report['running'] and report['successful'] == 1
        k.index.assert_awaited_once()
        k.index.side_effect = ReviewError('Expiry exceeds 7 days.')
        r = c.post(KB + 'documents/1/approve', json={'conflicts_checked': True})
        assert r.status_code == 422 and '7 days' in r.json()['detail']
        k.db.rows.return_value = []
        r = c.get('/health/ready')
        assert r.status_code == 503 and 'No active embeddings' in r.json()['detail']
        k.db.rows.return_value = [{'id': 1}]
        assert c.get('/health/ready').status_code == 200


def test_quota_retry(settings, monkeypatch):
    import asyncio

    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, 'sleep', sleep)
    calls = []

    def respond(req):
        calls.append(req)
        if len(calls) < 3:
            return httpx.Response(429, headers={'Retry-After': '4'})
        return httpx.Response(200, json={'embedding': {'values': [1.0] * 768}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            k = Knowledge(settings, None, client)
            assert len(json.loads(await k.embed_document(BODY))) == 768

    asyncio.run(run())
    assert len(calls) == 3 and sleep.await_count == 2
    sleep.assert_awaited_with(4)


@pytest.mark.skipif(
    not os.getenv('CAPITAL_TEST_DATABASE_URL'), reason='Requires disposable pgvector database'
)
def test_batch_postgres(settings):
    import asyncio
    import runpy
    from contextlib import asynccontextmanager

    from sqlalchemy.engine import make_url

    from app.database import Database
    from app.knowledge.approvals import documents, plan, run_batch
    from app.knowledge.crawler import ROOT

    async def run():
        url = os.environ['CAPITAL_TEST_DATABASE_URL']
        assert make_url(url).database.endswith('_test')
        schema = 'approval_' + uuid4().hex
        settings.database_url = url
        db = Database(settings)
        try:
            await db.rows('CREATE SCHEMA ' + schema)
            async with db.transaction() as q:
                await q.rows('SET LOCAL search_path TO ' + schema + ',public')
                for sql in runpy.run_path('migrations/versions/001_initial.py')['DDL'].split(';'):
                    if sql.strip() and 'CREATE EXTENSION' not in sql:
                        await q.rows(sql)

                @asynccontextmanager
                async def tx():
                    yield q

                q.transaction = tx
                k = Knowledge(settings, q, None)
                vector = json.dumps([1.0] * 768)
                k.embed = AsyncMock(return_value=vector)
                for path in ['auto-loan/', 'fixed-deposits/', 'contact-us/', 'locations/']:
                    await k.stage(ROOT + path, path, BODY, False)

                async def batch(ids, action='approve', **options):
                    b = Batch(document_ids=ids, confirmed=True, action=action, **options)
                    report, work = await plan(k, b)
                    await run_batch(k, b, report, work)
                    return report

                k.embed.side_effect = [ReviewError('Provider unavailable.', 502), vector]
                r = await batch([1, 2, 2, 99], period='never')
                assert (r['successful'], r['failed'], r['skipped']) == (1, 1, 1)
                a, b, *_ = await documents(k)
                assert a['metadata']['approval_failure']['period'] == 'never'
                assert b['effective_until'] is not None
                k.embed.side_effect = None
                assert (await batch([1], 'retry'))['successful'] == 1
                assert (await batch([1]))['skipped'] == 1
                assert (await batch([3], 'reject'))['successful'] == 1
                assert (await batch([4], edit={'approved_text': BODY + ' Confirmed.'}))[
                    'successful'
                ] == 1
                assert (await batch([4], 'renew', period='never'))['successful'] == 1
                assert (await batch([2], 'renew', period='never'))['successful'] == 1
                a, b, c, d = await documents(k)
                assert a['effective_until'] is None and 'approval_failure' not in a['metadata']
                assert c['approval_status'] == 'rejected' and b['effective_until'] is not None
                assert d['metadata']['approved_text'].endswith('Confirmed.')
                assert d['effective_until'] is None
                assert await k.search('application', 'auto_loans')
                await k.stage(ROOT + 'auto-loan/', 'revised', BODY + ' revised terms', False)
                k.embed.side_effect = ReviewError('Offline.', 502)
                assert (await batch([5], edit={'approved_text': BODY + ' chosen draft'}))[
                    'failed'
                ] == 1
                assert (await documents(k))[0]['approval_status'] == 'approved'
                k.embed.side_effect = None
                assert (await batch([5], 'retry'))['successful'] == 1
                assert (await documents(k))[-1]['metadata']['approved_text'].endswith(
                    'chosen draft'
                )
                assert (await documents(k))[0]['approval_status'] == 'archived'
        finally:
            await db.rows('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE')
            await db.engine.dispose()

    asyncio.run(run())
