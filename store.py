"""SQLite memory of every proposal and decision. This is what makes re-runs safe."""
import json
import sqlite3
from datetime import datetime, timezone
from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals(
  key TEXT PRIMARY KEY, kind TEXT, title TEXT, confidence TEXT, body TEXT,
  status TEXT DEFAULT 'pending',      -- pending | applying | approved | rejected | superseded
  reason TEXT DEFAULT '', error TEXT DEFAULT '', new_account_id TEXT DEFAULT '',
  first_seen TEXT, last_seen TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, at TEXT, summary TEXT);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path=None):
        self.db = sqlite3.connect(path or config.DB_PATH, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def sync(self, proposals, matched):
        """Add new proposals, refresh pending ones, never touch decided ones."""
        t, new, decided = now(), 0, 0
        with self.db:
            for p in proposals:
                row = self.db.execute("SELECT status FROM proposals WHERE key=?", (p["key"],)).fetchone()
                vals = (p["kind"], p["title"], p["confidence"], json.dumps(p), t, p["key"])
                if row is None:
                    self.db.execute("INSERT INTO proposals(kind,title,confidence,body,last_seen,key,first_seen) "
                                    "VALUES(?,?,?,?,?,?,?)", vals + (t,))
                    new += 1
                elif row["status"] in ("pending", "superseded"):
                    self.db.execute("UPDATE proposals SET kind=?,title=?,confidence=?,body=?,last_seen=?,"
                                    "status='pending' WHERE key=?", vals)
                else:
                    decided += 1
            keys = [p["key"] for p in proposals]
            gone = self.db.execute(
                f"UPDATE proposals SET status='superseded' WHERE status='pending' AND new_account_id='' "
                f"AND key NOT IN ({','.join('?' * len(keys))})", keys).rowcount
            s = {"matched_no_change": matched, "proposed": len(proposals), "new": new,
                 "already_decided": decided, "superseded": gone}
            self.db.execute("INSERT INTO runs(at,summary) VALUES(?,?)", (t, json.dumps(s)))
        return s

    def all(self):
        order = "CASE confidence WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, kind, title"
        return [self._row(r) for r in self.db.execute(f"SELECT * FROM proposals ORDER BY {order}")]

    def get(self, key):
        r = self.db.execute("SELECT * FROM proposals WHERE key=?", (key,)).fetchone()
        return self._row(r) if r else None

    @staticmethod
    def _row(r):
        return {**dict(r), "body": json.loads(r["body"])}

    def set(self, key, **f):
        with self.db:
            self.db.execute(f"UPDATE proposals SET {','.join(k + '=?' for k in f)} WHERE key=?", (*f.values(), key))

    def claim(self, key):
        """Atomic pending -> applying, so a double click cannot write twice."""
        with self.db:
            return self.db.execute("UPDATE proposals SET status='applying', error='' WHERE key=? AND status='pending'",
                                   (key,)).rowcount == 1

    def last_run(self):
        r = self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        return {"at": r["at"], **json.loads(r["summary"])} if r else None
