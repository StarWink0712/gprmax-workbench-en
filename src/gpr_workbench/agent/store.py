"""Local runs, tool evidence and review proposals, separate from graph state."""

import json
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4
from contextlib import contextmanager


def now():
    return datetime.now(timezone.utc).isoformat()


class AgentAuditStore:
    def __init__(self, database):
        self.database = database
        with self.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS agent_runs (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, model_id TEXT,
                    status TEXT NOT NULL, created_at TEXT NOT NULL, finished_at TEXT
                );
                CREATE TABLE IF NOT EXISTS agent_tool_events (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES agent_runs(id),
                    name TEXT NOT NULL, arguments TEXT NOT NULL, result TEXT,
                    status TEXT NOT NULL, created_at TEXT NOT NULL, finished_at TEXT
                );
                CREATE TABLE IF NOT EXISTS agent_proposals (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, run_id TEXT NOT NULL,
                    draft_id TEXT NOT NULL, base_version INTEGER NOT NULL, base_hash TEXT NOT NULL,
                    scene TEXT NOT NULL, changes TEXT NOT NULL, explanation TEXT NOT NULL,
                    status TEXT NOT NULL, created_at TEXT NOT NULL
                );
            """)

    @contextmanager
    def connection(self):
        with sqlite3.connect(self.database, timeout=10) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    def start(self, conversation_id, model_id):
        identifier = uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO agent_runs VALUES (?,?,?,'running',?,NULL)",
                         (identifier, conversation_id, model_id, now()))
        return identifier

    def recover_unfinished(self):
        """Called once at app startup after acquiring the solver directory lock."""
        with self.connection() as conn:
            conn.execute("UPDATE agent_runs SET status='interrupted',finished_at=? WHERE status='running'", (now(),))
            conn.execute("UPDATE agent_tool_events SET status='interrupted',finished_at=? WHERE status='running'", (now(),))

    def finish(self, run_id, status):
        with self.connection() as conn:
            conn.execute("UPDATE agent_runs SET status=?,finished_at=? WHERE id=?", (status, now(), run_id))
            conn.execute("UPDATE agent_tool_events SET status=?,finished_at=? WHERE run_id=? AND status='running'",
                         (status, now(), run_id))

    def tool_start(self, event_id, run_id, name, arguments):
        with self.connection() as conn:
            conn.execute("INSERT OR IGNORE INTO agent_tool_events VALUES (?,?,?,?,NULL,'running',?,NULL)",
                         (event_id, run_id, name, json.dumps(arguments, ensure_ascii=False, default=str), now()))

    def tool_end(self, event_id, result):
        with self.connection() as conn:
            conn.execute("UPDATE agent_tool_events SET result=?,status=?,finished_at=? WHERE id=?",
                         (json.dumps(result, ensure_ascii=False, default=str),
                          "error" if isinstance(result, dict) and result.get("error") else "complete", now(), event_id))

    def tools(self, conversation_id):
        with self.connection() as conn:
            rows = conn.execute("""SELECT e.* FROM agent_tool_events e JOIN agent_runs r ON r.id=e.run_id
                WHERE r.conversation_id=? ORDER BY e.created_at""", (conversation_id,)).fetchall()
        return [dict(row, arguments=json.loads(row["arguments"]),
                     result=json.loads(row["result"]) if row["result"] else None) for row in rows]

    def add_proposal(self, proposal):
        with self.connection() as conn:
            conn.execute("INSERT INTO agent_proposals VALUES (?,?,?,?,?,?,?,?,?,'pending',?)",
                         (proposal["id"], proposal["conversation_id"], proposal["run_id"], proposal["draft_id"],
                          proposal["base_version"], proposal["base_hash"],
                          json.dumps(proposal["scene"], ensure_ascii=False),
                          json.dumps(proposal["changes"], ensure_ascii=False), proposal["explanation"], now()))

    def proposals(self, conversation_id):
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM agent_proposals WHERE conversation_id=? ORDER BY created_at",
                                (conversation_id,)).fetchall()
        return [dict(row, scene=json.loads(row["scene"]), changes=json.loads(row["changes"])) for row in rows]

    def proposal(self, identifier):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM agent_proposals WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Parameter proposal not found.")
        return dict(row, scene=json.loads(row["scene"]), changes=json.loads(row["changes"]))

    def transition(self, identifier, status):
        with self.connection() as conn:
            updated = conn.execute("UPDATE agent_proposals SET status=? WHERE id=? AND status='pending'",
                                   (status, identifier)).rowcount
        if not updated:
            raise ValueError("This proposal has already been reviewed.")
        return True

    def delete_conversation(self, conversation_id):
        with self.connection() as conn:
            conn.execute(
                "DELETE FROM agent_tool_events WHERE run_id IN (SELECT id FROM agent_runs WHERE conversation_id=?)",
                (conversation_id,),
            )
            conn.execute("DELETE FROM agent_proposals WHERE conversation_id=?", (conversation_id,))
            conn.execute("DELETE FROM agent_runs WHERE conversation_id=?", (conversation_id,))
        return True
