"""Local run journal shared by the research worker and Streamlit readers."""

import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from equity_research.models import ResearchResult


def usage(calls):
    """Summarize reported usage without treating missing prices as free calls."""
    tokens = sum((c.prompt_tokens or 0) + (c.completion_tokens or 0) for c in calls)
    partial = any(c.prompt_tokens is None or c.completion_tokens is None for c in calls)
    costs = [c.cost_usd for c in calls if c.cost_usd is not None]
    return len(calls), tokens, partial, sum(costs), len(calls) - len(costs)


class ActiveRun(RuntimeError):
    """Another tab has already submitted a job for this workspace."""


class History:
    """Open a short-lived connection per operation so concurrent graph branches can write."""

    def __init__(self, path: Path, workspace: str = "local"):
        self.workspace = workspace
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.touch(mode=0o600, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, started REAL, ended REAL, owner INTEGER,
                    question TEXT, tickers TEXT, architecture TEXT, demo INTEGER,
                    status TEXT, route TEXT, error TEXT, result TEXT,
                    calls INTEGER, tokens INTEGER, partial INTEGER, cost REAL, unpriced INTEGER
                );
                CREATE TABLE IF NOT EXISTS spans (
                    id TEXT PRIMARY KEY, run_id TEXT, parent TEXT, name TEXT, kind TEXT,
                    started REAL, ended REAL, inputs TEXT, outputs TEXT, error TEXT
                );
                CREATE TABLE IF NOT EXISTS charges (
                    run_id TEXT, day TEXT, amount INTEGER, estimated INTEGER
                );
                CREATE INDEX IF NOT EXISTS charge_day ON charges(day);
                CREATE INDEX IF NOT EXISTS charge_run ON charges(run_id);
                CREATE INDEX IF NOT EXISTS span_order ON spans(run_id, started);
            """)
            db.execute("BEGIN IMMEDIATE")
            fields = {row["name"] for row in db.execute("PRAGMA table_info(runs)")}
            if "workspace" not in fields:
                db.execute("ALTER TABLE runs ADD COLUMN workspace TEXT NOT NULL DEFAULT 'local'")
                db.execute("""INSERT INTO charges SELECT id,date(started,'unixepoch','localtime'),
                           round(cost*1000000000),0 FROM runs WHERE demo=0 AND cost>0""")
            db.execute("CREATE INDEX IF NOT EXISTS workspace_runs ON runs(workspace,started DESC)")
            for row in db.execute("SELECT DISTINCT owner FROM runs WHERE status='Running'"):
                try:
                    os.kill(row["owner"], 0)
                except ProcessLookupError:
                    db.execute(
                        """UPDATE runs SET status='Interrupted', ended=(
                            SELECT coalesce(max(coalesce(ended, started)),runs.started)
                            FROM spans WHERE run_id=runs.id
                        ) WHERE owner=? AND status='Running'""",
                        (row["owner"],),
                    )
                except PermissionError:
                    pass

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def start(self, request, architecture, demo):
        """Reserve the run before starting any external work."""
        run_id = uuid4().hex
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT id FROM runs WHERE workspace=? AND status='Running'", (self.workspace,)
            ).fetchone()
            if current:
                raise ActiveRun(current["id"])
            db.execute(
                """INSERT INTO runs
                (id,started,owner,question,tickers,architecture,demo,status,workspace)
                VALUES (?,?,?,?,?,?,?,'Running',?)""",
                (
                    run_id,
                    time.time(),
                    os.getpid(),
                    request["question"],
                    ", ".join(request["tickers"]),
                    architecture,
                    demo,
                    self.workspace,
                ),
            )
        return run_id

    def record(
        self,
        run_id,
        span_id,
        *,
        name=None,
        parent=None,
        kind=None,
        inputs=None,
        outputs=None,
        error=None,
    ):
        """Publish span starts and finishes independently for live readers."""
        now = time.time()
        with self.connection() as db:
            if not db.execute(
                "SELECT 1 FROM runs WHERE id=? AND workspace=?", (run_id, self.workspace)
            ).fetchone():
                raise LookupError("Run unavailable in this workspace.")
            if name is not None:
                db.execute(
                    """INSERT INTO spans
                    (id,run_id,parent,name,kind,started,inputs) VALUES (?,?,?,?,?,?,?)""",
                    (span_id, run_id, parent, name, kind, now, json.dumps(inputs)),
                )
            else:
                db.execute(
                    "UPDATE spans SET ended=?,outputs=?,error=? WHERE id=? AND run_id=?",
                    (now, json.dumps(outputs or {}), error, span_id, run_id),
                )
                routing = (outputs or {}).get("state_updates", {}).get("routing")
                if routing:
                    db.execute(
                        "UPDATE runs SET route=? WHERE id=? AND workspace=?",
                        (routing["final_route"], run_id, self.workspace),
                    )

    def finish(self, run_id, result: ResearchResult):
        """Commit the sanitized report and its summary in the same transaction."""
        status = "Complete" if result.report.claims and not result.limitations else "Partial"
        with self.connection() as db:
            db.execute(
                """UPDATE runs SET ended=?,status=?,result=?,calls=?,tokens=?,
                partial=?,cost=?,unpriced=? WHERE id=? AND workspace=?""",
                (
                    time.time(),
                    status,
                    result.model_dump_json(),
                    *usage(result.model_calls),
                    run_id,
                    self.workspace,
                ),
            )

    def fail(self, run_id, error):
        with self.connection() as db:
            db.execute(
                "UPDATE runs SET ended=?,status='Failed',error=? WHERE id=? AND workspace=?",
                (time.time(), error, run_id, self.workspace),
            )

    def runs(self):
        """List summaries without loading reports, prompts or source documents."""
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id,started,ended,question,tickers,
                architecture,demo,status,route,error,calls,tokens,partial,cost,unpriced
                FROM runs WHERE workspace=? ORDER BY started DESC""",
                    (self.workspace,),
                )
            ]

    def progress(self, run_id):
        """Cheap revision for the live monitor while waiting for long external calls."""
        with self.connection() as db:
            row = db.execute(
                """SELECT runs.status, count(spans.id), count(spans.ended)
                FROM runs LEFT JOIN spans ON runs.id=spans.run_id
                WHERE runs.id=? AND runs.workspace=? GROUP BY runs.id""",
                (run_id, self.workspace),
            ).fetchone()
            if row is None:
                raise LookupError("Run unavailable in this workspace.")
            return tuple(row)

    def read(self, run_id, *, include_spans=True):
        """Read a consistent snapshot of one run, including incomplete calls."""
        with self.connection() as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT * FROM runs WHERE id=? AND workspace=?", (run_id, self.workspace)
            ).fetchone()
            if row is None:
                raise LookupError("Run unavailable in this workspace.")
            run = dict(row)
            if not include_spans:
                return run, []
            spans = [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM spans WHERE run_id=? ORDER BY started,rowid", (run_id,)
                )
            ]
        for span in spans:
            for field in ("inputs", "outputs"):
                try:
                    value = json.loads(span[field] or "{}")
                    span[field] = value if isinstance(value, dict) else {}
                except ValueError:
                    span[field] = {}
                    span["error"] = "This trace event could not be decoded."
        return run, spans
