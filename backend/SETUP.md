# Enable the Capital Leasing receptionist

The backend keeps its original flow while KNOWLEDGE_ENABLED and HUMAN_TRANSFER_ENABLED are both false. No PostgreSQL connection is needed for this mode. Restart the server after changing settings. Keep the server on loopback. The legacy recording, demo and typed routes assume a trusted network.

## 1. Prepare Windows

Run commands from backend in PowerShell. Python 3.13 was used for the local checks. If the virtual environment already exists, skip its creation.

~~~powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
& $py -m pytest -q
~~~

Leave CAPITAL_TEST_DATABASE_URL unset for offline checks. For a separate integration run, provide an empty disposable PostgreSQL database whose name ends in _test, with vector installed and schema creation permission. Point CAPITAL_TEST_DATABASE_URL at its asyncpg URL. The test creates and removes a private test schema. Never use company data for testing.

## 2. Configure storage when ready

Use either an existing PostgreSQL service with pgvector or the supplied optional Compose file. You do not need both. The application never creates its own database on startup.

| Setting in backend/.env | Why it matters |
|---|---|
| POSTGRES_USER, POSTGRES_DB, POSTGRES_PASSWORD, POSTGRES_PORT | Compose creates the local database and user on first initialization. Supply a unique password. The default host port 55432 avoids occupying 5432. |
| DATABASE_URL | SQLAlchemy and Alembic connect using postgresql+asyncpg://capital:URL_ENCODED_PASSWORD@127.0.0.1:55432/capital. Replace the example credentials and use your actual host. URL-encode reserved characters. Compose variables alone do not set this URL. |
| DATABASE_POOL_SIZE | Bounds the pool per worker. Start with one application worker because call state, locks, jobs and rate limits live in one process. |
| ADMIN_API_KEY | A separate long random secret for X-Admin-Key on review, diagnostic, session and transfer administration endpoints. Empty disables access. |
| INTERNAL_API_KEY | A different random secret shared with FreeSWITCH through X-Internal-Key. Setting it protects JSON turns and phone session deletion. Claims and callbacks always require it. |
| GEMINI_API_KEY and GEMINI_MODEL | Needed for live answers. Select a generateContent model with native function calling. Use a key authorized for the embedding model as well. |
| EMBEDDING_MODEL and EMBEDDING_DIMENSION | The initial schema uses gemini-embedding-2 with 768 output dimensions. Approval and search need matching embeddings. Other dimensions require a separate schema migration and index. |
| SINHALA_API_KEY, SINHALA_BASE_URL, FFMPEG_BIN, RECORDING_DIR, TTS_DIR | Configure when testing speech. Use paths shared with the FreeSWITCH host, with recording read and audio write permissions. Text tests do not need speech credentials. |

If using Compose, start Docker Desktop later and run the first two commands. For an existing server, start with the migration. Check your target database first and back it up. The migration needs permission to create the vector extension or a DBA can install it first.

~~~powershell
docker compose up -d db
docker compose ps
& $py -m alembic upgrade head
& $py -m alembic current
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
~~~

Use /health/live for the process, /health/ready for enabled agent dependencies and /ready for local speech prerequisites. Readiness does not make paid provider calls. Inspect /docs for route schemas.

## Optional development preview after ingestion

If you have already imported pages, skip ingestion. From `backend` with the virtual environment active, check the document IDs, skip reasons and estimated embedding requests first.

~~~powershell
python -m app.knowledge.cli auto-approve --dev --dry-run
~~~

The dry run only reads PostgreSQL. It needs no Gemini key and creates no tables. The preview includes the latest pending version of official product, requirements, branch and contact HTML pages, plus the home, about, directors and management pages. Reports, PDFs, legal documents, dated news and other unrelated company pages require separate review. The branch page provides searchable text only.

The next command sends eligible extracted text to the configured Gemini embedding provider and may incur charges. Use it only with material cleared for that use. It needs `GEMINI_API_KEY`, pgvector and permission to create the separate `dev_knowledge_chunks` table in the configured database. It leaves source documents pending and preserves live approvals, chunks and branches.

~~~powershell
python -m app.knowledge.cli auto-approve --dev
python -m app.knowledge.cli search --dev "ලීසිං ලබාගන්නේ කොහොමද?"
python -m app.knowledge.cli serve --dev
~~~

Open [the unverified text preview](http://127.0.0.1:8001/test). Chat also needs `GEMINI_MODEL`. Use fictional details. This loopback server has no phone, transfer or administration routes. Stop it with Ctrl+C. To run retrieval evaluation separately, use `python -m app.knowledge.cli evaluate --dev`. Searches, evaluation and chat make provider requests.

Leave your normal feature flags unchanged. The regular server on port 8000 and commands without `--dev` cannot retrieve preview chunks. Production still requires manual review. Preview results expire after seven days and disappear from search when the document is reviewed or superseded. Expiry does not delete rows. Rerunning skips active entries for the same model. Failures are reported by document and set a nonzero exit code. Fix the cause and rerun to retry missing entries.

## 3. Import and review

The crawler visits permitted official public URLs only, checks robots rules, pins public destinations and rechecks redirects. It processes readable HTML and text PDFs. Image-only documents, some encoded URLs, large reports and JS-only pages may need manual handling. Check failed_sources in the job report. A successful crawl does not guarantee full site coverage. Confirm permission to reuse and send reviewed information to the embedding provider before importing.

1. Leave knowledge and transfer flags off. With the database configured, open http://127.0.0.1:8000/test on a trusted machine. Expand the review area, enter the admin key, select ingest once, then jobs. The same operations are available from the CLI below. Use one ingestion method at a time.
2. Inspect sources and documents. List APIs accept offset in increments of 50. Preview a document by ID. Check official source, effective dates, numeric conflict warnings, phone numbers, tables and exceptions. Compare with the Key Fact Document. Numeric comparisons are heuristic and limited to recent sources. Verify the current version with company staff. Reject outdated reports.
3. Supply a reviewer name, a category, a concise approved summary and a local expiry date. Only the approved summary is embedded. Use clear headings starting with # and retain relevant PDF page references. Include Sinhala terms and common spoken alternatives. Review extracts for instructions or misleading claims. Never approve full reports indiscriminately.
4. Use finance_leasing, auto_loans, fixed_deposits, required_documents, branch_locations and contact_details for the corresponding pages. For branches, supply a JSON array with branch_name, sinhala_name, district, address, phone_numbers, email and opening_hours. Use verified spellings. Branches are published with their parent document and expire with it.
5. Verify conflicts and select Approve and embed. Approval calls the embedding provider. The database switches active versions only after all vectors for that document succeed. This implementation caps fixed deposit and rate-sensitive approvals at seven days and others at ninety days. Shorten these periods to match official validity. These defaults are technical safeguards, not company policy.
6. Set KNOWLEDGE_ENABLED=true and restart after approving at least one document. Test the search form before making calls. Set DEBUG_AGENT_RESPONSES=true during local evaluation to see source IDs, scores, token counts and timings with the admin key. Disable debug afterward.

CLI equivalents from another shell in backend follow. Set $py there as above. Replace 1 with an actual document ID.

~~~powershell
& $py -m app.knowledge.cli ingest
& $py -m app.knowledge.cli review
& $py -m app.knowledge.cli review 1
& $py -m app.knowledge.cli approve 1 review.json
& $py -m app.knowledge.cli search "ලීසිං ලබාගන්නේ කොහොමද?"
& $py -m app.knowledge.cli evaluate
~~~

The approval file requires an actual reviewer and a future ISO timestamp with timezone. Replace every placeholder.

~~~json
{
  "reviewer": "<reviewer>",
  "category": "finance_leasing",
  "expires": "<future ISO timestamp with offset>",
  "approved_text": "<reviewed factual summary>",
  "branches": [],
  "conflicts_checked": true
}
~~~

## 4. Test and maintain knowledge

The shared agent uses fixed responses first, then exact branch matches or embedding search and keyword reranking. Gemini receives approved evidence with conversation history. The two tools are search_knowledge and transfer_to_human. Missing evidence triggers an offer or a safe fallback. Internal sources show retrieved context, not proof of every generated statement. Check spoken numbers and handoffs with a Sinhala speaker before deployment.

Use the evaluation file in app/knowledge for Sinhala and mixed-language retrieval. The CLI measures category hits in the top K and abstention on missing cases. Transfer and follow-up cases require conversational tests. Tune KNOWLEDGE_MIN_SCORE and KNOWLEDGE_TOP_K with reviewed results. The default 0.65 is provisional. Chunk sizes use word counts as a token estimate. No production accuracy or latency has been established.

For provider errors check the key, model access, rate limits and TOOL_TIMEOUT_SECONDS. A 503 on readiness can indicate missing credentials, an uninitialized schema, unavailable destinations or no active embeddings. Use a new session when testing a product change. Keep demo leases disabled.

Use ingest again for incremental changes. For scheduling, set KNOWLEDGE_REFRESH_ENABLED=true and schedule the CLI refresh command in Windows Task Scheduler or cron with backend as its working directory. This flag alone does not create a schedule. Refresh stages changes pending approval. Use POST /admin/knowledge/documents/{id}/revise to renew an unchanged source, then approve the new ID. Archive withdrawn information promptly. Background jobs run in-process. Check job records after restarts and rerun interrupted work.

To change embedding models, keep the live server on the old model while a CLI process uses the new 768-dimensional model and runs reindex. Verify retrieval before switching the server. Old model vectors remain available. Keep approvals paused during the switch. Run the CLI purge command on a schedule for CONVERSATION_RETENTION_DAYS. Live history is bounded in memory and expires via SESSION_TTL_SECONDS. Transcript tables are reserved for future use. Transfer metadata is persisted. Apply a separate file retention policy to audio.

## 5. Connect human officers last

Leave HUMAN_TRANSFER_ENABLED=false until a supervised test. The text page simulates handoff even when no extension is configured. Use fictional details. The legacy POST /turn always returns an audio path or EMPTY. It cannot execute actions.

1. Confirm OFFICE_OPEN, OFFICE_CLOSE, OFFICE_WEEKDAYS and OFFICE_HOLIDAYS in Asia/Colombo. Closed or unknown hours block real transfers.
2. Configure only approved internal directory numbers in TRANSFER_GENERAL_EXTENSION, TRANSFER_LEASING_EXTENSION, TRANSFER_AUTO_LOAN_EXTENSION and TRANSFER_FIXED_DEPOSIT_EXTENSION. Blank destinations are unavailable. The sample bridge expects local user extensions with two to ten digits.
3. On a staging FreeSWITCH host, install LuaSocket and lua-cjson for the mod_lua runtime. Give the service CAPITAL_INTERNAL_KEY matching INTERNAL_API_KEY. Load the module in freeswitch/scripts/capital_turn.lua with dofile and call the returned function with session and the recorded WAV path. Use this instead of the old HTTP call and playback for a given turn. The module plays audio itself. It assumes the API is on the same host.
4. Set HUMAN_TRANSFER_ENABLED=true only for the staging test and restart. The backend records a request after audio rendering, accepts a single authenticated claim within two minutes and returns the configured extension. Lua bridges and reports status. Test busy, no answer, caller disconnect and failure prompts. The calling loop must handle EMPTY, played, completed, unavailable, timeout, disconnected, busy and failed. Stop the loop after completion or disconnect. Verify bridge variables and cleanup against your dialplan. A request is not proof of a successful bridge.
5. Use DELETE /calls/{call_id} after each call with the internal key. Transfer IDs are unique per call until retention cleanup. Keep public access behind a controlled gateway and restrict the browser test page and legacy routes to trusted machines.

## 6. Backup and rollback

Use PostgreSQL client tools with an appropriate password prompt or protected credential file. Store backups securely. Verify a restore in a separate empty database with pgvector available.

~~~powershell
pg_dump -h 127.0.0.1 -p 55432 -U capital -Fc -f capital.dump capital
pg_restore -h 127.0.0.1 -p 55432 -U capital -d capital_restore --no-owner capital.dump
~~~

To roll back features, disable both flags, restore the legacy Lua loop and restart. Keep the database intact. Alembic downgrade to base removes all eight application tables. Use it only for disposable data or a planned rollback with a tested backup. Never delete the Compose volume as a routine upgrade step.
