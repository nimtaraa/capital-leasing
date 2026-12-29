import argparse
import asyncio
import json
from pathlib import Path

import httpx

from app.core.config import Settings
from app.database import Database
from app.knowledge.development import DevelopmentKnowledge
from app.knowledge.service import Knowledge, Review


async def run(args):
    s = Settings()
    if not s.database_url:
        raise SystemExit('Set DATABASE_URL first')
    if args.dev:
        # Only this CLI process uses the preview index. Never edit .env.
        s = s.model_copy(
            update={
                'knowledge_enabled': True,
                'human_transfer_enabled': False,
                'demo_leases_enabled': False,
            }
        )
    db = Database(s)
    try:
        async with httpx.AsyncClient(timeout=s.request_timeout_seconds) as client:
            if args.dev:
                k = DevelopmentKnowledge(s, db, client)
                if args.command == 'auto-approve':
                    return await k.auto_approve(dry_run=args.dry_run)
                await k.require_index()
                if args.command == 'serve':
                    from app.knowledge.preview import serve

                    return await serve(k)
            else:
                k = Knowledge(s, db, client)
            if args.command in ('ingest', 'refresh', 'reindex'):
                if args.command == 'refresh' and not s.knowledge_refresh_enabled:
                    raise SystemExit('Scheduled refresh disabled')
                id = await k.job(args.command == 'reindex')
                return await db.rows('SELECT * FROM ingestion_jobs WHERE id=:id', id=id)
            if args.command == 'approve':
                return await k.index(
                    int(args.value),
                    Review.model_validate_json(Path(args.file).read_text(encoding='utf-8-sig')),
                )
            if args.command == 'search':
                return await k.search(args.value)
            if args.command == 'evaluate':
                if not s.knowledge_enabled:
                    raise SystemExit('Enable knowledge first')
                cases = json.loads(
                    Path(__file__).with_name('evaluation.json').read_text(encoding='utf8')
                )
                wrong = []
                tested = 0
                for category, questions in cases.items():
                    if category in ('transfer', 'follow_up'):
                        continue
                    for query in questions:
                        rows = await k.search(query)
                        tested += 1
                        if (
                            bool(rows)
                            if category == 'missing'
                            else not any(x['category'] == category for x in rows)
                        ):
                            wrong.append(query)
                result = {
                    'tested': tested,
                    'hit_rate': (tested - len(wrong)) / tested,
                    'misses': wrong,
                }
                if args.dev:
                    result['unverified'] = True
                return result
            if args.command == 'purge':
                async with db.transaction() as q:
                    await q.rows(
                        """DELETE FROM transfer_requests WHERE requested_at<now()-make_interval(days=>:days)""",
                        days=s.conversation_retention_days,
                    )
                    await q.rows(
                        """DELETE FROM conversations WHERE started_at<now()-make_interval(days=>:days)""",
                        days=s.conversation_retention_days,
                    )
                return 'Retention applied'
            if args.value is not None:
                return await db.rows(
                    'SELECT * FROM knowledge_documents WHERE id=:id', id=int(args.value)
                )
            return await db.rows(
                """SELECT id,title,version,approval_status,category FROM knowledge_documents ORDER BY id DESC LIMIT 100"""
            )
    finally:
        await db.engine.dispose()


def parse_args(argv=None):
    parser = argparse.ArgumentParser()
    parser.set_defaults(dev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('ingest', 'refresh', 'reindex', 'purge'):
        commands.add_parser(name)
    commands.add_parser('review').add_argument('value', nargs='?', type=int, metavar='ID')
    approve = commands.add_parser('approve')
    approve.add_argument('value', type=int, metavar='ID')
    approve.add_argument('file')
    search = commands.add_parser('search')
    search.add_argument('value', metavar='QUERY')
    evaluate = commands.add_parser('evaluate')
    auto = commands.add_parser(
        'auto-approve',
        help='Index eligible pending pages for development only',
        description='Embed eligible pages in dev_knowledge_chunks for seven days. Production approvals stay unchanged.',
    )
    auto.add_argument(
        '--dry-run', action='store_true', help='Plan without writes or provider requests'
    )
    serve = commands.add_parser('serve', help='Run the text-only preview on localhost:8001')
    for command in (auto, serve, search, evaluate):
        command.allow_abbrev = False
        command.add_argument(
            '--dev',
            action='store_true',
            required=command in (auto, serve),
            help='Use only the separate unverified development index',
        )
    return parser.parse_args(argv)


if __name__ == '__main__':
    args = parse_args()
    result = asyncio.run(run(args))
    if result is not None:
        print(json.dumps(result, default=str, ensure_ascii=False, indent=2))
    if args.command == 'auto-approve' and result['failed']:
        raise SystemExit(1)
