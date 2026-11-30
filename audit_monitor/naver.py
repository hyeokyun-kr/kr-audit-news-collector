"""네이버 뉴스 검색 API.

검색어당 최신순(sort=date)으로 100건씩 받다가 기간 시작보다 오래된 기사가 나오면 멈춘다.
API는 start 1,000까지만 주므로 그 안에서 기간 시작에 닿지 못하면 '1,000건 상한'으로 표시한다.
인증키는 로그·에러 문구에 넣지 않는다.
"""
from __future__ import annotations

import html
import random
import re
import time
from datetime import datetime
from email.utils import parsedate_to_datetime

from .config import KST

# 이름 → (주소, 아이디 머리, 비밀 머리). 응답 모양(items: title·originallink·link·description·pubDate)은 같다
ENDPOINTS = {
    "hub": ("https://naverapihub.apigw.ntruss.com/search/v1/news", "X-NCP-APIGW-API-KEY-ID", "X-NCP-APIGW-API-KEY"),
    "developers": ("https://openapi.naver.com/v1/search/news.json", "X-Naver-Client-Id", "X-Naver-Client-Secret"),
}
DISPLAY = 100
MAX_START = 1000
INTERVAL = 0.2  # 요청 사이 최소 간격(초)
ATTEMPTS = 4
_TAG_RE = re.compile(r"<[^>]+>")


class NaverError(RuntimeError):
    pass


def strip_markup(text: str) -> str:
    """검색 결과의 <b> 강조와 &quot; 같은 문자 참조를 없앤다."""
    return html.unescape(_TAG_RE.sub("", text or "")).strip()


def normalize(raw: dict) -> dict | None:
    """API 항목 → {title, description, url, naver_url, published_at(KST)}. 시각이나 주소가 없으면 None."""
    try:
        published_at = parsedate_to_datetime(raw.get("pubDate") or "")
    except (TypeError, ValueError):
        return None
    if published_at.tzinfo is None:
        return None
    url = raw.get("originallink") or raw.get("link") or ""
    if not url:
        return None
    return {
        "title": strip_markup(raw.get("title", "")),
        "description": strip_markup(raw.get("description", "")),
        "url": url,
        "naver_url": raw.get("link") or "",
        "published_at": published_at.astimezone(KST),
    }


def _default_session():
    import requests
    return requests.Session()


class Naver:
    def __init__(self, client_id: str, client_secret: str, api: str = "hub", session=None,
                 sleep=time.sleep, interval: float = INTERVAL):
        if api not in ENDPOINTS:
            raise NaverError(f"NAVER_API 는 {', '.join(ENDPOINTS)} 중 하나여야 합니다 (지금 {api!r})")
        self.endpoint, id_header, secret_header = ENDPOINTS[api]
        self.api = api
        self.headers = {id_header: client_id, secret_header: client_secret}
        self.session = session or _default_session()
        self.sleep = sleep
        self.interval = interval
        self.calls = 0
        self._last = 0.0

    def request(self, params: dict) -> dict:
        """한 번 호출. 429·5xx·네트워크 오류는 기다렸다 다시(최대 4번). → 응답 JSON."""
        public = f"query={params.get('query')!r} start={params.get('start')}"
        for attempt in range(1, ATTEMPTS + 1):
            wait = self.interval - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
            try:
                response = self.session.get(self.endpoint, headers=self.headers, params=params, timeout=20)
            except Exception as exc:  # requests.RequestException 과 그 밖의 연결 오류
                self._last = time.monotonic()
                if attempt == ATTEMPTS:
                    raise NaverError(f"네트워크 실패({type(exc).__name__}); {public}") from None
                self.sleep(2 ** attempt + random.random())
                continue
            self._last = time.monotonic()
            self.calls += 1
            if response.status_code == 200:
                return response.json()
            if response.status_code in (401, 403):
                raise NaverError(f"인증 실패 HTTP {response.status_code}; .env 의 NAVER_CLIENT_ID·NAVER_CLIENT_SECRET·"
                                 f"NAVER_API({self.api})와 뉴스 검색 API 사용 신청을 확인하세요")
            if response.status_code == 429 or response.status_code >= 500:
                if attempt == ATTEMPTS:
                    raise NaverError(f"HTTP {response.status_code} (호출 한도 또는 서버 오류); {public}")
                self.sleep(2 ** attempt + random.random())
                continue
            raise NaverError(f"HTTP {response.status_code}; {public}")
        raise AssertionError("unreachable")

    def page(self, query: str, start: int, sort: str = "date", display: int = DISPLAY) -> list[dict]:
        data = self.request({"query": query, "display": display, "start": start, "sort": sort})
        return data.get("items") or []

    def collect(self, query: str, since: datetime, until: datetime) -> tuple[list[dict], bool]:
        """since 이상 until 미만 기사. (항목, 1,000건 상한 도달)"""
        found = []
        start = 1
        while start + DISPLAY - 1 <= MAX_START:
            items = self.page(query, start)
            for raw in items:
                item = normalize(raw)
                if item is None:
                    continue
                if item["published_at"] < since:
                    return found, False
                if item["published_at"] < until:
                    found.append(item)
            if len(items) < DISPLAY:
                return found, False
            start += DISPLAY
        return found, True
