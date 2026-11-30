"""로컬 누적 저장소 (SQLite, data/monitor.sqlite).

articles  기사. 열쇠 = 맞춘 URL(rules.canonical_url). 다시 잡히면 최초 수집 시각만 두고 나머지를 이번 값으로 바꾼다
press     보도자료. 열쇠 = 원문 URL
runs      회차 기록 (시트 '회차' 탭과 같은 값)
meta      last_until = 마지막 수집의 끝 (다음 수집은 여기서 이어 받는다)

목록 값(검색 묶음·검색어·공정거래어·자료제출기관)은 JSON 글자로 둔다.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    url_key       TEXT PRIMARY KEY,
    url           TEXT NOT NULL,
    naver_url     TEXT,
    title         TEXT,
    description   TEXT,
    outlet        TEXT,
    published_at  TEXT,
    "window"      TEXT,
    category      TEXT,
    ftc_terms     TEXT,
    hearing       INTEGER,
    "groups"      TEXT,
    queries       TEXT,
    first_seen    TEXT
);
CREATE TABLE IF NOT EXISTS press (
    url         TEXT PRIMARY KEY,
    source      TEXT,
    kind        TEXT,
    org         TEXT,
    date        TEXT,
    title       TEXT,
    body        TEXT,
    member      TEXT,
    party       TEXT,
    committee   TEXT,
    submitters  TEXT,
    category    TEXT,
    ftc_terms   TEXT,
    hearing     INTEGER,
    first_seen  TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    run_id        TEXT PRIMARY KEY,
    collected_at  TEXT,
    since         TEXT,
    until         TEXT,
    computer      TEXT,
    summary       TEXT
);
CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
"""
ARTICLE_FIELDS = ["url", "naver_url", "title", "description", "outlet", "published_at", "window", "category",
                  "ftc_terms", "hearing", "groups", "queries", "first_seen"]
PRESS_FIELDS = ["url", "source", "kind", "org", "date", "title", "body", "member", "party", "committee",
                "submitters", "category", "ftc_terms", "hearing", "first_seen"]
LIST_FIELDS = {"ftc_terms", "groups", "queries", "submitters"}


def _cols(fields) -> str:
    """칸 이름은 따옴표로 감싼다 (window·groups 는 SQLite 예약어)."""
    return ", ".join(f'"{f}"' for f in fields)


def _encode(field: str, value):
    if field in LIST_FIELDS:
        return json.dumps(list(value or []), ensure_ascii=False)
    if field == "hearing":
        return int(bool(value))
    return value if value is not None else ""


def _decode(row: sqlite3.Row) -> dict:
    out = {}
    for key in row.keys():
        value = row[key]
        if key in LIST_FIELDS:
            value = json.loads(value or "[]")
        elif key == "hearing":
            value = bool(value)
        out[key] = value
    return out


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # ── 기사 ──

    def first_seen(self, url_key: str) -> str | None:
        row = self.db.execute("SELECT first_seen FROM articles WHERE url_key = ?", (url_key,)).fetchone()
        return row[0] if row else None

    def upsert_articles(self, records: list[tuple[str, dict]]) -> None:
        """(url_key, 기사) 목록. 이미 있으면 first_seen 은 그대로, 나머지 칸은 새 값. 행 순서(rowid)는 처음 넣은 순서."""
        cols = _cols(["url_key"] + ARTICLE_FIELDS)
        marks = ", ".join("?" * (len(ARTICLE_FIELDS) + 1))
        updates = ", ".join(f'"{f}" = excluded."{f}"' for f in ARTICLE_FIELDS if f != "first_seen")
        sql = f"INSERT INTO articles ({cols}) VALUES ({marks}) ON CONFLICT(url_key) DO UPDATE SET {updates}"
        with self.db:
            self.db.executemany(sql, [[key] + [_encode(f, a.get(f)) for f in ARTICLE_FIELDS] for key, a in records])

    def articles(self) -> list[tuple[str, dict]]:
        """(url_key, 기사), 처음 넣은 순서."""
        rows = self.db.execute(f"SELECT url_key, {_cols(ARTICLE_FIELDS)} FROM articles ORDER BY rowid")
        return [(row["url_key"], {k: v for k, v in _decode(row).items() if k != "url_key"}) for row in rows]

    # ── 보도자료 ──

    def press_urls(self) -> set[str]:
        return {row[0] for row in self.db.execute("SELECT url FROM press")}

    def add_press(self, items: list[dict]) -> None:
        sql = (f"INSERT OR IGNORE INTO press ({_cols(PRESS_FIELDS)}) "
               f"VALUES ({', '.join('?' * len(PRESS_FIELDS))})")
        with self.db:
            self.db.executemany(sql, [[_encode(f, item.get(f)) for f in PRESS_FIELDS] for item in items])

    def press(self) -> list[dict]:
        return [_decode(row) for row in self.db.execute(f"SELECT {_cols(PRESS_FIELDS)} FROM press ORDER BY rowid")]

    # ── 회차 ──

    def add_run(self, run_id: str, raw: dict, summary: dict) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?, ?, ?)",
                            (run_id, raw["collected_at"], raw["since"], raw["until"], raw.get("computer", ""),
                             json.dumps(summary, ensure_ascii=False)))

    def runs(self) -> list[dict]:
        rows = self.db.execute("SELECT run_id, collected_at, since, until, computer, summary FROM runs ORDER BY run_id")
        return [{**{k: row[k] for k in row.keys() if k != "summary"}, "summary": json.loads(row["summary"])}
                for row in rows]

    # ── 이어 받기 ──

    def last_until(self) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = 'last_until'").fetchone()
        return row[0] if row else None

    def set_last_until(self, iso: str) -> None:
        """더 늦은 시각일 때만 바꾼다 (과거 기간을 다시 받아도 이어 받기 기준이 뒤로 가지 않게)."""
        current = self.last_until()
        if current and iso <= current:
            return
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('last_until', ?)", (iso,))
