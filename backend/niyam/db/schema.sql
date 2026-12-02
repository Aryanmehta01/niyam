-- Niyam schema. Idempotent: safe to run repeatedly (python -m niyam.db.migrate).
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
  id            text PRIMARY KEY,                -- stable slug, e.g. md-12345
  source_type   text NOT NULL CHECK (source_type IN ('master_direction','master_circular','notification','faq')),
  rbi_id        text,
  title         text NOT NULL,
  department    text,
  reference_no  text,
  issued_on     date,
  url           text NOT NULL,
  pdf_url       text,
  content_hash  text NOT NULL,
  n_chunks      integer NOT NULL DEFAULT 0,
  fetched_at    timestamptz NOT NULL DEFAULT now(),
  meta          jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS documents_source_type_idx ON documents (source_type);
CREATE INDEX IF NOT EXISTS documents_issued_on_idx   ON documents (issued_on);
CREATE INDEX IF NOT EXISTS documents_department_idx  ON documents (department);

CREATE TABLE IF NOT EXISTS chunks (
  id            bigserial PRIMARY KEY,
  document_id   text NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  ordinal       integer NOT NULL,
  heading_path  text[] NOT NULL DEFAULT '{}',
  section_no    text,
  text          text NOT NULL,                   -- what the reader sees
  embed_text    text NOT NULL,                   -- title + heading path + text: embedded and BM25-indexed
  token_count   integer NOT NULL,
  char_start    integer,
  char_end      integer,
  embedding     vector(384),
  tsv           tsvector GENERATED ALWAYS AS (to_tsvector('english', embed_text)) STORED,
  meta          jsonb NOT NULL DEFAULT '{}'::jsonb,
  UNIQUE (document_id, ordinal)
);
CREATE INDEX IF NOT EXISTS chunks_document_idx  ON chunks (document_id);
CREATE INDEX IF NOT EXISTS chunks_tsv_idx       ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);

CREATE TABLE IF NOT EXISTS query_log (
  id            bigserial PRIMARY KEY,
  created_at    timestamptz NOT NULL DEFAULT now(),
  request_id    text,
  question      text NOT NULL,
  config        text NOT NULL,
  filters       jsonb NOT NULL DEFAULT '{}'::jsonb,
  retrieved     jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{chunk_id, score, rank}]
  abstained     boolean,
  abstain_reason text,
  model         text,
  timings_ms    jsonb NOT NULL DEFAULT '{}'::jsonb,
  usage         jsonb NOT NULL DEFAULT '{}'::jsonb,
  answer_hash   text
);
CREATE INDEX IF NOT EXISTS query_log_created_idx ON query_log (created_at);
