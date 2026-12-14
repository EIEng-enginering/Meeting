CREATE TABLE known_case(case_id TEXT PRIMARY KEY,sealed_title TEXT NOT NULL,sealed_consent TEXT,first_paired_utc TEXT NOT NULL,last_paired_utc TEXT NOT NULL);
CREATE TABLE local_session(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,sealed_body TEXT NOT NULL,created_utc TEXT NOT NULL);
CREATE TABLE local_note(ordinal INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE NOT NULL,session_id TEXT NOT NULL REFERENCES local_session(id),sealed_body TEXT NOT NULL,body_bytes INTEGER NOT NULL,created_utc TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'PENDING' CHECK(state IN ('PENDING','STORED','CONFLICT','REJECTED')),stored_seq INTEGER,sealed_receipt TEXT,last_error TEXT);
CREATE INDEX local_note_pending ON local_note(session_id,state,ordinal);
