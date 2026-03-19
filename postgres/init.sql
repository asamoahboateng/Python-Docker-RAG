-- Enable vector extension
CREATE EXTENSION IF NOT EXISTS vector;

-- Documents table: stores uploaded files and their PageIndex tree structures
CREATE TABLE IF NOT EXISTS documents (
    id          SERIAL PRIMARY KEY,
    filename    VARCHAR(255)  NOT NULL,          -- sanitised storage filename
    original_name VARCHAR(255) NOT NULL,         -- original upload filename
    file_path   TEXT          NOT NULL,          -- absolute path in container
    file_type   VARCHAR(50),                     -- pdf, md, txt, docx, html
    file_size   BIGINT,
    status      VARCHAR(50)   DEFAULT 'uploaded', -- uploaded | indexing | indexed | error
    error_message TEXT,
    tree_structure JSONB,                        -- PageIndex output tree (JSON)
    created_at  TIMESTAMPTZ   DEFAULT NOW(),
    updated_at  TIMESTAMPTZ   DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_documents_status ON documents (status);

-- Inference settings table
CREATE TABLE IF NOT EXISTS settings (
    key   VARCHAR(100) PRIMARY KEY,
    value TEXT NOT NULL
);
