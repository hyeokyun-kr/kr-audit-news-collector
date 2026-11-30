"""엑셀·CSV 쓰기: 회차 기사 목록, 회차 보도자료, 누적 기사·보도자료."""
from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from . import press as press_mod
from .rules import CATEGORIES

HEADER_FILL = PatternFill("solid", fgColor="DDE4EE")

ARTICLE_HEADERS = ["번호", "분류", "보고 창", "게시일시", "매체", "제목", "요약", "공정거래어", "같은 제목",
                   "검색 묶음", "검색어", "최초 수집", "원문 URL", "네이버 URL"]
ARTICLE_WIDTHS = [6, 14, 30, 17, 14, 60, 80, 18, 9, 22, 30, 17, 50, 40]
ARTICLE_LINKS = (13, 14)
PRESS_HEADERS = ["번호", "분류", "보도일", "출처", "구분", "기관·의원", "정당", "상임위원회", "자료제출기관",
                 "제목", "요약", "공정거래어", "원문 URL", "최초 수집"]
PRESS_WIDTHS = [6, 14, 11, 10, 10, 18, 12, 22, 18, 60, 80, 18, 50, 17]
PRESS_LINKS = (13,)


def write_sheet(ws, headers: list[str], rows: list[list], widths: list[int], link_cols=()) -> None:
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center")
    for row in rows:
        ws.append(row)
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = width
    for col in link_cols:
        for r in range(2, ws.max_row + 1):
            cell = ws.cell(row=r, column=col)
            if cell.value:
                cell.hyperlink = cell.value
                cell.font = Font(color="1F5FBF", underline="single")
    ws.freeze_panes = "A2"
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions


def article_rows(articles: list[dict]) -> list[list]:
    return [
        [i, a["category"], a["window"], a["published_at"].strftime("%Y-%m-%d %H:%M"), a["outlet"], a["title"],
         a["description"], ", ".join(a["ftc_terms"]), a["dup_count"] if a["dup_count"] > 1 else "",
         ", ".join(a["groups"]), ", ".join(a["queries"]), a["first_seen"], a["url"], a["naver_url"]]
        for i, a in enumerate(articles, start=1)
    ]


def press_rows(items: list[dict]) -> list[list]:
    return [[i, r["category"], r["date"], r["source"], r["kind"], press_mod.org_label(r), r.get("party", ""),
             r.get("committee", ""), ", ".join(r.get("submitters", [])), r["title"], press_mod.summary(r),
             ", ".join(r.get("ftc_terms", [])), r["url"], r["first_seen"]]
            for i, r in enumerate(items, start=1)]


def write_round(path: Path, articles: list[dict], excluded: list[dict], query_stats: list[list], info: list[list]) -> None:
    """회차 기사 목록. 시트: 기사, 보고 창별, 검색어별, 제외, 수집 정보."""
    wb = Workbook()
    ws = wb.active
    ws.title = "기사"
    write_sheet(ws, ARTICLE_HEADERS, article_rows(articles), ARTICLE_WIDTHS, link_cols=ARTICLE_LINKS)

    codes = list(CATEGORIES.values())
    window_counts: dict[tuple[str, str], dict[str, int]] = {}
    for a in articles:
        counts = window_counts.setdefault((a["sort_key"], a["window"]), dict.fromkeys(codes, 0))
        counts[a["category"]] += 1
    write_sheet(wb.create_sheet("보고 창별"), ["보고 창", "전체"] + codes,
                [[w, sum(c.values())] + [c[k] for k in codes] for (_, w), c in sorted(window_counts.items())],
                [36, 8] + [16] * len(codes))
    write_sheet(wb.create_sheet("검색어별"), ["검색 묶음", "검색어", "기간 내 건수", "1,000건 상한"],
                query_stats, [14, 26, 12, 24])
    write_sheet(wb.create_sheet("제외"), ARTICLE_HEADERS, article_rows(excluded), ARTICLE_WIDTHS, link_cols=ARTICLE_LINKS)
    sheet = wb.create_sheet("수집 정보")
    for row in info:
        sheet.append(row)
    sheet.column_dimensions["A"].width = 18
    sheet.column_dimensions["B"].width = 80
    wb.save(path)


def write_press(path: Path, items: list[dict], title: str = "보도자료") -> None:
    wb = Workbook()
    write_sheet(wb.active, PRESS_HEADERS, press_rows(items), PRESS_WIDTHS, link_cols=PRESS_LINKS)
    wb.active.title = title
    wb.save(path)


def write_articles(path: Path, articles: list[dict], title: str = "누적 기사") -> None:
    wb = Workbook()
    write_sheet(wb.active, ARTICLE_HEADERS, article_rows(articles), ARTICLE_WIDTHS, link_cols=ARTICLE_LINKS)
    wb.active.title = title
    wb.save(path)


def write_csv(path: Path, headers: list[str], rows: list[list]) -> None:
    """엑셀에서 바로 열리게 UTF-8(BOM)으로 쓴다."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
