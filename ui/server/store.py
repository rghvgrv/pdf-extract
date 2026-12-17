"""SQLite access: the jobs table (5.1). One connection, one lock; JSON fields stored as text."""
import json
import sqlite3
import threading

COLUMNS = {
    "id": "TEXT PRIMARY KEY", "filename": "TEXT", "sha256": "TEXT", "pages": "INTEGER",
    "scanned_pages": "INTEGER", "preset": "TEXT", "settings": "JSON",
    "status": "TEXT", "waiting_reason": "TEXT", "forced": "BOOL", "current_step": "INTEGER",
    "progress": "REAL", "eta_seconds": "INTEGER", "created_at": "TEXT", "started_at": "TEXT",
    "finished_at": "TEXT", "cancel_requested_at": "TEXT", "cancel_forced": "BOOL",
    "stop_reason": "TEXT", "partial": "BOOL", "output_dir": "TEXT",
    "summary": "JSON", "diagnostics": "JSON", "error": "TEXT",
}
JSON_FIELDS = {k for k, t in COLUMNS.items() if t == "JSON"}
BOOL_FIELDS = {k for k, t in COLUMNS.items() if t == "BOOL"}


class Store:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        cols = ", ".join(f"{k} {'TEXT' if t == 'JSON' else 'INTEGER' if t == 'BOOL' else t}"
                         for k, t in COLUMNS.items())
        with self.lock, self.db:
            self.db.execute(f"CREATE TABLE IF NOT EXISTS jobs ({cols})")

    @staticmethod
    def _out(row):
        job = {k: row[k] for k in row.keys() if k in COLUMNS}   # older databases have dropped columns
        for k in JSON_FIELDS:
            job[k] = json.loads(job[k]) if job[k] is not None else None
        for k in BOOL_FIELDS:
            job[k] = bool(job[k])
        return job

    @staticmethod
    def _in(fields):
        unknown = set(fields) - set(COLUMNS)
        if unknown:
            raise KeyError(f"unknown job fields: {sorted(unknown)}")
        return {k: json.dumps(v) if k in JSON_FIELDS and v is not None else v for k, v in fields.items()}

    def insert(self, job):
        data = self._in(job)
        with self.lock, self.db:
            self.db.execute(f"INSERT INTO jobs ({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                            list(data.values()))

    def update(self, job_id, **fields):
        data = self._in(fields)
        with self.lock, self.db:
            self.db.execute(f"UPDATE jobs SET {', '.join(f'{k} = ?' for k in data)} WHERE id = ?",
                            [*data.values(), job_id])

    def get(self, job_id):
        with self.lock:
            row = self.db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._out(row) if row else None

    def all(self, where="", args=()):
        with self.lock:
            rows = self.db.execute(f"SELECT * FROM jobs {where} ORDER BY created_at DESC, rowid DESC",
                                   args).fetchall()
        return [self._out(r) for r in rows]

    def delete(self, job_id):
        with self.lock, self.db:
            self.db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
