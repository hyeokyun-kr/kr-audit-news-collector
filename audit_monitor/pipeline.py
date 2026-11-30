"""한 회차 수집: 잠금 → 기사 → 보도자료 → 회차 결과 → 누적 → (선택) Google 시트 → (선택) Drive.

시트·Drive 가 실패해도 로컬 결과는 남는다. 다음 실행(또는 audit-monitor sheets sync / drive sync) 때 빠진 것을 올린다.
종료 코드: 0 정상(또는 다른 컴퓨터가 수집 중이라 건너뜀), 2 설정 문제, 3 시트 기록 실패, 4 Drive 업로드 실패.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta

from . import excel
from . import press as press_mod
from .config import KST, Settings, parse_time
from .lock import SETTLE_SECONDS, STALE_MINUTES, FileStatus, Lock
from .naver import Naver, NaverError
from .rules import CATEGORIES, Rules, canonical_url, outlet_name, title_key
from .store import Store

SOURCE_LABEL = {"hub": "네이버 뉴스 검색 (NAVER API HUB), 게시일순", "developers": "네이버 뉴스 검색 (네이버 개발자센터), 게시일순"}


class UsageError(ValueError):
    """기간·설정이 잘못됨 (종료 코드 2)."""


def _warn(text: str) -> None:
    print(text, file=sys.stderr)


def _jsonable(a: dict) -> dict:
    return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in a.items() if k != "sort_key"}


def connect_sheets(settings: Settings, client=None, google: dict | None = None) -> list:
    """설정된 시트 전부 (명령줄 sheets sync·check·unlock 용)."""
    conf = (settings.google() if google is None else google).get("sheets")
    if not conf:
        return []
    from . import sheets
    return sheets.connect(conf, client)


def connect_primary(conf: dict, client=None):
    """기준 시트(첫째)만. 잠금·이어 받기는 이 시트로만 한다. 둘째 시트부터는 올릴 때 따로 연다."""
    from . import sheets
    return sheets.open_sheet(conf, sheets.open_client(conf, client), 0)


def sync_sheets(conf: dict, primary, store: Store, rules: Rules, client=None, log=print) -> int:
    """시트마다 따로 올린다. 한 시트가 실패해도 나머지는 올린다. → 실패한 시트 수"""
    from . import sheets
    failed = 0
    opened = None
    for i in range(len(conf["spreadsheets"])):
        try:
            if i == 0 and primary is not None:
                db = primary
            else:
                opened = opened or sheets.open_client(conf, client)
                db = sheets.open_sheet(conf, opened, i)
            added, logged_runs, press_added = db.sync(store, rules)
            log(f"시트({db.name}): 기사 {added}건 · 보도자료 {press_added}건 추가 · 회차 {logged_runs}건 기록")
        except Exception as exc:
            failed += 1
            _warn(f"⚠ Google 시트 {i + 1} 기록 실패 ({type(exc).__name__}: {exc})\n"
                  f"  로컬 결과는 정상입니다. 다음 실행(또는 audit-monitor sheets sync) 때 빠진 것을 올립니다.")
    return failed


# ── 기사 ──────────────────────────────────────────────────────

def collect_articles(client: Naver, rules: Rules, outlets: dict, store: Store, since: datetime, until: datetime,
                     now: datetime, log=print) -> tuple[list[dict], list[dict], list[list]]:
    """(기사, 제외한 기사, 검색어별 통계). 같은 기사(맞춘 URL)를 여러 검색어가 잡으면 한 줄로 합친다."""
    merged: dict[str, dict] = {}
    query_stats = []
    for group, queries in rules.groups.items():
        for query in queries:
            items, truncated = client.collect(query, since, until)
            query_stats.append([group, query, len(items), "도달 — 일부 누락 가능" if truncated else ""])
            log(f"  {group:<8} {query:<20} {len(items):>4}건{'  ⚠ 1,000건 상한' if truncated else ''}")
            for item in items:
                key = canonical_url(item["url"])
                entry = merged.setdefault(key, {**item, "groups": [], "queries": []})
                if group not in entry["groups"]:
                    entry["groups"].append(group)
                entry["queries"].append(query)

    stamp = now.strftime("%Y-%m-%d %H:%M")
    articles, excluded = [], []
    for key, a in merged.items():
        a["outlet"] = outlet_name(a["url"], outlets)
        a["sort_key"], a["window"] = rules.window(a["published_at"])
        a["category"], a["ftc_terms"], a["hearing"] = rules.classify(a["title"] + " " + a["description"])
        first = store.first_seen(key)
        a["first_seen"] = first or stamp
        a["is_new"] = first is None
        (excluded if rules.excluded(a["title"]) else articles).append(a)

    # '같은 제목' = 이번 회차에서 제목이 같은 기사 수 (자기 포함. 엑셀에는 2 이상일 때만 적는다)
    title_counts: dict[str, int] = {}
    for a in articles:
        title_counts[title_key(a["title"])] = title_counts.get(title_key(a["title"]), 0) + 1
    for a in articles:
        a["dup_count"] = title_counts[title_key(a["title"])]
    for a in excluded:
        a["dup_count"] = 1
    # 분류 순(A→E), 그 안에서 최신순
    articles.sort(key=lambda a: (a["category"], -a["published_at"].timestamp()))
    return articles, excluded, query_stats


# ── 보도자료 ──────────────────────────────────────────────────

def collect_press(store: Store, rules: Rules, since: datetime, until: datetime, sheet_db=None, fetcher=None,
                  now: datetime | None = None) -> tuple[list[dict], str]:
    """새 보도자료를 받아 저장소에 더한다. 실패해도 기사 수집은 계속한다. (새 보도자료, 결과 문구)"""
    try:
        known = store.press_urls()
        if sheet_db is not None:
            try:
                known |= sheet_db.press_urls()
            except Exception:
                pass  # 시트를 못 읽으면 이 컴퓨터 기록만으로 거른다. 시트에 올릴 때 다시 거른다
        start = since.date() - timedelta(days=press_mod.LOOKBACK_DAYS)
        items, stats = press_mod.collect(start, until.date() + timedelta(days=1), known, rules, fetcher, now)
        store.add_press(items)
        return items, press_mod.stats_text(stats)
    except Exception as exc:
        return [], f"⚠ 보도자료 수집 실패 ({type(exc).__name__}: {exc})"


# ── 누적 내보내기 ─────────────────────────────────────────────

def cumulative_articles(store: Store, rules: Rules) -> list[dict]:
    """지금까지 모은 기사 (제외어 제목 빼고). 분류는 지금 규칙으로 다시 붙인다."""
    rows = []
    for _, r in store.articles():
        if rules.excluded(r["title"]):
            continue
        r = dict(r)
        r["published_at"] = datetime.fromisoformat(r["published_at"])
        r["category"], r["ftc_terms"], r["hearing"] = rules.classify(r["title"] + " " + r["description"])
        r["dup_count"] = 1
        rows.append(r)
    rows.sort(key=lambda r: (r["category"], -r["published_at"].timestamp()))
    return rows


def export_all(settings: Settings, store: Store, rules: Rules) -> tuple[int, int]:
    """out/articles_all.xlsx·.csv, out/press_all.xlsx·.csv. (기사 수, 보도자료 수)"""
    settings.out.mkdir(parents=True, exist_ok=True)
    articles = cumulative_articles(store, rules)
    excel.write_articles(settings.out / "articles_all.xlsx", articles)
    excel.write_csv(settings.out / "articles_all.csv", excel.ARTICLE_HEADERS, excel.article_rows(articles))
    press_items = store.press()
    press_items.sort(key=lambda r: (r["category"], -date.fromisoformat(r["date"]).toordinal()))
    excel.write_press(settings.out / "press_all.xlsx", press_items, title="누적 보도자료")
    excel.write_csv(settings.out / "press_all.csv", excel.PRESS_HEADERS, excel.press_rows(press_items))
    return len(articles), len(press_items)


# ── 한 회차 ───────────────────────────────────────────────────

def run(settings: Settings, since: str | None = None, until: str | None = None, *, press: bool = True,
        sheets: bool = True, drive: bool = True, naver: Naver | None = None, fetcher=None, sheet_client=None,
        drive_client=None, now: datetime | None = None, settle: float = SETTLE_SECONDS, sleep=None,
        log=print) -> int:
    clock = (lambda: now) if now else None  # 시험에서 시각을 정하면 잠금도 그 시각을 쓴다
    now = (now or datetime.now(KST)).replace(second=0, microsecond=0)
    store = Store(settings.db_path)
    try:
        try:
            google = settings.google()
        except Exception as exc:
            _warn(f"⚠ {settings.google_file().name} 을 읽지 못했습니다 ({type(exc).__name__}: {exc}). 로컬 파일만 씁니다.")
            google = {}
        dbs = []  # 기준 시트 하나 (연결했을 때만)
        if sheets and google.get("sheets"):
            try:
                dbs = [connect_primary(google["sheets"], sheet_client)]
            except Exception as exc:
                _warn(f"⚠ Google 시트에 연결하지 못했습니다 ({type(exc).__name__}: {exc})\n"
                      f"  이 컴퓨터의 잠금 파일과 기록으로 진행합니다.")
        lock_args = {"settle_seconds": settle, "now": clock, **({"sleep": sleep} if sleep else {})}
        lock = None
        holder = None
        if dbs:
            try:
                lock = Lock(dbs[0].status(), settings.computer, **lock_args)
                holder = lock.acquire()
            except Exception as exc:
                _warn(f"⚠ 시트 '실행 상태'를 읽지 못했습니다 ({type(exc).__name__}: {exc}). 잠금 파일을 씁니다.")
                lock, dbs = None, []
        if lock is None:
            lock = Lock(FileStatus(settings.lock_path), settings.computer, **lock_args)
            holder = lock.acquire()
        if holder:
            log(f"다른 컴퓨터({holder})가 수집 중이라 이번 회차는 건너뜁니다. "
                f"{STALE_MINUTES}분 넘게 같으면 audit-monitor unlock 으로 풀 수 있습니다 ({lock.status.describe()}).")
            return 0
        try:
            return _run(settings, google, store, dbs, since, until, press, sheets, drive, naver, fetcher,
                        sheet_client, drive_client, now, log)
        finally:
            try:
                lock.release()
            except Exception as exc:
                _warn(f"⚠ 실행 상태를 '대기'로 돌리지 못했습니다 ({exc}). {STALE_MINUTES}분 뒤 자동으로 풀립니다.")
    finally:
        store.close()


def _period(store: Store, dbs: list, since: str | None, until: str | None, now: datetime) -> tuple[datetime, datetime]:
    if since:
        start = parse_time(since)
    else:
        # 이 컴퓨터의 마지막 수집과 시트에 기록된 마지막 수집 중 늦은 쪽에서 이어 받는다
        candidates = [datetime.fromisoformat(v) for v in [store.last_until()] if v]
        if dbs and (sheet_last := dbs[0].last_until()):
            candidates.append(sheet_last)
        if not candidates:
            raise UsageError("수집 기록이 없습니다. 첫 실행은 --since \"YYYY-MM-DD HH:MM\" 이 필요합니다")
        start = max(candidates)
    end = parse_time(until) if until else now
    if start >= end:
        raise UsageError(f"기간 시작({start:%Y-%m-%d %H:%M})이 끝({end:%Y-%m-%d %H:%M})보다 늦거나 같습니다")
    return start, end


def _run(settings, google, store, dbs, since_text, until_text, do_press, do_sheets, do_drive, naver, fetcher,
         sheet_client, drive_client, now, log) -> int:
    since, until = _period(store, dbs, since_text, until_text, now)
    client_id, client_secret = settings.naver_keys
    if naver is None and not (client_id and client_secret):
        _warn(".env 에 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 이 필요합니다")
        return 2
    rules = Rules(settings.keywords())
    outlets = settings.outlets()
    try:
        client = naver or Naver(client_id, client_secret, settings.naver_api)
    except NaverError as exc:
        _warn(str(exc))
        return 2
    log(f"기간: {since:%Y-%m-%d %H:%M} ~ {until:%Y-%m-%d %H:%M} (KST)")

    articles, excluded, query_stats = collect_articles(client, rules, outlets, store, since, until, now, log)
    press_items, press_text = (([], "받지 않음 (--no-press)") if not do_press else
                               collect_press(store, rules, since, until, dbs[0] if dbs else None, fetcher, now))
    log(f"보도자료: {press_text}")

    run_id = now.strftime("%y%m%d_%H%M")
    out_dir = settings.out / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    if press_items:
        excel.write_press(out_dir / "press.xlsx", press_items)
    codes = list(CATEGORIES.values())
    info = [["수집 시각", now.strftime("%Y-%m-%d %H:%M")],
            ["기간", f"{since:%Y-%m-%d %H:%M} ~ {until:%Y-%m-%d %H:%M} (KST)"],
            ["출처", SOURCE_LABEL.get(client.api, "네이버 뉴스 검색, 게시일순")],
            ["검색어 수", len(query_stats)], ["API 호출", client.calls],
            ["기사 (중복 제거)", len(articles)],
            *[[code, sum(a["category"] == code for a in articles)] for code in codes],
            ["제외", len(excluded)],
            ["보도자료", f"{press_text} — 새 보도자료는 같은 폴더의 press.xlsx"],
            ["참고", "같은 기사를 여러 검색어가 잡으면 한 줄로 합쳤다. '같은 제목'은 이 회차에서 제목이 같은 기사 수(자기 포함, 1이면 비움)."]]
    excel.write_round(out_dir / "articles.xlsx", articles, excluded, query_stats, info)
    raw = {"collected_at": now.isoformat(), "since": since.isoformat(), "until": until.isoformat(),
           "computer": settings.computer, "api_calls": client.calls, "queries": query_stats,
           "articles": [_jsonable(a) for a in articles], "excluded": [_jsonable(a) for a in excluded],
           "press": press_items}
    (out_dir / "raw.json").write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")

    # 누적
    from .sheets import run_values
    store.upsert_articles([(canonical_url(a["url"]), _jsonable(a)) for a in articles + excluded])
    store.set_last_until(until.isoformat())
    store.add_run(run_id, raw, run_values(run_id, raw))
    total_articles, total_press = export_all(settings, store, rules)

    new_count = sum(a["is_new"] for a in articles)
    log(f"\nAPI 호출 {client.calls}회 · 기사 {len(articles)}건 (신규 {new_count}) · 제외 {len(excluded)}건")
    for code in codes:
        log(f"  {code:<12} {sum(a['category'] == code for a in articles):>5}건")
    log(f"회차:   {out_dir / 'articles.xlsx'}" + (f", press.xlsx ({len(press_items)}건)" if press_items else ""))
    log(f"누적:   {settings.out / 'articles_all.xlsx'} (기사 {total_articles}건 · 보도자료 {total_press}건)")

    status = 0
    if do_sheets and google.get("sheets"):
        # 시작할 때 기준 시트에 연결하지 못했으면 여기서 한 번 더 연다
        if sync_sheets(google["sheets"], dbs[0] if dbs else None, store, rules, sheet_client, log):
            status = 3

    drive_conf = google.get("drive")
    if do_drive and drive_conf:
        from . import drive as drive_mod
        if drive_mod.enabled(drive_conf):
            try:
                folders, files, link = drive_mod.sync(drive_conf, settings.out, drive_client)
                log(f"Drive:  회차 폴더 {folders}개 · 파일 {files}개 올림 ({link})")
            except drive_mod.LoginNeeded as exc:
                _warn(f"⚠ {exc}. 다시 로그인하세요: audit-monitor drive login\n  로그인하면 그동안의 회차를 한꺼번에 올립니다.")
                status = status or 4
            except ModuleNotFoundError as exc:
                _warn(f"⚠ Drive 업로드 건너뜀: 라이브러리({exc.name}) 없음. pip install \"kr-audit-news-collector[google]\"")
                status = status or 4
            except Exception as exc:
                _warn(f"⚠ Drive 업로드 실패 ({type(exc).__name__}: {exc}). 다음 실행 때 다시 올립니다.")
                status = status or 4
    return status
