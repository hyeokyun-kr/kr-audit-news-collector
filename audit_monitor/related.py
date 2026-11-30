"""관련 기사 검색: 쟁점의 회사·업종 이름으로 네이버 뉴스를 다시 찾는다 (국감 기사에 한정하지 않는다).

이미 공정위가 조사 중인지, 업계에서 시끄러웠던 주제인지 같은 배경을 볼 때 쓴다.

  audit-monitor related "가상마트 판매수수료"                  # 관련도순 20건
  audit-monitor related "가상마트 판매수수료" --sort date --n 30  # 최신순

결과는 data/related/ 에 검색어별 JSON 으로 남긴다 (index() 가 모아 읽는다).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from .config import KST
from .naver import DISPLAY, Naver, normalize
from .rules import outlet_name

SORTS = {"sim": "관련도순", "date": "최신순"}


def _cache_path(folder: Path, query: str, sort: str) -> Path:
    digest = hashlib.sha1(f"{sort}|{query}".encode("utf-8")).hexdigest()[:16]
    return folder / f"{digest}.json"


def search(client: Naver, query: str, folder: Path, outlets: dict, n: int = 20, sort: str = "sim",
           now: datetime | None = None) -> dict:
    """네이버 뉴스 검색 한 번. {query, sort, searched_at, total, items}. 결과를 folder 에 남긴다."""
    if sort not in SORTS:
        raise ValueError(f"sort 는 {', '.join(SORTS)} 중 하나입니다")
    data = client.request({"query": query, "display": max(1, min(n, DISPLAY)), "start": 1, "sort": sort})
    items = []
    for raw in data.get("items") or []:
        item = normalize(raw)
        if item:
            item["outlet"] = outlet_name(item["url"], outlets)
            item["published_at"] = item["published_at"].isoformat()
            items.append(item)
    record = {"query": query, "sort": sort, "searched_at": (now or datetime.now(KST)).isoformat(timespec="minutes"),
              "total": data.get("total", 0), "items": items}
    path = _cache_path(folder, query, sort)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return record


def index(folder: Path) -> dict[str, dict]:
    """지금까지 검색한 기사 전부. 원문 URL → 기사 (처음 찾은 검색어 포함)."""
    found: dict[str, dict] = {}
    for path in sorted(folder.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        for item in record["items"]:
            found.setdefault(item["url"], {**item, "query": record["query"]})
    return found
