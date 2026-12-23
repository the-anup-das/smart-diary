-- The tables create_all() made on PostgreSQL when 0009 was the newest revision.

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

CREATE INDEX ix_journal_entries_user_is_deleted_date ON journal_entries (user_id, is_deleted, date);

CREATE INDEX ix_journal_entries_user_id ON journal_entries (user_id);

CREATE INDEX ix_journal_entries_is_deleted ON journal_entries (is_deleted);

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

CREATE INDEX ix_decisions_user_id ON decisions (user_id);

CREATE TABLE chat_conversations (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    title VARCHAR,
    messages JSON,
    created_at TIMESTAMP WITHOUT TIME ZONE,
    updated_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_chat_conversations_user_id ON chat_conversations (user_id);

CREATE TABLE ai_feedback (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    ref_id VARCHAR,
    vote INTEGER NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_ai_feedback_user_id ON ai_feedback (user_id);

CREATE TABLE focus_plans (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    behaviour VARCHAR NOT NULL,
    category VARCHAR,
    objectives TEXT,
    problems TEXT,
    abstinence_days INTEGER,
    start_date VARCHAR NOT NULL,
    status VARCHAR,
    rules JSON,
    replacements JSON,
    created_at TIMESTAMP WITHOUT TIME ZONE,
    completed_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_focus_plans_user_id ON focus_plans (user_id);

CREATE TABLE mind_logs (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    date VARCHAR NOT NULL,
    builder VARCHAR NOT NULL,
    source VARCHAR,
    created_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_mind_logs_user_id ON mind_logs (user_id);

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
    emotion_labels JSON,
    distress_flag BOOLEAN,
    energy_data JSON,
    stimulation_data JSON,
    cognition_data JSON,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    model_provider VARCHAR,
    model_name VARCHAR,
    prompt_version VARCHAR,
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

CREATE INDEX ix_open_loops_status ON open_loops (status);

CREATE INDEX ix_open_loops_text_hash ON open_loops (text_hash);

CREATE INDEX ix_open_loops_user_id ON open_loops (user_id);

CREATE TABLE calm_sessions (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    entry_id VARCHAR,
    source VARCHAR,
    rumination_level VARCHAR,
    rumination_type VARCHAR,
    loop_thought TEXT,
    plan JSON,
    personalized BOOLEAN,
    source_hash VARCHAR,
    mind_before INTEGER,
    mind_after INTEGER,
    steps_completed INTEGER,
    duration_seconds INTEGER,
    note TEXT,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    started_at TIMESTAMP WITHOUT TIME ZONE,
    completed_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY(entry_id) REFERENCES journal_entries (id) ON DELETE SET NULL
);

CREATE INDEX ix_calm_sessions_user_id ON calm_sessions (user_id);

CREATE INDEX ix_calm_sessions_started_at ON calm_sessions (started_at);

CREATE TABLE focus_urges (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    plan_id VARCHAR,
    logged_at TIMESTAMP WITHOUT TIME ZONE,
    intensity INTEGER,
    acted BOOLEAN,
    trigger VARCHAR,
    note TEXT,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY(plan_id) REFERENCES focus_plans (id) ON DELETE SET NULL
);

CREATE INDEX ix_focus_urges_user_id ON focus_urges (user_id);

CREATE INDEX ix_focus_urges_logged_at ON focus_urges (logged_at);

CREATE TABLE focus_checkins (
    id VARCHAR NOT NULL,
    user_id VARCHAR NOT NULL,
    plan_id VARCHAR NOT NULL,
    date VARCHAR NOT NULL,
    urges INTEGER,
    gave_in BOOLEAN,
    sleep_ok BOOLEAN,
    note TEXT,
    created_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY(plan_id) REFERENCES focus_plans (id) ON DELETE CASCADE
);

CREATE INDEX ix_focus_checkins_plan_id ON focus_checkins (plan_id);

CREATE INDEX ix_focus_checkins_user_id ON focus_checkins (user_id);
