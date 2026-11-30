"""시험용 가짜: 네이버 API, 공정위·국회도서관 화면, Google 시트, Drive.

기사·회사·의원·보도자료는 모두 지어낸 것이다. 네트워크에 접속하지 않는다.
"""
from __future__ import annotations

import sys
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audit_monitor.config import KST, Settings  # noqa: E402


def kst(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=KST)


def naver_item(title: str, url: str, when: str, description: str = "", naver_url: str = "") -> dict:
    """네이버 API 응답 항목 모양 (<b> 강조, RFC 2822 시각)."""
    return {"title": title, "originallink": url, "link": naver_url or url.replace("https://", "https://n.news.example/"),
            "description": description, "pubDate": format_datetime(kst(when))}


class FakeResponse:
    def __init__(self, status_code=200, data=None, text="", headers=None):
        self.status_code = status_code
        self._data = data
        self.text = text
        self.headers = headers or {}
        self.encoding = "utf-8"

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeNaverSession:
    """검색어 → 최신순 항목 목록. start·display 로 잘라 준다. errors 에 (검색어, start) → 상태 코드 목록."""

    def __init__(self, results: dict[str, list[dict]], errors: dict | None = None):
        self.results = results
        self.errors = errors or {}
        self.calls = []

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {}), "params": dict(params or {})})
        key = (params["query"], params["start"])
        if self.errors.get(key):
            return FakeResponse(self.errors[key].pop(0), {})
        items = sorted(self.results.get(params["query"], []), key=lambda i: kst_from_rfc(i["pubDate"]), reverse=True)
        start, display = params["start"], params["display"]
        return FakeResponse(200, {"total": len(items), "items": items[start - 1:start - 1 + display]})


def kst_from_rfc(text: str) -> datetime:
    from email.utils import parsedate_to_datetime
    return parsedate_to_datetime(text)


# ── 보도자료 화면 ──

def ftc_list_html(rows: list[tuple[str, str, str, str, str]]) -> str:
    """rows: (구분, 일련번호, 제목, 담당부서, 날짜)."""
    body = "".join(
        f'<tr>\n<td>{i}</td>\n<td>{kind}</td>\n<td class="p-subject">\n'
        f'<a href="/www/selectBbsNttView.do?key=12&amp;bordCd=3&amp;nttSn={serial}">\n'
        f'<span class="p-table__text">{title}</span>\n</a>\n</td>\n<td>{dept}</td>\n<td>{day}</td>\n</tr>\n'
        for i, (kind, serial, title, dept, day) in enumerate(rows, start=1))
    return f"<table><tbody>{body}</tbody></table>"


def ftc_detail_html(body: str) -> str:
    return f'<table><tr><th>내용</th><td class="p-table__content" colspan="3">{body}</td>\n</tr></table>'


def nanet_list_html(rows: list[dict]) -> str:
    """rows: controlNo, pubDate(YYYYMMDD), dpSereNm, dpPub, title. 제목은 사이트처럼 두 번 이스케이프한다."""
    import html as h
    tags = "".join(
        f'<input type="checkbox" name="chk" controlNo="{r["controlNo"]}" pubDate="{r["pubDate"]}" '
        f'dpSereNm="{r["dpSereNm"]}" dpPub="{r["dpPub"]}" title="{h.escape(h.escape(r["title"]))}">\n'
        for r in rows)
    return f"<form>{tags}</form>"


def nanet_detail_html(body: str) -> str:
    return f'<div class="assemInfo"><div class="assemInfoTxt">{body}</div></div>'


class FakeWebSession:
    """주소(+params) → 화면. robots 는 robots[호스트] 글자 (없으면 404)."""

    def __init__(self, pages=None, robots=None):
        self.pages = pages or {}
        self.robots = robots or {}
        self.calls = []
        self.headers = {}

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        if url.endswith("/robots.txt"):
            host = url.split("/")[2]
            if host in self.robots:
                return FakeResponse(200, text=self.robots[host])
            return FakeResponse(404, text="")
        handler = self.pages.get(url)
        if handler is None:
            return FakeResponse(404, text="")
        text = handler(params or {}) if callable(handler) else handler
        return FakeResponse(200, text=text)


# ── Google 시트 ──

def _col(a1: str) -> int:
    n = 0
    for ch in a1:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - 64)
    return n


class FakeWorksheet:
    _next_id = 100

    def __init__(self, spreadsheet, title, rows=1000, cols=26):
        FakeWorksheet._next_id += 1
        self.id = FakeWorksheet._next_id
        self.spreadsheet = spreadsheet
        self.title = title
        self.col_count = cols
        self.cells: list[list[str]] = []
        self.appends = []
        self.filters = 0

    # gspread 와 같은 이름의 메서드만
    def row_values(self, n):
        return list(self.cells[n - 1]) if len(self.cells) >= n else []

    def col_values(self, n):
        return [r[n - 1] if len(r) >= n else "" for r in self.cells]

    def get(self, a1_range):
        start, end = a1_range.split(":")
        r0 = int("".join(c for c in start if c.isdigit()))
        r1 = int("".join(c for c in end if c.isdigit()))
        c0, c1 = _col(start), _col(end)
        out = []
        for r in range(r0, r1 + 1):
            row = self.cells[r - 1] if len(self.cells) >= r else []
            vals = [row[c - 1] if len(row) >= c else "" for c in range(c0, c1 + 1)]
            while vals and vals[-1] == "":
                vals.pop()
            out.append(vals)
        return [v for v in out if v] if any(out) else []

    def update(self, values, range_name, value_input_option=None):
        assert value_input_option == "RAW"
        start = range_name.split(":")[0]
        r0 = int("".join(c for c in start if c.isdigit()))
        c0 = _col(start)
        for i, row in enumerate(values):
            r = r0 + i
            while len(self.cells) < r:
                self.cells.append([])
            line = self.cells[r - 1]
            while len(line) < c0 - 1 + len(row):
                line.append("")
            for j, v in enumerate(row):
                line[c0 - 1 + j] = "" if v is None else str(v)

    def append_rows(self, rows, value_input_option=None, insert_data_option=None, table_range=None):
        assert value_input_option == "RAW" and insert_data_option == "INSERT_ROWS"
        self.appends.append(len(rows))
        for row in rows:
            self.cells.append(["" if v is None else str(v) for v in row])

    def update_title(self, title):
        self.title = title

    def add_cols(self, n):
        self.col_count += n

    def set_basic_filter(self):
        self.filters += 1

    def get_all_values(self):
        return [list(r) for r in self.cells]


class FakeSpreadsheet:
    def __init__(self, key, title="가짜 시트", tabs=("Sheet1",)):
        self.id = key
        self.title = title
        self._tabs = [FakeWorksheet(self, t) for t in tabs]
        self.batches = 0

    def worksheets(self):
        return list(self._tabs)

    def worksheet(self, title):
        return next(w for w in self._tabs if w.title == title)

    def add_worksheet(self, title, rows, cols):
        ws = FakeWorksheet(self, title, rows, cols)
        self._tabs.append(ws)
        return ws

    def batch_update(self, body):
        assert "requests" in body
        self.batches += 1


class FakeSheetClient:
    def __init__(self, *spreadsheets):
        self.books = {s.id: s for s in spreadsheets}

    def open_by_key(self, key):
        return self.books[key]


# ── 작업 폴더 ──

@pytest.fixture
def home(tmp_path) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    (h / ".env").write_text("NAVER_CLIENT_ID=test-id\nNAVER_CLIENT_SECRET=test-secret\nCOMPUTER_NAME=시험PC\n",
                            encoding="utf-8")
    return h


@pytest.fixture
def settings(home) -> Settings:
    return Settings(home, env={"NAVER_CLIENT_ID": "test-id", "NAVER_CLIENT_SECRET": "test-secret",
                               "COMPUTER_NAME": "시험PC"})


@pytest.fixture
def small_keywords(home) -> Path:
    """검색어 두 묶음·세 개짜리 작업 폴더 사본 (기본 78개를 다 돌리지 않으려고)."""
    import yaml
    from audit_monitor.config import DEFAULTS
    config = yaml.safe_load((DEFAULTS / "keywords.yaml").read_text(encoding="utf-8"))
    config["groups"] = {"국감_공정위": ["국감 공정위", "정무위 국감"], "공정위_일반": ["공정위 과징금"]}
    path = home / "keywords.yaml"
    path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path
