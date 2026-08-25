import sqlite3
import threading
import time

from . import proto

SUBJ_MAX = 72
BODY_MAX = 1200
SCHEMA = """
CREATE TABLE IF NOT EXISTS threads(
  id INTEGER PRIMARY KEY, subj TEXT, author TEXT, ts INTEGER, last INTEGER);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY, tid INTEGER, author TEXT, ts INTEGER, body TEXT);
CREATE INDEX IF NOT EXISTS posts_tid ON posts(tid, id);
"""


def clean(text, limit):
    return " ".join(str(text or "").split())[:limit].strip()


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()

    def _pages(self, total, per):
        return max(1, -(-total // per))

    def list_threads(self, page, per):
        with self.lock:
            total = self.db.execute("SELECT COUNT(*) FROM threads").fetchone()[0]
            pages = self._pages(total, per)
            page = max(0, min(page, pages - 1))
            rows = self.db.execute(
                "SELECT t.id, t.subj, t.author, t.last,"
                " (SELECT COUNT(*) FROM posts p WHERE p.tid = t.id) - 1 AS n"
                " FROM threads t ORDER BY t.last DESC LIMIT ? OFFSET ?",
                (per, page * per)).fetchall()
            out = []
            for r in rows:
                posts = self.db.execute(
                    "SELECT author, ts, body FROM posts WHERE tid = ? ORDER BY id",
                    (r["id"],)).fetchall()
                whole = {"ok": True, "i": r["id"], "s": r["subj"], "page": 0,
                         "pages": 1, "n": len(posts),
                         "posts": [{"a": q["author"], "t": q["ts"], "b": q["body"]}
                                   for q in posts]}
                out.append({"i": r["id"], "s": r["subj"], "a": r["author"],
                            "t": r["last"], "n": max(0, r["n"]),
                            "z": len(proto.encode(whole)[0])})
        return {"ok": True, "page": page, "pages": pages, "n": total, "threads": out}

    def get_thread(self, tid, page, per):
        with self.lock:
            head = self.db.execute("SELECT * FROM threads WHERE id = ?", (tid,)).fetchone()
            if head is None:
                return {"ok": False, "err": "no such thread"}
            total = self.db.execute("SELECT COUNT(*) FROM posts WHERE tid = ?", (tid,)).fetchone()[0]
            pages = self._pages(total, per)
            page = max(0, min(page, pages - 1))
            rows = self.db.execute(
                "SELECT author, ts, body FROM posts WHERE tid = ? ORDER BY id LIMIT ? OFFSET ?",
                (tid, per, page * per)).fetchall()
        return {"ok": True, "i": tid, "s": head["subj"], "page": page, "pages": pages,
                "n": total,
                "posts": [{"a": r["author"], "t": r["ts"], "b": r["body"]} for r in rows]}

    def post(self, author, subj, body):
        subj, body = clean(subj, SUBJ_MAX), clean(body, BODY_MAX)
        if not subj or not body:
            return {"ok": False, "err": "subject and body required"}
        now = int(time.time())
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO threads(subj, author, ts, last) VALUES(?,?,?,?)",
                (subj, clean(author, 12), now, now))
            tid = cur.lastrowid
            self.db.execute("INSERT INTO posts(tid, author, ts, body) VALUES(?,?,?,?)",
                            (tid, clean(author, 12), now, body))
            self.db.commit()
        return {"ok": True, "i": tid}

    def reply(self, author, tid, body):
        body = clean(body, BODY_MAX)
        if not body:
            return {"ok": False, "err": "body required"}
        now = int(time.time())
        with self.lock:
            if self.db.execute("SELECT 1 FROM threads WHERE id = ?", (tid,)).fetchone() is None:
                return {"ok": False, "err": "no such thread"}
            self.db.execute("INSERT INTO posts(tid, author, ts, body) VALUES(?,?,?,?)",
                            (tid, clean(author, 12), now, body))
            self.db.execute("UPDATE threads SET last = ? WHERE id = ?", (now, tid))
            self.db.commit()
        return {"ok": True, "i": tid}

    def count(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM threads").fetchone()[0]
