-- The tables create_all() made on PostgreSQL before the app used Alembic.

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
    date TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE,
    updated_at TIMESTAMP WITHOUT TIME ZONE,
    is_deleted BOOLEAN,
    deleted_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_journal_entries_date ON journal_entries (date);

CREATE TABLE decisions (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    topic VARCHAR NOT NULL,
    status VARCHAR,
    framework VARCHAR,
    factors JSON,
    options JSON,
    primary_option_id VARCHAR,
    expected_outcome TEXT,
    actual_outcome TEXT,
    review_date TIMESTAMP WITHOUT TIME ZONE,
    analysis_result JSON,
    created_at TIMESTAMP WITHOUT TIME ZONE,
    updated_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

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
    self_focus_score INTEGER,
    self_focus_feedback TEXT,
    repetitive_wording JSON,
    detected_decision VARCHAR,
    energy_data JSON,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    created_at TIMESTAMP WITHOUT TIME ZONE,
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
    detected_at TIMESTAMP WITHOUT TIME ZONE,
    resolved_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY(source_entry_id) REFERENCES journal_entries (id) ON DELETE SET NULL
);

CREATE INDEX ix_open_loops_text_hash ON open_loops (text_hash);
