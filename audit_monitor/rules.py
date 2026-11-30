"""기사 정리 규칙: URL 맞추기(중복 판단), 매체명, 보고 창, 같은 제목, 분류 A~E."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

CATEGORIES = {"A": "A 국감×공정위", "B": "B 국감×쟁점어", "C": "C 국감×기업", "D": "D 공정거래 일반", "E": "E 기타"}
DEFAULT_WINDOWS = (9, 12, 17)

# 상임위 공식 이름 (2026년에 바뀐 이름 포함). 보도자료에서 상임위를 찾을 때 쓴다
COMMITTEES = [
    "정무위원회", "과학기술정보방송통신위원회", "교육위원회", "국방위원회", "국토교통위원회", "국회운영위원회",
    "재정경제기획위원회", "농림축산식품해양수산위원회", "문화체육관광위원회", "보건복지위원회", "법제사법위원회",
    "산업통상자원중소벤처기업위원회", "여성가족위원회", "예산결산특별위원회", "외교통일위원회", "윤리특별위원회",
    "정보위원회", "특별위원회", "행정안전위원회", "기후에너지환경노동위원회",
]


def canonical_url(url: str) -> str:
    """중복 판단용 URL: https, 호스트 소문자, www.·m. 떼기, 끝 / 떼기, # 뒤 버리기 (쿼리는 남긴다)."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
    return urlunsplit(("https", host, parts.path.rstrip("/"), parts.query, ""))


def outlet_name(url: str, outlets: dict) -> str:
    """도메인 → 매체명. 가장 긴 접미사가 이긴다. 없으면 호스트명."""
    host = urlsplit(url).netloc.lower().split(":")[0]
    best = ""
    for domain in outlets:
        if (host == domain or host.endswith("." + domain)) and len(domain) > len(best):
            best = domain
    return outlets[best] if best else host.removeprefix("www.")


def report_window(t: datetime, hours=DEFAULT_WINDOWS) -> tuple[str, str]:
    """기사 시각 → (정렬키, 보고 창 이름).

    hours=(9, 12, 17): 전일 17시~09시는 그날 '09시 회차', 09~12시는 '12시 회차', 12~17시는 '17시 회차'.
    마지막 경계 뒤(17시 이후) 기사는 다음 날 첫 회차로 간다.
    """
    hours = sorted(int(h) for h in hours)
    if not hours or not all(0 <= h <= 23 for h in hours):
        raise ValueError(f"report_windows 는 0~23 사이 시각 목록이어야 합니다: {hours}")
    d = t.date()
    for i in range(1, len(hours)):
        if hours[i - 1] <= t.hour < hours[i]:
            return f"{d} {i + 1}", f"{d:%m/%d} {hours[i]:02d}시 회차 ({hours[i - 1]:02d}~{hours[i]:02d}시)"
    report_day = d + timedelta(days=1) if t.hour >= hours[-1] else d
    return f"{report_day} 1", f"{report_day:%m/%d} {hours[0]:02d}시 회차 (전일 {hours[-1]:02d}시~{hours[0]:02d}시)"


def title_key(title: str) -> str:
    """'같은 제목' 세기용: [말머리]와 기호·공백을 뺀 소문자."""
    return re.sub(r"[\W_]+", "", re.sub(r"\[[^\]]*\]", "", title)).lower()


def classify(text: str, hearing_terms, ftc_terms: dict, corp_terms=()) -> tuple[str, list[str], bool]:
    """(분류, 찾은 공정거래어, 국감 언급 여부). 규칙은 keywords.yaml 의 설명."""
    hearing = any(term in text for term in hearing_terms)
    strong = [t for t in ftc_terms.get("strong", []) if t in text]
    issue = [t for t in ftc_terms.get("issue", []) if t in text]
    corp = any(term in text for term in corp_terms)
    if hearing and strong:
        code = "A"
    elif hearing and issue:
        code = "B"
    elif hearing and corp:
        code = "C"
    elif strong or issue:
        code = "D"
    else:
        code = "E"
    return CATEGORIES[code], strong + issue, hearing


class Rules:
    """keywords.yaml 한 벌."""

    def __init__(self, config: dict):
        self.config = config
        self.groups: dict[str, list[str]] = config.get("groups") or {}
        self.excludes = config.get("exclude_title_contains") or []
        self.hearing_terms = config.get("hearing_terms") or []
        self.ftc_terms = config.get("ftc_terms") or {}
        self.corp_terms = config.get("corp_terms") or []
        self.windows = tuple(config.get("report_windows") or DEFAULT_WINDOWS)

    def classify(self, text: str) -> tuple[str, list[str], bool]:
        return classify(text, self.hearing_terms, self.ftc_terms, self.corp_terms)

    def excluded(self, title: str) -> bool:
        return any(x in title for x in self.excludes)

    def window(self, t: datetime) -> tuple[str, str]:
        return report_window(t, self.windows)
