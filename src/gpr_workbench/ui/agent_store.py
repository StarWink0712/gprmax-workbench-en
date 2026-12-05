"""Independent SQLite conversation tables in the existing local database."""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4


class AgentStore:
    def __init__(self, database):
        self.database = database
        database.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS agent_conversations (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, model_id TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES agent_conversations(id),
                    role TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL,
                    status TEXT NOT NULL, created_at TEXT NOT NULL
                );
            """)

    @contextmanager
    def connection(self):
        with sqlite3.connect(self.database, timeout=10) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    def create(self, title="New Conversation", model_id=None):
        identifier = uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO agent_conversations VALUES (?,?,?,?)",
                         (identifier, title, model_id, self.now()))
        return identifier

    def get(self, identifier):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM agent_conversations WHERE id=?", (identifier,)).fetchone()
            return dict(row) if row else None

    def list(self, query=""):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM agent_conversations WHERE instr(lower(title),lower(?))>0 ORDER BY updated_at DESC",
                (query,),
            )]

    def messages(self, identifier):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM agent_messages WHERE conversation_id=? ORDER BY id", (identifier,))]

    def update(self, identifier, *, title=None, model_id=None):
        with self.connection() as conn:
            conn.execute(
                "UPDATE agent_conversations SET title=COALESCE(?,title),model_id=COALESCE(?,model_id),updated_at=? WHERE id=?",
                (title, model_id, self.now(), identifier),
            )
        return True

    def delete(self, identifier):
        with self.connection() as conn:
            conn.execute("DELETE FROM agent_messages WHERE conversation_id=?", (identifier,))
            conn.execute("DELETE FROM agent_conversations WHERE id=?", (identifier,))
        return True

    def append(self, identifier, role, text, source="", status="complete"):
        with self.connection() as conn:
            cursor = conn.execute("INSERT INTO agent_messages "
                                  "(conversation_id,role,text,source,status,created_at) VALUES (?,?,?,?,?,?)",
                                  (identifier, role, text, source, status, self.now()))
            conn.execute("UPDATE agent_conversations SET updated_at=? WHERE id=?", (self.now(), identifier))
            return cursor.lastrowid
