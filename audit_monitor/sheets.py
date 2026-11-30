"""선택 기능: Google 시트에 기사·보도자료·회차를 덧붙인다 (google.yaml 의 sheets).

탭
  기사       왼쪽 12칸은 자동. '관련 쟁점 연번'·'검토 메모'는 사람이 쓴다
  보도자료   왼쪽 13칸은 자동. 정당·상임위원회·자료제출기관은 본문 첫머리에서 뽑아 빈칸·오류가 있을 수 있다
  회차       실행 기록. 다음 수집은 '기간 끝'의 가장 늦은 시각에서 이어 받는다
  실행 상태  지금 수집 중인 컴퓨터 (lock.py). 여러 컴퓨터가 동시에 돌지 않게 한다

규칙
  - 행을 덧붙이기만 한다. 기존 행을 고치거나 지우지 않는다
  - 칸은 1행의 칸 이름으로 찾는다. 사람이 칸을 추가하거나 순서를 바꿔도 된다('원문 URL' 이름은 그대로 둔다)
  - 중복은 시트의 '원문 URL' 칸으로 판단한다 (기사는 맞춘 URL 로 비교)
  - 값은 RAW 로 쓴다. 제목이 숫자·날짜·수식으로 바뀌지 않는다
  - 첫 시트가 잠금·이어 받기 기준이다. 둘째 시트부터는 since 뒤 기사·보도자료·회차만 올린다
"""
from __future__ import annotations

from datetime import datetime

from . import press as press_mod
from .config import KST, TIME_FMT
from .rules import CATEGORIES, Rules, canonical_url

CHUNK = 500
ARTICLE_TAB, PRESS_TAB, RUN_TAB, STATUS_TAB = "기사", "보도자료", "회차", "실행 상태"

# (칸 이름, 너비 px)
ARTICLE_COLUMNS = [
    ("분류", 110), ("보고 창", 210), ("게시일시", 120), ("매체", 110), ("제목", 380), ("요약", 420),
    ("공정거래어", 130), ("검색 묶음", 130), ("검색어", 170), ("최초 수집", 120),
    ("원문 URL", 260), ("네이버 URL", 200), ("관련 쟁점 연번", 110), ("검토 메모", 220),
]
PRESS_COLUMNS = [
    ("분류", 110), ("보도일", 90), ("출처", 80), ("구분", 80), ("기관·의원", 130), ("정당", 90),
    ("상임위원회", 170), ("자료제출기관", 130), ("제목", 380), ("요약", 420), ("공정거래어", 130),
    ("원문 URL", 260), ("최초 수집", 120), ("관련 쟁점 연번", 110), ("검토 메모", 220),
]
RUN_COLUMNS = [
    ("수집 회차", 110), ("수집 시각", 130), ("기간 시작", 130), ("기간 끝", 130), ("검색어 수", 80),
    ("API 호출", 80), ("기사 수", 80), ("신규 기사", 80),
    *[(name, 110) for name in CATEGORIES.values()],
    ("제외", 60), ("1,000건 상한 검색어", 220), ("실행 컴퓨터", 140), ("보도자료 신규", 90),
]
STATUS_COLUMNS = [("상태", 80), ("컴퓨터", 160), ("시각", 130), ("토큰", 90)]
HEADER_BG = {"red": 0.945, "green": 0.953, "blue": 0.957}
WHITE = {"red": 1, "green": 1, "blue": 1}


def _parse(text: str) -> datetime | None:
    try:
        return datetime.strptime(text.strip(), TIME_FMT).replace(tzinfo=KST)
    except (AttributeError, ValueError):
        return None


def _fmt_iso(text: str) -> str:
    return datetime.fromisoformat(text).strftime(TIME_FMT)


def _row(ws, a1_range: str, width: int) -> list[str]:
    values = ws.get(a1_range)
    row = values[0] if values else []
    return (row + [""] * width)[:width]


def _plain_rows(ws) -> dict:
    """2행부터: 굵게·배경색 없음, 위쪽 맞춤 (덧붙인 행이 머리 서식을 물려받지 않게)."""
    return {"repeatCell": {
        "range": {"sheetId": ws.id, "startRowIndex": 1},
        "cell": {"userEnteredFormat": {"textFormat": {"bold": False}, "backgroundColor": WHITE, "verticalAlignment": "TOP"}},
        "fields": "userEnteredFormat.textFormat.bold,userEnteredFormat.backgroundColor,userEnteredFormat.verticalAlignment"}}


def _append(ws, header: list[str], records: list[dict]) -> None:
    rows = [[record.get(name, "") for name in header] for record in records]
    for i in range(0, len(rows), CHUNK):
        ws.append_rows(rows[i:i + CHUNK], value_input_option="RAW",
                       insert_data_option="INSERT_ROWS", table_range="A1")
    ws.spreadsheet.batch_update({"requests": [_plain_rows(ws)]})


def article_values(r: dict, rules: Rules) -> dict:
    category, terms, _ = rules.classify(r["title"] + " " + r["description"])
    return {
        "분류": category, "보고 창": r.get("window", ""), "게시일시": _fmt_iso(r["published_at"]),
        "매체": r.get("outlet", ""), "제목": r["title"], "요약": r["description"],
        "공정거래어": ", ".join(terms), "검색 묶음": ", ".join(r.get("groups", [])),
        "검색어": ", ".join(r.get("queries", [])), "최초 수집": r.get("first_seen", ""),
        "원문 URL": r["url"], "네이버 URL": r.get("naver_url", ""),
    }


def press_values(r: dict, rules: Rules) -> dict:
    category, terms, _ = rules.classify(r["title"] + " " + r.get("body", ""))
    return {
        "분류": category, "보도일": r["date"], "출처": r["source"], "구분": r["kind"],
        "기관·의원": press_mod.org_label(r), "정당": r.get("party", ""), "상임위원회": r.get("committee", ""),
        "자료제출기관": ", ".join(r.get("submitters", [])), "제목": r["title"], "요약": press_mod.summary(r),
        "공정거래어": ", ".join(terms), "원문 URL": r["url"], "최초 수집": r.get("first_seen", ""),
    }


def run_values(run_id: str, raw: dict) -> dict:
    """회차 한 줄 (raw.json 내용으로)."""
    articles = raw.get("articles", [])
    values = {
        "수집 회차": run_id, "수집 시각": _fmt_iso(raw["collected_at"]),
        "기간 시작": _fmt_iso(raw["since"]), "기간 끝": _fmt_iso(raw["until"]),
        "검색어 수": len(raw.get("queries", [])), "API 호출": raw.get("api_calls", 0),
        "기사 수": len(articles), "신규 기사": sum(1 for a in articles if a.get("is_new")),
        "제외": len(raw.get("excluded", [])),
        "1,000건 상한 검색어": ", ".join(q[1] for q in raw.get("queries", []) if q[3]),
        "실행 컴퓨터": raw.get("computer", ""), "보도자료 신규": len(raw.get("press", [])),
    }
    for name in CATEGORIES.values():
        values[name] = sum(1 for a in articles if a.get("category") == name)
    return values


def open_client(conf: dict, client=None):
    """서비스 계정으로 gspread 클라이언트. client 는 시험용 가짜를 넣을 때."""
    if client is not None:
        return client
    import gspread  # 선택 의존성: pip install "kr-audit-news-collector[google]"
    key_file = conf["credentials_file"]
    if not key_file.exists():
        raise FileNotFoundError(f"서비스 계정 키 파일이 없습니다: {key_file.name}")
    return gspread.service_account(filename=str(key_file))


def open_sheet(conf: dict, client, i: int) -> "SheetDB":
    """google.yaml 의 spreadsheets 중 i 번째 (0 = 기준 시트: 잠금·이어 받기)."""
    entry = conf["spreadsheets"][i]
    return SheetDB(client.open_by_key(entry["id"]), since="" if i == 0 else (entry.get("since") or ""),
                   name=f"시트 {i + 1}")


def connect(conf: dict, client=None) -> list["SheetDB"]:
    """모든 시트 (첫째가 기준). 하나라도 열지 못하면 예외."""
    client = open_client(conf, client)
    return [open_sheet(conf, client, i) for i in range(len(conf["spreadsheets"]))]


class SheetStatus:
    """'실행 상태' 탭 A2:D2 (lock.py 가 읽고 쓴다)."""

    def __init__(self, ws):
        self.ws = ws

    def read(self) -> list[str]:
        return _row(self.ws, "A2:D2", 4)

    def write(self, row: list[str]) -> None:
        self.ws.update(values=[row], range_name="A2:D2", value_input_option="RAW")

    def describe(self) -> str:
        return f"시트 '{STATUS_TAB}' 탭 A2"


class SheetDB:
    """시트 하나. 탭이 없으면 만든다."""

    def __init__(self, sh, since: str = "", name: str = ""):
        self.sh = sh
        self.since = since
        self.name = name or "시트"
        self.tabs = {ws.title: ws for ws in sh.worksheets()}
        self.articles, self.article_header = self._ensure_tab(ARTICLE_TAB, ARTICLE_COLUMNS)
        self.press, self.press_header = self._ensure_tab(PRESS_TAB, PRESS_COLUMNS)
        self.runs, self.run_header = self._ensure_tab(RUN_TAB, RUN_COLUMNS, add_missing=True)
        self.status_ws, _ = self._ensure_tab(STATUS_TAB, STATUS_COLUMNS)

    @property
    def title(self) -> str:
        return getattr(self.sh, "title", "")

    def status(self) -> SheetStatus:
        return SheetStatus(self.status_ws)

    # ── 탭 ──

    def _ensure_tab(self, title: str, columns, add_missing: bool = False):
        """탭이 없으면 만들고, 1행이 비어 있으면 칸 이름을 쓴다. (탭, 1행 칸 이름)

        add_missing: 스크립트만 쓰는 탭은 새로 생긴 칸을 1행 끝에 덧붙인다.
        사람이 쓰는 탭은 칸 이름을 바꿨을 수 있으므로 덧붙이지 않는다.
        """
        ws = self.tabs.get(title)
        if ws is None:
            # 새 시트의 빈 기본 탭('시트1'·'Sheet1')은 첫 탭으로 다시 쓴다
            blank = next((name for name, w in self.tabs.items()
                          if name in ("시트1", "Sheet1") and not w.row_values(1)), None)
            if blank is not None:
                ws = self.tabs.pop(blank)
                ws.update_title(title)
            else:
                ws = self.sh.add_worksheet(title=title, rows=1000, cols=len(columns))
            self.tabs[title] = ws
        header = ws.row_values(1)
        if not header:
            header = [name for name, _ in columns]
            ws.update(values=[header], range_name="A1", value_input_option="RAW")
            self._style(ws, columns)
        elif add_missing:
            extra = [name for name, _ in columns if name not in header]
            if extra:
                header = header + extra
                if ws.col_count < len(header):
                    ws.add_cols(len(header) - ws.col_count)
                ws.update(values=[header], range_name="A1", value_input_option="RAW")
                self._style(ws, [(name, dict(columns).get(name, 120)) for name in header])
        return ws, header

    def _style(self, ws, columns) -> None:
        """머리 연회색·굵게·고정, 데이터 보통 글씨·위쪽 맞춤·한 줄, 칸 너비."""
        names = [name for name, _ in columns]
        requests = [
            {"repeatCell": {
                "range": {"sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0,
                          "endColumnIndex": len(names)},
                "cell": {"userEnteredFormat": {"textFormat": {"bold": True}, "backgroundColor": HEADER_BG,
                                               "verticalAlignment": "MIDDLE", "wrapStrategy": "CLIP"}},
                "fields": "userEnteredFormat.textFormat.bold,userEnteredFormat.backgroundColor,"
                          "userEnteredFormat.verticalAlignment,userEnteredFormat.wrapStrategy"}},
            _plain_rows(ws),
            {"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": 1},
                            "cell": {"userEnteredFormat": {"wrapStrategy": "CLIP"}},
                            "fields": "userEnteredFormat.wrapStrategy"}},
            {"updateSheetProperties": {
                "properties": {"sheetId": ws.id, "gridProperties": {"frozenRowCount": 1}},
                "fields": "gridProperties.frozenRowCount"}},
        ]
        for i, (_, width) in enumerate(columns):
            requests.append({"updateDimensionProperties": {
                "range": {"sheetId": ws.id, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                "properties": {"pixelSize": width}, "fields": "pixelSize"}})
        self.sh.batch_update({"requests": requests})

    # ── 이어 받기 ──

    def last_until(self) -> datetime | None:
        """회차 탭 '기간 끝'의 가장 늦은 시각 (어느 컴퓨터가 수집했든)."""
        if "기간 끝" not in self.run_header:
            return None
        times = [_parse(v) for v in self.runs.col_values(self.run_header.index("기간 끝") + 1)[1:]]
        times = [t for t in times if t]
        return max(times) if times else None

    # ── 기록 ──

    def press_urls(self) -> set[str]:
        """보도자료 탭에 이미 있는 원문 URL. 다른 컴퓨터가 받은 보도자료의 상세 페이지를 다시 받지 않게 한다."""
        if "원문 URL" not in self.press_header:
            raise RuntimeError("보도자료 탭 1행에 '원문 URL' 칸이 없어 중복을 확인할 수 없습니다")
        return {u for u in self.press.col_values(self.press_header.index("원문 URL") + 1)[1:] if u}

    def sync(self, store, rules: Rules) -> tuple[int, int, int]:
        """로컬 누적분 중 시트에 없는 기사·보도자료와 회차를 올린다. (기사 수, 회차 수, 보도자료 수)"""
        if "원문 URL" not in self.article_header:
            raise RuntimeError("기사 탭 1행에 '원문 URL' 칸이 없어 중복을 확인할 수 없습니다")
        url_col = self.article_header.index("원문 URL") + 1
        in_sheet = {canonical_url(u) for u in self.articles.col_values(url_col)[1:] if u}
        after = lambda iso: not self.since or iso[:16].replace("T", " ") >= self.since
        missing = [r for key, r in store.articles()
                   if key not in in_sheet and not rules.excluded(r["title"]) and after(r["published_at"])]
        missing.sort(key=lambda r: r["published_at"])
        if missing:
            _append(self.articles, self.article_header, [article_values(r, rules) for r in missing])
            self.articles.set_basic_filter()

        press_in_sheet = self.press_urls()
        press_missing = [r for r in store.press() if r["url"] not in press_in_sheet and r["date"] >= self.since[:10]]
        press_missing.sort(key=lambda r: (r["date"], r["source"]))
        if press_missing:
            _append(self.press, self.press_header, [press_values(r, rules) for r in press_missing])
            self.press.set_basic_filter()

        logged = set(self.runs.col_values(self.run_header.index("수집 회차") + 1)[1:])
        runs = [run["summary"] for run in store.runs()
                if run["run_id"] not in logged
                and (not self.since or run["until"][:16].replace("T", " ") > self.since)]
        if runs:
            _append(self.runs, self.run_header, runs)
        return len(missing), len(runs), len(press_missing)
