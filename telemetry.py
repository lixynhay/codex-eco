"""Local counters. Only aggregate values per context request go to SQLite."""
from collections import OrderedDict, Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import os
import sqlite3
import uuid

VERSION = "0.6.0"
FIELDS = "session stamp version mode failed files snippets repeated chars ms limited read_errors".split()
SCHEMA = """CREATE TABLE IF NOT EXISTS calls(
 id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, stamp TEXT, version TEXT,
 mode TEXT, failed INTEGER, files INTEGER, snippets INTEGER, repeated INTEGER,
 chars INTEGER, ms REAL, limited INTEGER, read_errors INTEGER)"""


class Meter:
    def __init__(self):
        self.session = uuid.uuid4().hex[:16]
        self.seen = OrderedDict()
        self.totals = Counter(calls=0, failed=0, snippets=0, repeated=0,
                              chars=0, ms=0, unsaved=0)
        self.enabled = os.getenv("ECO_TELEMETRY", "1") != "0"

    def connect(self):
        base = os.getenv("ECO_DATA_DIR") or Path(os.getenv("LOCALAPPDATA") or
                                               Path.home()/".local"/"share")/"CodexEco"
        path = Path(base)
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return sqlite3.connect(path/"telemetry.sqlite3", timeout=0.1)

    def record(self, meta, text, failed, ms):
        if not self.enabled:
            return
        repeats = 0
        chunks = meta.get("chunks", [])
        for chunk in chunks:
            key = sha256((meta["root"]+"\0"+chunk).encode("utf-8","replace")).digest()
            if key in self.seen:
                repeats += 1
                self.seen.move_to_end(key)
            self.seen[key] = None
            if len(self.seen) > 4096:
                self.seen.popitem(last=False)
        self.totals.update(calls=1, failed=int(failed), snippets=len(chunks),
                           repeated=repeats, chars=len(text), ms=ms)
        row = (self.session, datetime.now(timezone.utc).isoformat(timespec="seconds"),
               VERSION, meta.get("mode","unknown")+("/"+meta["search"] if meta.get("search") in ("semantic","hybrid","rerank") else ""), int(failed), meta.get("files",0),
               len(chunks), repeats, len(text), round(ms,3),
               int(meta.get("limited",False)), meta.get("errors",0))
        try:
            with closing(self.connect()) as db, db:
                db.execute(SCHEMA)
                db.execute("INSERT INTO calls("+",".join(FIELDS)+") VALUES ("+
                           ",".join("?" for _ in row)+")", row)
                db.execute("DELETE FROM calls WHERE id <= last_insert_rowid()-10000")
        except (sqlite3.Error, OSError, RuntimeError):
            self.totals["unsaved"] += 1

    def stats(self):
        return dict(self.totals, ms=round(self.totals["ms"],3), session=self.session,
                    version=VERSION, enabled=self.enabled)

    def read(self, limit=5, ids=None):
        if not self.enabled:
            raise ValueError("Telemetry disabled")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("limit must be 1..50")
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            db.execute(SCHEMA)
            if ids is None:
                rows = db.execute("SELECT * FROM calls ORDER BY id DESC LIMIT ?",(limit,))
            else:
                rows = db.execute("SELECT * FROM calls WHERE id IN (?,?)",ids)
            return [dict(row) for row in rows]

    def benchmark(self, baseline, candidate):
        if any(type(x) is not int or x<=0 for x in (baseline,candidate)) or baseline==candidate:
            raise ValueError("Provide two distinct positive call IDs")
        rows = {r["id"]:r for r in self.read(ids=(baseline,candidate))}
        if len(rows)!=2 or any(r["failed"] for r in rows.values()):
            raise ValueError("Need two available successful calls")
        a,b = rows[baseline],rows[candidate]
        return dict(baseline=a,candidate=b,
                    delta={k:round(b[k]-a[k],3) for k in ("chars","ms","snippets","repeated")},
                    chars_change_pct=round(100*(b["chars"]/a["chars"]-1),2),
                    note="Candidate minus baseline. Verify same task and coverage. Eco output only.")
