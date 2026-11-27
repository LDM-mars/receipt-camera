"""촬영·출력 기록 (data/booth.db, Python 기본 SQLite).

- 촬영 1번 = 1명(팀). 4컷도 1번으로 셈. 번호는 행사마다 1번부터.
- 출력은 다시 뽑은 것까지 따로 셈 (실제로 프린터로 보낸 것만).
"""
import csv
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from .config import LAYOUT_NAMES

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    started_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shots (
    id TEXT PRIMARY KEY,
    event_id INTEGER NOT NULL,
    number INTEGER NOT NULL,
    taken_at TEXT NOT NULL,
    layout TEXT NOT NULL,
    winner INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS shots_event ON shots(event_id, number);
CREATE TABLE IF NOT EXISTS prints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shot_id TEXT NOT NULL,
    event_id INTEGER NOT NULL,
    printed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS prints_event ON prints(event_id);
"""


class Stats:
    def __init__(self, path, now=datetime.now):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.now = now
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock, self.conn:
            self.conn.executescript(SCHEMA)
        if self.current_event() is None:
            self.new_event()

    def close(self):
        self.conn.close()

    def _ts(self):
        return self.now().strftime("%Y-%m-%d %H:%M:%S")

    def _one(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def _all(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def _write(self, sql, args=()):
        with self.lock, self.conn:
            return self.conn.execute(sql, args)

    # ---------- 행사 ----------

    def current_event(self):
        row = self._one("SELECT * FROM events ORDER BY id DESC LIMIT 1")
        return dict(row) if row else None

    def new_event(self, name=""):
        name = str(name or "").strip()[:60] or f"{self.now():%Y.%m.%d} 행사"
        self._write("INSERT INTO events (name, started_at) VALUES (?, ?)", (name, self._ts()))
        return self.current_event()

    # ---------- 촬영·출력 ----------

    def next_number(self):
        """(행사 번호, 다음 촬영 번호). 영수증을 만들기 전에 당첨인지 정하려고 씀."""
        event = self.current_event()
        row = self._one("SELECT COALESCE(MAX(number), 0) FROM shots WHERE event_id = ?", (event["id"],))
        return event["id"], row[0] + 1

    def add_shot(self, shot_id, event_id, number, layout, winner):
        self._write("INSERT INTO shots (id, event_id, number, taken_at, layout, winner) VALUES (?, ?, ?, ?, ?, ?)",
                    (shot_id, event_id, number, self._ts(), layout, int(bool(winner))))

    def has_print(self, shot_id):
        """이 사진을 이미 프린터로 뽑은 적이 있는지 (당첨 영수증을 두 번 뽑지 않으려고 씀)."""
        return self._one("SELECT COUNT(*) FROM prints WHERE shot_id = ?", (shot_id,))[0] > 0

    def add_print(self, shot_id):
        row = self._one("SELECT event_id FROM shots WHERE id = ?", (shot_id,))
        if row is None:
            return  # 기록에 없는 사진 (예: 기록 전에 찍은 사진)
        self._write("INSERT INTO prints (shot_id, event_id, printed_at) VALUES (?, ?, ?)",
                    (shot_id, row[0], self._ts()))

    # ---------- 보기 ----------

    def summary(self, event_id=None):
        event = self.current_event() if event_id is None else self._one(
            "SELECT * FROM events WHERE id = ?", (event_id,))
        if event is None:
            return None
        event = dict(event)
        eid = event["id"]
        event["shots"] = self._one("SELECT COUNT(*) FROM shots WHERE event_id = ?", (eid,))[0]
        event["prints"] = self._one("SELECT COUNT(*) FROM prints WHERE event_id = ?", (eid,))[0]
        event["winners"] = [dict(r) for r in self._all(
            "SELECT number, id AS shot_id, taken_at FROM shots WHERE event_id = ? AND winner = 1 ORDER BY number",
            (eid,))]
        return event

    def events(self):
        rows = self._all("""
            SELECT e.id, e.name, e.started_at,
                   (SELECT COUNT(*) FROM shots s WHERE s.event_id = e.id) AS shots,
                   (SELECT COUNT(*) FROM prints p WHERE p.event_id = e.id) AS prints
            FROM events e ORDER BY e.id DESC""")
        return [dict(r) for r in rows]

    def export_csv(self, event_id, folder):
        """행사 기록을 엑셀에서 열리는 CSV로 저장 (한글이 안 깨지게 BOM을 붙임). → 파일 경로"""
        event = self.summary(event_id)
        if event is None:
            raise KeyError(event_id)
        rows = self._all("""
            SELECT s.number, s.taken_at, s.id, s.layout, s.winner,
                   (SELECT COUNT(*) FROM prints p WHERE p.shot_id = s.id) AS prints
            FROM shots s WHERE s.event_id = ? ORDER BY s.number""", (event["id"],))
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r'[\\/:*?"<>|\s]+', "_", event["name"]).strip("_") or "행사"
        path = folder / f"{safe}-{event['id']}.csv"
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["행사", event["name"], "시작", event["started_at"],
                        "찍은 수", event["shots"], "뽑은 수", event["prints"]])
            w.writerow([])
            w.writerow(["번호", "시간", "사진 번호", "구성", "출력 횟수", "당첨"])
            for r in rows:
                w.writerow([r["number"], r["taken_at"], r["id"], LAYOUT_NAMES.get(r["layout"], r["layout"]),
                            r["prints"], "당첨" if r["winner"] else ""])
        return path
