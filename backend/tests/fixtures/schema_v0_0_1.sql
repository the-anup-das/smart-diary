-- The tables of the first release, v.0.0.1. Runs on PostgreSQL and SQLite.

CREATE TABLE users (
    id VARCHAR NOT NULL,
    email VARCHAR NOT NULL,
    password VARCHAR NOT NULL,
    name VARCHAR,
    preferences JSON,
    PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_users_email ON users (email);

CREATE TABLE journal_entries (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    content TEXT NOT NULL,
    date TIMESTAMP,
    created_at TIMESTAMP,
    updated_at TIMESTAMP,
    is_deleted BOOLEAN,
    deleted_at TIMESTAMP,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_journal_entries_date ON journal_entries (date);

CREATE TABLE feedback_reports (
    id VARCHAR NOT NULL,
    journal_entry_id VARCHAR NOT NULL,
    mood_score INTEGER,
    sentiment VARCHAR,
    grammar_score INTEGER,
    grammar_fixes JSON,
    open_loops JSON,
    cognitive_reframes JSON,
    content_hash VARCHAR,
    topics JSON,
    word_count INTEGER,
    unique_word_count INTEGER,
    new_words JSON,
    created_at TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE (journal_entry_id),
    FOREIGN KEY(journal_entry_id) REFERENCES journal_entries (id) ON DELETE CASCADE
);

CREATE TABLE open_loops (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    text TEXT NOT NULL,
    text_hash VARCHAR NOT NULL,
    status VARCHAR,
    source_entry_id VARCHAR,
    detected_at TIMESTAMP,
    resolved_at TIMESTAMP,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY(source_entry_id) REFERENCES journal_entries (id) ON DELETE SET NULL
);

CREATE INDEX ix_open_loops_text_hash ON open_loops (text_hash);
