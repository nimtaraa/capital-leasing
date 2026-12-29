from alembic import op

revision = '001'
down_revision = None

DDL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE knowledge_sources(
 id bigserial PRIMARY KEY, source_url text UNIQUE NOT NULL, source_type text NOT NULL,
 title text, category text, language text DEFAULT 'en', trust_level text DEFAULT 'official',
 content_hash text, last_fetched_at timestamptz DEFAULT now(), last_successful_fetch_at timestamptz,
 status text DEFAULT 'ok', created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now());
CREATE TABLE knowledge_documents(
 id bigserial PRIMARY KEY, source_id bigint REFERENCES knowledge_sources NOT NULL,
 title text NOT NULL, category text NOT NULL, clean_content text NOT NULL,
 language text DEFAULT 'en', version int NOT NULL,
 approval_status text DEFAULT 'pending_review' CHECK(approval_status IN
 ('pending_review','approved','rejected','expired','archived','discovered','extracted')),
 effective_from timestamptz DEFAULT now(), effective_until timestamptz,
 approved_at timestamptz, approved_by text, metadata jsonb DEFAULT '{}',
 created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now(), UNIQUE(source_id,version));
CREATE UNIQUE INDEX one_live_version ON knowledge_documents(source_id) WHERE approval_status='approved';
CREATE TABLE knowledge_chunks(
 id bigserial PRIMARY KEY, document_id bigint REFERENCES knowledge_documents ON DELETE CASCADE,
 chunk_index int NOT NULL, heading text, content text NOT NULL, embedding vector(768) NOT NULL,
 embedding_model text NOT NULL, content_hash text, metadata jsonb DEFAULT '{}',
 created_at timestamptz DEFAULT now(), UNIQUE(document_id,embedding_model,chunk_index));
CREATE INDEX semantic ON knowledge_chunks USING hnsw(embedding vector_cosine_ops);
CREATE INDEX lexical ON knowledge_chunks USING gin(to_tsvector('simple',content));
CREATE TABLE branches(
 id bigserial PRIMARY KEY, document_id bigint REFERENCES knowledge_documents ON DELETE CASCADE,
 branch_name text NOT NULL, sinhala_name text, district text, address text NOT NULL,
 phone_numbers text[] DEFAULT '{}', email text, opening_hours text, source_url text,
 verification_status text DEFAULT 'pending_review', updated_at timestamptz DEFAULT now());
CREATE TABLE conversations(
 id bigserial PRIMARY KEY, call_id text UNIQUE NOT NULL, language text DEFAULT 'si',
 current_intent text, selected_product text, conversation_summary text,
 pending_action text, transfer_status text, started_at timestamptz DEFAULT now(), ended_at timestamptz);
CREATE TABLE conversation_messages(
 id bigserial PRIMARY KEY, conversation_id bigint REFERENCES conversations ON DELETE CASCADE,
 role text, content text, tool_name text, created_at timestamptz DEFAULT now());
CREATE TABLE transfer_requests(
 id uuid PRIMARY KEY, call_id text NOT NULL UNIQUE, department text NOT NULL, reason text,
 summary text, status text DEFAULT 'requested', requested_at timestamptz DEFAULT now(), completed_at timestamptz);
CREATE TABLE ingestion_jobs(
 id bigserial PRIMARY KEY, status text DEFAULT 'running', started_at timestamptz DEFAULT now(),
 completed_at timestamptz, pages_discovered int DEFAULT 0, pages_processed int DEFAULT 0,
 documents_processed int DEFAULT 0, failed_sources jsonb DEFAULT '[]', error_summary text);
"""


def upgrade():
    for statement in DDL.split(';'):
        if statement.strip():
            op.execute(statement)


def downgrade():
    for table in (
        'ingestion_jobs',
        'transfer_requests',
        'conversation_messages',
        'conversations',
        'branches',
        'knowledge_chunks',
        'knowledge_documents',
        'knowledge_sources',
    ):
        op.drop_table(table)
