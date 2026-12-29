import json
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.knowledge import cli
from app.knowledge.crawler import ROOT
from app.knowledge.development import DevelopmentKnowledge, skip_reason
from app.knowledge.preview import preview_app


def page(**overrides):
    return {
        'id': 1,
        'updated_at': 'test',
        'title': 'Leasing',
        'category': 'finance_leasing',
        'source_type': 'html',
        'source_url': ROOT + 'finance-leases/',
        'trust_level': 'official',
        'clean_content': '# Options\nVehicle leasing information. ' * 4,
        **overrides,
    }


class DevelopmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = Settings(
            _env_file=None,
            gemini_api_key='fake',
            knowledge_enabled=True,
            demo_leases_enabled=False,
            human_transfer_enabled=False,
        )
        self.db = Mock()
        self.db.rows = AsyncMock()
        self.dev = DevelopmentKnowledge(self.settings, self.db, None)
        self.dev.embed = AsyncMock(return_value='[1]')

    def test_explicit_cli_scope(self):
        with patch('sys.stderr'):
            for argv in (
                ['auto-approve'],
                ['auto-approve', '--dry-run'],
                ['auto-approve', '--de'],
                ['serve'],
                ['approve', '1', 'review.json', '--dev'],
                ['purge', '--dev'],
                ['ingest', '--dry-run'],
            ):
                with self.assertRaises(SystemExit):
                    cli.parse_args(argv)
        self.assertFalse(cli.parse_args(['search', 'lease']).dev)
        self.assertTrue(cli.parse_args(['search', '--dev', 'lease']).dev)
        self.assertFalse(cli.parse_args(['auto-approve', '--dev']).dry_run)

    def test_eligibility(self):
        domains = {'www.capitalleasing.lk'}
        for doc in (
            page(category='historical_reports'),
            page(title='Interim Financial Statements'),
            page(source_url=ROOT + 'AnnualRpt2018.pdf'),
            page(source_url=ROOT + 'AMWCL-AR-2025.pdf'),
            page(category='legal_documents'),
            page(category='archived'),
            page(source_type='pdf'),
            page(source_url='https://example.org/'),
            page(trust_level='unknown'),
            page(clean_content=' ' * 51),
            page(clean_content='a' * 60001),
            page(category='company', source_url=ROOT + '2025/09/22/news/'),
        ):
            with self.subTest(url=doc['source_url']):
                self.assertTrue(skip_reason(doc, domains))
        self.assertIsNone(skip_reason(page(), domains))
        self.assertIsNone(skip_reason(page(category='company', source_url=ROOT), domains))

    async def test_dry_run_cli_is_read_only_without_key_or_existing_table(self):
        self.settings.gemini_api_key = ''
        self.settings.database_url = 'unused'
        self.settings.knowledge_enabled = False
        self.db.engine.dispose = AsyncMock()
        self.db.rows.side_effect = [
            [page(), page(id=2, title='Annual Report')],
            [{'present': False}],
        ]
        with (
            patch.object(cli, 'Database', return_value=self.db),
            patch.object(cli, 'Settings', return_value=self.settings),
            patch.object(DevelopmentKnowledge, 'embed', self.dev.embed),
        ):
            result = await cli.run(cli.parse_args(['auto-approve', '--dev', '--dry-run']))
        self.assertEqual(result['eligible'], 1)
        self.assertEqual(result['planned_embeddings'], 1)
        self.assertEqual(result['skipped'], 1)
        self.assertEqual(result['indexed'], 0)
        self.assertFalse(self.settings.knowledge_enabled)
        self.dev.embed.assert_not_awaited()
        self.db.transaction.assert_not_called()
        for call in self.db.rows.await_args_list:
            self.assertTrue(call.args[0].startswith('SELECT'))

    async def test_failure_does_not_write_partial_vectors_or_stop_other_documents(self):
        self.db.rows.side_effect = [
            [page(clean_content='a ' * 420), page(id=2), page(id=3), page(id=4)],
            [{'present': True}],
            [{'document_id': 3}],
            [],
        ]
        self.dev.embed.side_effect = ['[1]', ValueError('secret'), '[2]', '[3]']
        q = AsyncMock()
        q.rows.side_effect = [[{'id': 2}], [], [], []]

        @asynccontextmanager
        async def transaction():
            yield q

        self.db.transaction = transaction
        result = await self.dev.auto_approve(dry_run=False)
        self.assertNotIn('secret', json.dumps(result))
        self.assertEqual(result['failed'], 1)
        self.assertEqual(result['indexed'], 1)
        self.assertEqual(result['documents'][2]['reason'], 'already_indexed')
        self.assertEqual(result['documents'][3]['reason'], 'concurrent_change')
        writes = [
            call
            for call in q.rows.await_args_list
            if not call.args[0].lstrip().startswith('SELECT')
        ]
        self.assertEqual(len(writes), 2)
        for call in writes:
            self.assertIn('dev_knowledge_chunks', call.args[0])
            self.assertEqual(call.kwargs['id'], 2)

    async def test_missing_key_and_missing_index_fail_before_writes(self):
        self.settings.gemini_api_key = ''
        self.db.rows.side_effect = [[page()], [{'present': False}], [{'present': False}]]
        with self.assertRaisesRegex(SystemExit, 'GEMINI_API_KEY'):
            await self.dev.auto_approve(dry_run=False)
        with self.assertRaisesRegex(SystemExit, 'No active development index'):
            await self.dev.require_index()
        self.dev.embed.assert_not_awaited()
        self.db.transaction.assert_not_called()

    def test_preview_is_text_only(self):
        app = preview_app(self.dev)
        brain = app.state.services.calls.brain
        brain.grounded = AsyncMock(return_value='වාහන සඳහා ලීසිං ලබා දෙනවා.')
        self.db.rows.return_value = [{'document_id': 1, 'content_hash': 'abc', 'content': 'Lease'}]
        with TestClient(app, base_url='http://127.0.0.1') as client:
            self.assertIn('Unverified', client.get('/test').text)
            reply = client.post('/calls/text', json={'session': 'test', 'text': 'hello'})
            self.assertEqual(reply.json()['flow'], 'greeting')
            answer = client.post('/calls/text', json={'session': 'test', 'text': 'vehicle lease'})
            self.assertEqual(answer.json()['source'], 'knowledge')
            self.assertTrue(brain.grounded.await_args.args[2][0]['unverified'])
            self.assertIn('FROM dev_knowledge_chunks', self.db.rows.await_args.args[0])
            self.assertEqual(client.delete('/calls/text/test').status_code, 204)
            for path in ('/turn', '/calls/turn', '/admin/knowledge/ingest', '/agent/chat'):
                self.assertEqual(client.post(path).status_code, 404)
            self.assertEqual(client.get('/test', headers={'host': 'example.com'}).status_code, 400)
