import asyncio
import hashlib
import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from time import perf_counter

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.knowledge.crawler import crawl

LIVE = """d.approval_status='approved' AND d.effective_from<=now()
 AND d.effective_until>now()"""


def numeric_facts(body):
    facts = {}
    for line in body.splitlines():
        if len(line) > 500 or not re.search(r'\d', line):
            continue
        label = re.sub(r'[\d.,:+/-]+', ' ', line.lower())
        label = ' '.join(label.split())
        if len(label) >= 5:
            facts.setdefault(label, set()).add(tuple(re.findall(r'\d+(?:[.,]\d+)*', line)))
    return facts


def conflicts(body, others):
    current = numeric_facts(body)
    flags = [label for label, values in current.items() if len(values) > 1]
    for other in others:
        old = numeric_facts(other['clean_content'])
        for label in current.keys() & old.keys():
            if current[label] != old[label]:
                flags.append(f'Check {label} against document {other["id"]}')
    return flags[:30]


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def chunks(title, body, size, overlap):
    heading = title
    words = []
    for line in [*body.splitlines(), '# End']:
        if line.startswith('# '):
            if words:
                yield heading, heading + '\n' + ' '.join(words)
            heading = title + ' / ' + line[2:200]
            words = []
        else:
            words.extend(line.split())
            while len(words) > size:
                yield heading, heading + '\n' + ' '.join(words[:size])
                words = words[size - overlap :]


class Branch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    branch_name: str = Field(min_length=2, max_length=100)
    sinhala_name: str = ''
    district: str = ''
    address: str = Field(min_length=3, max_length=400)
    phone_numbers: list[str] = Field(default_factory=list, max_length=6)
    email: str = ''
    opening_hours: str = ''


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reviewer: str = Field(min_length=2, max_length=80)
    category: str = Field(pattern='^[a-z_]{2,50}$')
    expires: AwareDatetime
    branches: list[Branch] = Field(default_factory=list, max_length=200)
    conflicts_checked: bool = False
    approved_text: str = Field(min_length=10, max_length=60000)


class Knowledge:
    chunk_table = 'knowledge_chunks'
    visibility = LIVE

    def __init__(self, s, db, client):
        self.s, self.db, self.client = s, db, client
        self.lock = asyncio.Lock()

    async def stage(self, url, title, body, pdf):
        category = 'company'
        for key, name in [
            ('finance-leases', 'finance_leasing'),
            ('auto-loan', 'auto_loans'),
            ('fixed-deposits', 'fixed_deposits'),
            ('locations', 'branch_locations'),
            ('contact', 'contact_details'),
            ('key-fact', 'legal_documents'),
            ('report', 'historical_reports'),
        ]:
            if key in url.lower():
                category = name
        h = digest(body)
        async with self.db.transaction() as q:
            src = (
                await q.rows(
                    """INSERT INTO knowledge_sources(source_url,title,category,source_type,last_successful_fetch_at)
            VALUES(:url,:t,:c,:kind,now()) ON CONFLICT(source_url) DO UPDATE SET last_fetched_at=now(),
            last_successful_fetch_at=now(),updated_at=now(),title=excluded.title RETURNING id,content_hash""",
                    url=url,
                    t=title,
                    c=category,
                    kind='pdf' if pdf else 'html',
                )
            )[0]
            if src['content_hash'] == h:
                return 0
            id = src['id']
            flags = ['verify dates, rates, conditions, fees and contacts against other sources']
            others = await q.rows("""SELECT id,left(clean_content,60000) AS clean_content FROM knowledge_documents
             WHERE approval_status IN ('approved','pending_review') ORDER BY id DESC LIMIT 30""")
            flags.extend(await asyncio.to_thread(conflicts, body, others))
            if src['content_hash']:
                flags.append('changed version: compare with active document')
            if re.search(r'%|interest|fee|effective|phone|contact|hours|rate|Rs\.|\d{7}', body, re.I):
                flags.append('time-sensitive or numeric information')
            await q.rows(
                """INSERT INTO knowledge_documents(source_id,title,category,clean_content,version,metadata)
            SELECT :id,:t,:c,:b,coalesce(max(version),0)+1,cast(:m as jsonb)
            FROM knowledge_documents WHERE source_id=:id""",
                id=id,
                t=title,
                c=category,
                b=body,
                m=json.dumps({'review': flags, 'hash': h}),
            )
            await q.rows('UPDATE knowledge_sources SET content_hash=:h WHERE id=:id', id=id, h=h)
            return 1

    async def embed(self, content, query=False):
        s = self.s
        if not s.gemini_api_key:
            raise ValueError('Missing Gemini key')
        start = perf_counter()
        prefix = 'task: search result | query: ' if query else 'title: Capital Leasing | text: '
        r = await self.client.post(
            'https://generativelanguage.googleapis.com/v1beta/models/'
            + s.embedding_model
            + ':embedContent',
            headers={'x-goog-api-key': s.gemini_api_key},
            json={
                'content': {'parts': [{'text': prefix + content}]},
                'outputDimensionality': s.embedding_dimension,
            },
        )
        r.raise_for_status()
        v = r.json()['embedding']['values']
        if len(v) != s.embedding_dimension or not all(math.isfinite(x) for x in v) or not any(v):
            raise ValueError('Invalid embedding')
        logging.info('embedding_ms=%d', (perf_counter() - start) * 1000)
        return json.dumps(v)

    async def index(self, id, review=None):
        doc = await self.db.rows(
            """SELECT d.*,s.source_url FROM knowledge_documents d JOIN knowledge_sources s
        ON s.id=d.source_id WHERE d.id=:id""",
            id=id,
        )
        if not doc:
            raise ValueError('Unknown document')
        d = doc[0]
        if review:
            if review.category in ('historical_reports', 'archived'):
                raise ValueError('Archive only')
            if not review.conflicts_checked or d['approval_status'] != 'pending_review':
                raise ValueError('Review required')
            limit = (
                7
                if re.search(
                    r'rate|fee|interest|charges|%|පොලී|පොලිය|ගාස්තු',
                    review.category + ' ' + review.approved_text,
                    re.I,
                )
                else 90
            )
            now = datetime.now(timezone.utc)
            if d['category'] == 'fixed_deposits':
                limit = 7
            if not now < review.expires <= now + timedelta(days=limit):
                raise ValueError(f'Expiry must be within {limit} days')
            body = review.approved_text
        else:
            if d['approval_status'] != 'approved':
                raise ValueError('Inactive')
            body = d['metadata']['approved_text']
        vectors = {}
        for heading, part in chunks(
            d['title'], body, self.s.knowledge_chunk_size, self.s.knowledge_chunk_overlap
        ):
            if part not in vectors:
                vectors[part] = (heading, await self.embed(part))
        if not vectors:
            raise ValueError('No content')
        model = self.s.embedding_model
        async with self.db.transaction() as q:
            await q.rows('SELECT id FROM knowledge_sources WHERE id=:s FOR UPDATE', s=d['source_id'])
            if not await q.rows(
                'SELECT id FROM knowledge_documents WHERE id=:id AND approval_status=:status FOR UPDATE',
                id=id,
                status=d['approval_status'],
            ):
                raise ValueError('Concurrent change')
            if review:
                await q.rows(
                    """UPDATE knowledge_documents SET approval_status='archived',updated_at=now()
                WHERE source_id=:s AND approval_status='approved'""",
                    s=d['source_id'],
                )
                await q.rows(
                    """UPDATE knowledge_documents SET approval_status='approved',approved_at=now(),
                approved_by=:who,effective_until=:e,category=:c,updated_at=now(),metadata=metadata || cast(:meta as jsonb)
                WHERE id=:id""",
                    id=id,
                    who=review.reviewer,
                    e=review.expires,
                    c=review.category,
                    meta=json.dumps({'approved_text': body}),
                )
                for b in review.branches:
                    await q.rows(
                        """INSERT INTO branches(document_id,branch_name,sinhala_name,district,address,
                    phone_numbers,email,opening_hours,source_url,verification_status) VALUES
                    (:id,:branch_name,:sinhala_name,:district,:address,:phone_numbers,:email,:opening_hours,:url,'approved')""",
                        id=id,
                        url=d['source_url'],
                        **b.model_dump(),
                    )
            await q.rows(
                'DELETE FROM knowledge_chunks WHERE document_id=:id AND embedding_model=:model',
                id=id,
                model=model,
            )
            for i, (part, (heading, v)) in enumerate(vectors.items()):
                await q.rows(
                    """INSERT INTO knowledge_chunks(document_id,chunk_index,heading,content,embedding,embedding_model,content_hash)
                VALUES(:id,:i,:heading,:part,cast(:v as vector),:model,:h)""",
                    id=id,
                    i=i,
                    heading=heading,
                    part=part,
                    v=v,
                    model=model,
                    h=digest(part),
                )
        return len(vectors)

    async def branches(self, query='', offset=0, id=None):
        return await self.db.rows(
            f"""SELECT b.* FROM branches b JOIN knowledge_documents d ON d.id=b.document_id
        WHERE {LIVE} AND verification_status='approved' AND (cast(:id as bigint) IS NULL OR b.id=:id)
        AND (:query='' OR position(lower(b.branch_name) in lower(:query))>0 OR
        (b.sinhala_name<>'' AND position(b.sinhala_name in :query)>0)) ORDER BY b.id LIMIT 50 OFFSET :offset""",
            query=query,
            offset=offset,
            id=id,
        )

    async def search(self, query, category=''):
        if not self.s.knowledge_enabled or not query.strip():
            return []
        if not category or category == 'branch_locations':
            matches = await self.branches(query)
            if matches:
                return [
                    dict(
                        document_id=b['document_id'],
                        source_url=b['source_url'],
                        score=1.0,
                        category='branch_locations',
                        content=json.dumps(b, default=str, ensure_ascii=False),
                    )
                    for b in matches[: self.s.knowledge_top_k]
                ]
        return await self._search_chunks(query, category)

    async def _search_chunks(self, query, category):
        v = await self.embed(query, True)
        rows = await self.db.rows(
            f"""WITH candidates AS (
        SELECT c.document_id,c.content,c.content_hash,d.category,s.source_url,c.chunk_index,
        1-(c.embedding <=> cast(:v as vector)) AS score,
        ts_rank(to_tsvector('simple',c.content),plainto_tsquery('simple',:query)) AS lexical
        FROM {self.chunk_table} c JOIN knowledge_documents d ON d.id=c.document_id JOIN knowledge_sources s ON s.id=d.source_id
        WHERE {self.visibility} AND c.embedding_model=:model AND (:category='' OR d.category=:category)
        ORDER BY c.embedding <=> cast(:v as vector) LIMIT 50)
        SELECT * FROM candidates WHERE score>=:score ORDER BY score+least(lexical,0.1) DESC""",
            v=v,
            query=query,
            category=category,
            model=self.s.embedding_model,
            score=self.s.knowledge_min_score,
        )
        unique = {}
        for row in rows:
            unique.setdefault(row['content_hash'], row)
        return list(unique.values())[: self.s.knowledge_top_k]

    async def job(self, reindex=False):
        async with self.lock:
            id = (await self.db.rows('INSERT INTO ingestion_jobs DEFAULT VALUES RETURNING id'))[0]['id']
            try:
                if reindex:
                    docs = await self.db.rows(f'SELECT id FROM knowledge_documents d WHERE {LIVE}')
                    for doc in docs:
                        await self.index(doc['id'])
                    n = count = changed = len(docs)
                    failed = []
                else:
                    n, count, changed, failed = await crawl(self)
                await self.db.rows(
                    """UPDATE ingestion_jobs SET status=:status, completed_at=now(),pages_discovered=:n,
                pages_processed=:c,documents_processed=:d,failed_sources=cast(:f as jsonb) WHERE id=:id""",
                    status='partial' if failed else 'complete',
                    n=n,
                    c=count,
                    d=changed,
                    f=json.dumps(failed),
                    id=id,
                )
            except (Exception, asyncio.CancelledError) as exc:
                await self.db.rows(
                    "UPDATE ingestion_jobs SET status='failed',completed_at=now(),error_summary=:e WHERE id=:id",
                    e=type(exc).__name__,
                    id=id,
                )
                raise
            return id
