"""Explicit CLI-only preview index. Never publish or modify a source document."""

import re
from urllib.parse import urlsplit

import httpx

from app.knowledge.crawler import normalize
from app.knowledge.service import Knowledge, chunks, digest

# Only the newest version of each source can be previewed, even if a newer
# version has already been rejected or manually reviewed.
PENDING = """d.approval_status='pending_review' AND NOT EXISTS (
    SELECT 1 FROM knowledge_documents newer
    WHERE newer.source_id=d.source_id AND newer.version>d.version)"""
UNVERIFIED = f"""{PENDING} AND c.document_updated_at=d.updated_at AND c.expires_at>now()"""
CREATE_INDEX_TABLE = """
CREATE TABLE IF NOT EXISTS dev_knowledge_chunks (
    document_id bigint NOT NULL, document_updated_at timestamptz NOT NULL,
    embedding_model text NOT NULL, chunk_index integer NOT NULL,
    content text NOT NULL, content_hash text NOT NULL, embedding vector(768) NOT NULL,
    expires_at timestamptz NOT NULL DEFAULT now() + interval '7 days',
    PRIMARY KEY (document_id, embedding_model, chunk_index)
)"""
CATEGORIES = {
    'finance_leasing',
    'auto_loans',
    'fixed_deposits',
    'required_documents',
    'branch_locations',
    'contact_details',
    'company',
}
COMPANY_PAGES = {'', '/about-us', '/board-of-directors', '/management-team'}
REPORT = re.compile(
    r'outdated|historical|archived|annual[\W_]*(?:rpt|report|publication)|'
    r'(?:financial|quarterly|interim)[\W_]*(?:statement|results|report|publication)|'
    r'(?<![a-z])(?:reports?|ar[\W_]*20\d\d)(?![a-z])',
    re.IGNORECASE,
)


def skip_reason(doc, domains):
    url = doc['source_url']
    if doc['category'] in ('historical_reports', 'archived') or REPORT.search(
        url + ' ' + doc['title']
    ):
        return 'historical_or_report'
    if doc['category'] not in CATEGORIES:
        return 'manual_review_only'
    if doc['source_type'] != 'html' or url.lower().endswith('.pdf'):
        return 'non_html'
    if doc['trust_level'] != 'official' or normalize(url, url, domains) != url:
        return 'untrusted_source'
    if doc['category'] == 'company' and urlsplit(url).path.rstrip('/') not in COMPANY_PAGES:
        return 'other_company_page'
    if len(doc['clean_content'].strip()) < 50 or len(doc['clean_content']) > 60000:
        return 'invalid_length'
    return None


class DevelopmentKnowledge(Knowledge):
    chunk_table = 'dev_knowledge_chunks'
    visibility = UNVERIFIED

    async def _cached(self):
        # The dry run must also work before the first preview table exists.
        exists = await self.db.rows(
            "SELECT to_regclass('dev_knowledge_chunks') IS NOT NULL AS present"
        )
        if not exists[0]['present']:
            return set()
        rows = await self.db.rows(
            f"""SELECT DISTINCT c.document_id FROM dev_knowledge_chunks c
            JOIN knowledge_documents d ON d.id=c.document_id
            WHERE {UNVERIFIED} AND c.embedding_model=:model""",
            model=self.s.embedding_model,
        )
        return {r['document_id'] for r in rows}

    async def require_index(self):
        if not await self._cached():
            raise SystemExit('No active development index. Run auto-approve --dev first.')

    async def search(self, query, category=''):
        if not query.strip():
            return []
        # No fallback to production branches or approved chunks.
        rows = await self._search_chunks(query, category)
        return [dict(row, unverified=True) for row in rows]

    def _parts(self, doc):
        # Keep short HTML headings in context instead of embedding every label alone.
        body = ' '.join(line.removeprefix('# ') for line in doc['clean_content'].splitlines())
        sections = chunks(
            doc['title'], body, self.s.knowledge_chunk_size, self.s.knowledge_chunk_overlap
        )
        return list(dict.fromkeys(part for _, part in sections))

    async def _store(self, doc, parts):
        # Finish all provider requests before taking a lock or replacing old data.
        vectors = [await self.embed(part) for part in parts]
        model = self.s.embedding_model
        async with self.db.transaction() as q:
            current = await q.rows(
                f"""SELECT d.id FROM knowledge_documents d WHERE d.id=:id
                AND d.updated_at=:updated AND {PENDING} FOR UPDATE""",
                id=doc['id'],
                updated=doc['updated_at'],
            )
            if not current:
                return False
            await q.rows(
                'DELETE FROM dev_knowledge_chunks WHERE document_id=:id AND embedding_model=:model',
                id=doc['id'],
                model=model,
            )
            for i, (part, vector) in enumerate(zip(parts, vectors)):
                await q.rows(
                    """INSERT INTO dev_knowledge_chunks
                    (document_id,document_updated_at,embedding_model,chunk_index,content,content_hash,embedding)
                    VALUES (:id,:updated,:model,:i,:part,:h,cast(:v as vector))""",
                    id=doc['id'],
                    updated=doc['updated_at'],
                    model=model,
                    i=i,
                    part=part,
                    h=digest(part),
                    v=vector,
                )
        return True

    async def auto_approve(self, *, dry_run):
        docs = await self.db.rows(
            f"""SELECT d.id,d.updated_at,d.category,d.title,left(d.clean_content,60001) AS clean_content,
            s.source_url,s.source_type,s.trust_level FROM knowledge_documents d
            JOIN knowledge_sources s ON s.id=d.source_id WHERE {PENDING} ORDER BY d.id"""
        )
        cached = await self._cached()
        domains = set(self.s.knowledge_allowed_domains.split(','))
        report = {
            'mode': 'development',
            'unverified': True,
            'dry_run': dry_run,
            'expires_in_days': 7,
            'pending': len(docs),
            'eligible': 0,
            'planned_embeddings': 0,
            'indexed': 0,
            'skipped': 0,
            'failed': 0,
            'documents': [],
        }
        plan = []
        for doc in docs:
            item = {'id': doc['id'], 'category': doc['category'], 'url': doc['source_url']}
            report['documents'].append(item)
            reason = skip_reason(doc, domains)
            if not reason and doc['id'] in cached:
                reason = 'already_indexed'
            parts = [] if reason else self._parts(doc)
            if not parts:
                item.update(status='skipped', reason=reason or 'no_text')
                report['skipped'] += 1
                continue
            item.update(status='planned', chunks=len(parts))
            report['eligible'] += 1
            report['planned_embeddings'] += len(parts)
            plan.append((doc, parts, item))

        if dry_run or not plan:
            return report
        if not self.s.gemini_api_key:
            raise SystemExit('Set GEMINI_API_KEY before generating development embeddings.')
        await self.db.rows(CREATE_INDEX_TABLE)
        for doc, parts, item in plan:
            try:
                if await self._store(doc, parts):
                    item.update(status='indexed')
                    report['indexed'] += 1
                else:
                    item.update(status='skipped', reason='concurrent_change')
                    report['skipped'] += 1
            except Exception as exc:  # noqa: BLE001 - isolate failures per document
                # Avoid exposing provider bodies, keys, SQL parameters or document text.
                item.update(status='failed', error=type(exc).__name__)
                if isinstance(exc, httpx.HTTPStatusError):
                    item['http_status'] = exc.response.status_code
                report['failed'] += 1
        return report
