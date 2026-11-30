"""보도자료: 공정위 보도·참고·설명자료와 국회도서관 「국회·국회의원 보도자료」.

출처
  - 공정위 누리집 (www.ftc.go.kr): 보도·참고자료 목록, 설명자료(언론 보도 해명) 목록. 공공누리 제1유형(출처표시)
  - 국회도서관 입법자료포털 (lnp.nanet.go.kr/policy/assemblyBodo): 국회의원·정당·입법지원기관 보도자료.
    의원실 전부가 아니라 국회도서관이 모은 것만 있고, 보도일 다음 날 올라오기도 한다

규칙
  - 목록과 상세 페이지만 읽는다. 첨부파일(PDF·한글)은 받지 않는다 (국회도서관 robots.txt 가 막는다)
  - 사이트마다 robots.txt 를 확인하고, 막혀 있으면 그 출처를 건너뛴다
  - 같은 사이트에는 1초에 한 번 이하로 요청한다
  - 이미 받은 보도자료(원문 URL 기준)는 상세 페이지를 다시 받지 않는다
  - 늦게 올라오는 자료를 잡으려고 기사 수집 기간보다 LOOKBACK_DAYS 일 앞부터 목록을 본다
"""
from __future__ import annotations

import html
import re
import time
from datetime import date, datetime
from urllib import robotparser
from urllib.parse import urlsplit

from .config import KST, USER_AGENT
from .rules import COMMITTEES, Rules

LOOKBACK_DAYS = 3
INTERVAL = 1.0
SUMMARY_CHARS = 500
FTC_MAX_PAGES = 5  # 한 쪽 50건. 국감 기간에도 며칠 치는 한두 쪽이다

FTC = "https://www.ftc.go.kr"
FTC_LIST = FTC + "/www/selectBbsNttList.do"
FTC_BOARDS = [  # (목록 key, 분류) — 보도·참고자료, 설명자료
    ("12", "01,02"),
    ("13", "03"),
]
NANET = "https://lnp.nanet.go.kr"
NANET_LIST = NANET + "/policy/assemblyBodo/list.do"
NANET_DETAIL = NANET + "/policy/assemblyBodo/detail.do?controlNo={}"
SOURCES = ("공정위", "국회도서관")


class PressError(RuntimeError):
    pass


# ── 받기 ──────────────────────────────────────────────────────

def _default_session():
    import requests
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    return session


class Fetcher:
    """사이트마다 robots.txt 를 지키고 요청 간격을 둔다."""

    def __init__(self, session=None, sleep=time.sleep, interval: float = INTERVAL):
        self.session = session or _default_session()
        self.sleep = sleep
        self.interval = interval
        self.robots: dict[str, robotparser.RobotFileParser] = {}
        self.last: dict[str, float] = {}
        self.calls = 0

    def allowed(self, url: str) -> bool:
        host = urlsplit(url).netloc
        if host not in self.robots:
            parser = robotparser.RobotFileParser()
            text = self._get(f"https://{host}/robots.txt", check=False)
            parser.parse(text.splitlines())
            self.robots[host] = parser
        return self.robots[host].can_fetch(USER_AGENT, url)

    def get(self, url: str, params: dict | None = None) -> str:
        return self._get(url, params)

    def _get(self, url: str, params: dict | None = None, check: bool = True) -> str:
        if check and not self.allowed(url):
            raise PressError(f"robots.txt 가 막는 주소입니다: {url}")
        host = urlsplit(url).netloc
        for attempt in range(1, 4):
            wait = self.interval - (time.monotonic() - self.last.get(host, 0.0))
            if wait > 0:
                self.sleep(wait)
            try:
                response = self.session.get(url, params=params, timeout=20)
            except Exception as exc:
                self.last[host] = time.monotonic()
                if attempt == 3:
                    raise PressError(f"네트워크 실패({type(exc).__name__}): {host}") from None
                self.sleep(2 ** attempt)
                continue
            self.last[host] = time.monotonic()
            self.calls += 1
            if response.status_code == 200:
                if not response.encoding or response.encoding.lower() == "iso-8859-1":
                    response.encoding = "utf-8"  # 두 사이트 모두 UTF-8 인데 머리에 문자셋을 안 적기도 한다
                return response.text
            if response.status_code == 404 and not check:
                return ""
            if response.status_code >= 500 and attempt < 3:
                self.sleep(2 ** attempt)
                continue
            raise PressError(f"HTTP {response.status_code}: {host}")
        raise AssertionError("unreachable")


def html_text(fragment: str) -> str:
    text = re.sub(r"<br\s*/?>|</p>|</li>|</div>", "\n", fragment, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ── 공정위 ────────────────────────────────────────────────────

_FTC_ROW = re.compile(
    r'<tr>\s*<td>\d+</td>\s*<td>([^<]*)</td>\s*<td class="p-subject">\s*<a href="([^"]+)">\s*'
    r'<span class="p-table__text">(.*?)</span>.*?</td>\s*<td>([^<]*)</td>\s*<td>(\d{4}-\d{2}-\d{2})</td>', re.S)


def ftc_list(f: Fetcher, start: date, end: date) -> list[dict]:
    items = []
    for key, category in FTC_BOARDS:
        for page in range(1, FTC_MAX_PAGES + 1):
            text = f.get(FTC_LIST, {"bordCd": "3", "key": key, "searchCtgry": category,
                                    "pageUnit": "50", "pageIndex": str(page)})
            rows = _FTC_ROW.findall(text)
            for kind, href, title, dept, day in rows:
                d = date.fromisoformat(day)
                serial = re.search(r"nttSn=(\d+)", html.unescape(href))
                if start <= d <= end and serial:
                    items.append({
                        "source": "공정위", "kind": kind.strip(), "org": dept.strip(), "date": day,
                        "title": html_text(title),
                        "url": f"{FTC}/www/selectBbsNttView.do?key={key}&bordCd=3&nttSn={serial.group(1)}",
                    })
            if not rows or date.fromisoformat(rows[-1][4]) < start:
                break
    return items


def ftc_body(page: str) -> str:
    m = re.search(r'<td[^>]*class="p-table__content"[^>]*>(.*?)</td>\s*</tr>', page, re.S)
    return html_text(m.group(1)) if m else ""


# ── 국회도서관 ────────────────────────────────────────────────

def nanet_list(f: Fetcher, start: date, end: date) -> list[dict]:
    items = []
    for page in range(1, 21):
        text = f.get(NANET_LIST, {"sDate": start.isoformat(), "eDate": end.isoformat(), "listNum": "100",
                                  "pageNum": str(page), "displaySort": "pubDateDesc"})
        rows = 0
        for tag in re.findall(r'<input type="checkbox"[^>]*>', text):
            # 제목이 두 번 이스케이프돼 있다 (&amp;apos;)
            attrs = {k: html.unescape(html.unescape(v)) for k, v in re.findall(r'(\w+)="([^"]*)"', tag)}
            if not attrs.get("controlNo", "").isdigit() or len(attrs.get("pubDate", "")) != 8:
                continue
            rows += 1
            p = attrs["pubDate"]
            items.append({
                "source": "국회도서관", "kind": attrs.get("dpSereNm", ""), "org": attrs.get("dpPub", ""),
                "date": f"{p[:4]}-{p[4:6]}-{p[6:]}", "title": attrs.get("title", "").strip(),
                "url": NANET_DETAIL.format(attrs["controlNo"]),
            })
        if rows < 100:
            break
    return items


def nanet_body(page: str) -> str:
    m = re.search(r'<div class="assemInfoTxt">(.*?)</div>', page, re.S)
    return html_text(m.group(1)) if m else ""


# ── 본문에서 뽑기 ─────────────────────────────────────────────

PARTIES = ["더불어민주당", "국민의힘", "조국혁신당", "개혁신당", "진보당", "기본소득당", "사회민주당", "무소속"]
# 본문에 나오는 옛 이름·약칭 → 공식 이름
COMMITTEE_ALIASES = {
    "기획재정위원회": "재정경제기획위원회", "환경노동위원회": "기후에너지환경노동위원회",
    "정무위": "정무위원회", "과방위": "과학기술정보방송통신위원회", "교육위": "교육위원회", "국방위": "국방위원회",
    "국토위": "국토교통위원회", "운영위": "국회운영위원회", "재경위": "재정경제기획위원회", "기재위": "재정경제기획위원회",
    "농해수위": "농림축산식품해양수산위원회", "문체위": "문화체육관광위원회", "복지위": "보건복지위원회",
    "법사위": "법제사법위원회", "산자위": "산업통상자원중소벤처기업위원회", "여가위": "여성가족위원회",
    "예결위": "예산결산특별위원회", "외통위": "외교통일위원회", "정보위": "정보위원회", "행안위": "행정안전위원회",
    "기후노동위": "기후에너지환경노동위원회", "환노위": "기후에너지환경노동위원회",
}
HEAD_CHARS = 1000  # 소속은 본문 첫머리에 나온다


def find_committee(text: str) -> str:
    """가장 먼저 나오는 상임위 (공식 이름·옛 이름·약칭). 약칭 뒤에 '원'·'기'가 붙으면(정무위원, 정무위기) 세지 않는다."""
    best = None
    for name in COMMITTEES + list(COMMITTEE_ALIASES):
        for m in re.finditer(re.escape(name) + ("" if name.endswith("위원회") else r"(?![원기])"), text):
            if best is None or m.start() < best[0]:
                best = (m.start(), COMMITTEE_ALIASES.get(name, name))
            break
    return best[1] if best else ""


def details(item: dict) -> dict:
    """의원 보도자료 본문 첫머리의 '국회 OO위원회 OOO 의원(정당, 지역)'과 '~로부터 제출받은'."""
    body = item.get("body", "")
    head = item["title"] + "\n" + body[:HEAD_CHARS]
    m = re.match(r"\s*([가-힣]{2,4})\s*(?:국회)?의원", item["org"]) if item["kind"] == "국회의원" else None
    member = m.group(1) if m else ""
    party = committee = ""
    if member:
        name = re.escape(member)
        parties = "|".join(PARTIES)
        # 'OOO 의원(정당, …)' 또는 '정당 OOO 의원'
        if m := (re.search(name + r"\s*(?:국회)?의원\s*\(\s*(" + parties + ")", head)
                 or re.search("(" + parties + r")[^.\n]{0,12}?" + name, head)):
            party = m.group(1)
        committee = find_committee(head)
    submitters = []
    for org in re.findall(r"([가-힣A-Za-z0-9·]+?)(?:으로|로)부터\s*(?:제출|받은|입수)", body):
        if org not in submitters and len(org) >= 2:
            submitters.append(org)
    return {"member": member, "party": party, "committee": committee, "submitters": submitters[:3]}


# ── 수집 ──────────────────────────────────────────────────────

def collect(start: date, end: date, known: set[str], rules: Rules, fetcher: Fetcher | None = None,
            now: datetime | None = None) -> tuple[list[dict], dict]:
    """start~end 보도일의 보도자료 중 known 에 없는 것. (새 보도자료, 출처별 통계)"""
    f = fetcher or Fetcher()
    stamp = (now or datetime.now(KST)).strftime("%Y-%m-%d %H:%M")
    stats: dict[str, dict] = {}
    new_items = []
    for source, lister, body_of in (("공정위", ftc_list, ftc_body), ("국회도서관", nanet_list, nanet_body)):
        stat = stats.setdefault(source, {"listed": 0, "new": 0, "error": ""})
        try:
            listed = lister(f, start, end)
        except PressError as exc:
            stat["error"] = str(exc)
            continue
        stat["listed"] = len(listed)
        for item in listed:
            if item["url"] in known:
                continue
            try:
                item["body"] = body_of(f.get(item["url"]))
            except PressError as exc:
                stat["error"] = str(exc)
                item["body"] = ""
            item.update(details(item))
            item["category"], item["ftc_terms"], item["hearing"] = rules.classify(item["title"] + " " + item["body"])
            item["first_seen"] = stamp
            known.add(item["url"])
            new_items.append(item)
            stat["new"] += 1
    # 분류 순(A→E), 그 안에서 최신순
    new_items.sort(key=lambda r: (r["category"], -date.fromisoformat(r["date"]).toordinal()))
    stats["calls"] = f.calls
    return new_items, stats


def summary(item: dict) -> str:
    text = re.sub(r"\s+", " ", item.get("body", "")).strip()
    return text[:SUMMARY_CHARS] + ("…" if len(text) > SUMMARY_CHARS else "")


def org_label(item: dict) -> str:
    return item.get("member") or item.get("org", "")


def stats_text(stats: dict) -> str:
    parts = []
    for source in SOURCES:
        s = stats.get(source, {})
        part = f"{source} 목록 {s.get('listed', 0)}건 중 신규 {s.get('new', 0)}건"
        if s.get("error"):
            part += f" (⚠ {s['error']})"
        parts.append(part)
    return " · ".join(parts)
