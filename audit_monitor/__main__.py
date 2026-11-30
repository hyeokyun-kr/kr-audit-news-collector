"""명령줄: audit-monitor [--home 작업폴더] <명령>

  init                         작업 폴더에 .env·keywords.yaml·outlets.yaml·google.example.yaml 만들기
  check                        돌릴 준비가 됐는지 점검 (네이버 시험 검색 1번, 시트·Drive 는 설정했을 때만)
  collect                      마지막 수집의 끝 ~ 지금 (어느 컴퓨터가 수집했든 이어 받는다)
    --since "YYYY-MM-DD HH:MM"   기간 시작 (첫 실행, 다시 받기)
    --until "YYYY-MM-DD HH:MM"   기간 끝 (회차 경계에 맞춰 끊기)
    --no-press --no-sheets --no-drive
  press --since YYYY-MM-DD     보도자료만 받기 [--until YYYY-MM-DD]
  related "검색어" ...          회사·업종 관련 기사 검색 [--n 20] [--sort sim|date]
  export                       누적 기사·보도자료를 out/ 에 다시 쓰기 (XLSX·CSV)
  sheets sync                  시트에 빠진 기사·보도자료·회차 올리기
  drive login | drive sync     Drive 로그인 / 빠진 회차 올리기
  unlock                       잠금 풀기 (멈춘 컴퓨터가 '실행 중'을 남겼을 때)
"""
from __future__ import annotations

import argparse
import shutil
import sys
from datetime import date, datetime, timedelta

from . import __version__
from .config import DEFAULTS, KST, Settings


def _settings(args) -> Settings:
    return Settings(args.home)


def cmd_init(args) -> int:
    s = _settings(args)
    s.home.mkdir(parents=True, exist_ok=True)
    made = []
    for source, target in (("env.example", ".env"), ("keywords.yaml", "keywords.yaml"),
                           ("outlets.yaml", "outlets.yaml"), ("google.example.yaml", "google.example.yaml")):
        path = s.home / target
        if not path.exists():
            shutil.copyfile(DEFAULTS / source, path)
            made.append(target)
    print(f"작업 폴더: {s.home}")
    print(f"만든 파일: {', '.join(made) if made else '없음 (이미 있음)'}")
    print("다음: .env 에 네이버 API 키를 넣고 audit-monitor check")
    return 0


def cmd_check(args, naver=None, fetcher=None, sheet_client=None, drive_client=None) -> int:
    """준비 상태 점검. 기사를 모으거나 회차를 기록하지 않는다(시트에 없는 탭은 만든다)."""
    from . import press as press_mod
    from .lock import FileStatus, Lock
    from .naver import Naver, NaverError
    from .pipeline import connect_sheets

    s = _settings(args)
    problems = 0

    def report(ok: bool, label: str, detail: str = ""):
        nonlocal problems
        problems += not ok
        print(f"  [{'OK' if ok else '고칠 것'}] {label}{' — ' + detail if detail else ''}")

    print(f"작업 폴더: {s.home}\n컴퓨터 이름: {s.computer}  (.env 의 COMPUTER_NAME 으로 바꿀 수 있음)")
    report(sys.version_info >= (3, 10), "파이썬 3.10 이상", sys.version.split()[0])
    try:
        config = s.keywords()
        n = sum(len(v) for v in config["groups"].values())
        report(True, "검색어", f"{s.config_file('keywords.yaml')} · 묶음 {len(config['groups'])}개 · 검색어 {n}개")
        report(True, "매체명", f"{s.config_file('outlets.yaml')} · 도메인 {len(s.outlets())}개")
    except Exception as exc:
        report(False, "검색어·매체명 설정", f"{type(exc).__name__}: {exc}")

    client_id, client_secret = s.naver_keys
    if naver is not None or (client_id and client_secret):
        try:
            client = naver or Naver(client_id, client_secret, s.naver_api)
            items = client.page("공정위", 1)
            report(True, f"네이버 뉴스 API ({client.api})", f"시험 검색 {len(items)}건")
        except NaverError as exc:
            report(False, "네이버 뉴스 API", str(exc))
    else:
        report(False, "네이버 API 키", ".env 에 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 이 없습니다")

    google = s.google()
    if google.get("sheets"):
        try:
            dbs = connect_sheets(s, sheet_client)
            first = dbs[0]
            report(True, "Google 시트", f"{len(dbs)}개 · 첫 시트 「{first.title}」 탭 {', '.join(first.tabs)}")
            print(f"         실행 상태: {Lock(first.status(), s.computer).text()}")
            last = first.last_until()
            print(f"         다음 수집 시작: {last:%Y-%m-%d %H:%M}" if last else "         다음 수집 시작: 시트에 기록 없음")
        except ModuleNotFoundError as exc:
            report(False, "Google 시트", f"라이브러리({exc.name}) 없음. pip install \"kr-audit-news-collector[google]\"")
        except Exception as exc:
            report(False, "Google 시트", f"{type(exc).__name__}: {exc}")
    else:
        print(f"  [참고] Google 시트 — 설정 안 함 ({s.google_file().name} 없음). 로컬 파일만 씁니다")
        print(f"         잠금: {Lock(FileStatus(s.lock_path), s.computer).text()} ({s.lock_path})")

    try:
        f = fetcher or press_mod.Fetcher()
        for source, url in (("공정위", press_mod.FTC_LIST), ("국회도서관", press_mod.NANET_LIST)):
            ok = f.allowed(url)
            report(ok, f"보도자료 출처 {source}", "robots.txt 허용" if ok else "robots.txt 가 막음. 이 출처는 건너뜁니다")
    except Exception as exc:
        report(False, "보도자료 출처", f"{type(exc).__name__}: {exc}")

    drive_conf = google.get("drive")
    if drive_conf:
        from . import drive as drive_mod
        if not drive_mod.enabled(drive_conf):
            print(f"  [참고] Drive 업로드 — 앱 열쇠({drive_conf['client_file'].name}) 없음. 올리지 않습니다")
        else:
            try:
                report(True, "Drive 업로드", drive_mod.status(drive_conf, drive_client))
            except drive_mod.LoginNeeded as exc:
                report(False, "Drive 업로드", f"{exc}. audit-monitor drive login")
            except ModuleNotFoundError as exc:
                report(False, "Drive 업로드", f"라이브러리({exc.name}) 없음. pip install \"kr-audit-news-collector[google]\"")
            except Exception as exc:
                report(False, "Drive 업로드", f"{type(exc).__name__}: {exc}")

    print("\n준비 완료. audit-monitor collect 로 수집합니다." if not problems else f"\n고칠 것 {problems}개.")
    return 0 if not problems else 1


def cmd_collect(args, **inject) -> int:
    from .pipeline import UsageError, run
    try:
        return run(_settings(args), args.since, args.until, press=not args.no_press, sheets=not args.no_sheets,
                   drive=not args.no_drive, **inject)
    except UsageError as exc:
        print(str(exc), file=sys.stderr)
        return 2


def cmd_press(args, fetcher=None) -> int:
    from . import press as press_mod
    from .rules import Rules
    from .store import Store

    s = _settings(args)
    start = date.fromisoformat(args.since)
    end = date.fromisoformat(args.until) if args.until else datetime.now(KST).date() + timedelta(days=1)
    store = Store(s.db_path)
    try:
        items, stats = press_mod.collect(start, end, store.press_urls(), Rules(s.keywords()), fetcher)
        store.add_press(items)
        total = len(store.press_urls())
    finally:
        store.close()
    print(press_mod.stats_text(stats))
    for item in items:
        print(f"  {item['category']:<12} {item['date']} {item['source']:<5} {press_mod.org_label(item):<12} {item['title'][:50]}")
    print(f"저장소에 {len(items)}건 더함 (누적 {total}건). 시트에 올리려면: audit-monitor sheets sync")
    return 1 if any(stats[src].get("error") for src in press_mod.SOURCES) else 0


def cmd_related(args, naver=None) -> int:
    from . import related
    from .naver import Naver

    s = _settings(args)
    client_id, client_secret = s.naver_keys
    if naver is None and not (client_id and client_secret):
        print(".env 에 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 이 필요합니다", file=sys.stderr)
        return 2
    client = naver or Naver(client_id, client_secret, s.naver_api)
    outlets = s.outlets()
    for query in args.queries:
        record = related.search(client, query, s.related_dir, outlets, args.n, args.sort)
        print(f"\n## 검색어 {record['query']!r} · 전체 {record['total']:,}건 · "
              f"{related.SORTS[record['sort']]} {len(record['items'])}건")
        for item in record["items"]:
            text = item["description"][:110] + ("…" if len(item["description"]) > 110 else "")
            print(f"{item['published_at'][:10]}  {item['outlet']}  {item['title']}\n    {text}\n    {item['url']}")
    return 0


def cmd_export(args) -> int:
    from .pipeline import export_all
    from .rules import Rules
    from .store import Store

    s = _settings(args)
    store = Store(s.db_path)
    try:
        n_articles, n_press = export_all(s, store, Rules(s.keywords()))
    finally:
        store.close()
    print(f"{s.out}: articles_all.xlsx·csv (기사 {n_articles}건), press_all.xlsx·csv (보도자료 {n_press}건)")
    return 0


def cmd_sheets(args, sheet_client=None) -> int:
    from .pipeline import sync_sheets
    from .rules import Rules
    from .store import Store

    s = _settings(args)
    if not s.google().get("sheets"):
        print(f"Google 시트 설정이 없습니다 ({s.google_file()}). google.example.yaml 을 참고하세요.", file=sys.stderr)
        return 2
    store = Store(s.db_path)
    try:
        failed = sync_sheets(s.google()["sheets"], None, store, Rules(s.keywords()), sheet_client)
    finally:
        store.close()
    return 3 if failed else 0


def cmd_drive(args, drive_client=None) -> int:
    from . import drive as drive_mod

    s = _settings(args)
    conf = s.google().get("drive")
    if not conf or not drive_mod.enabled(conf):
        print("Drive 설정(google.yaml 의 drive)이나 앱 열쇠(client_file)가 없습니다.", file=sys.stderr)
        return 2
    if args.action == "login":
        drive_mod.login(conf)
        print("Drive 로그인 완료.")
        return 0
    try:
        folders, files, link = drive_mod.sync(conf, s.out, drive_client)
    except drive_mod.LoginNeeded as exc:
        print(f"{exc}. audit-monitor drive login 을 실행하세요.", file=sys.stderr)
        return 4
    print(f"Drive: 회차 폴더 {folders}개 · 파일 {files}개 올림\n{link}")
    return 0


def cmd_unlock(args, sheet_client=None) -> int:
    from .lock import FileStatus, force_release
    from .pipeline import connect_primary

    s = _settings(args)
    if s.google().get("sheets"):
        status = connect_primary(s.google()["sheets"], sheet_client).status()
    else:
        status = FileStatus(s.lock_path)
    force_release(status, s.computer)
    print(f"잠금을 풀었습니다 ({status.describe()}).")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="audit-monitor", description="국정감사 기간 공정거래 기사·보도자료 수집기",
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--home", help="작업 폴더 (기본: AUDIT_MONITOR_HOME 또는 지금 폴더)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="작업 폴더에 설정 파일 만들기")
    sub.add_parser("check", help="돌릴 준비가 됐는지 점검")
    c = sub.add_parser("collect", help="한 회차 수집")
    c.add_argument("--since", help='시작 "YYYY-MM-DD HH:MM" (KST). 생략하면 마지막 수집의 끝')
    c.add_argument("--until", help='끝 "YYYY-MM-DD HH:MM" (KST). 생략하면 지금')
    c.add_argument("--no-press", action="store_true", help="보도자료(공정위·국회도서관)를 받지 않는다")
    c.add_argument("--no-sheets", action="store_true", help="Google 시트를 쓰지 않는다 (잠금도 잠금 파일로)")
    c.add_argument("--no-drive", action="store_true", help="Google Drive 에 올리지 않는다")
    pr = sub.add_parser("press", help="보도자료만 받기")
    pr.add_argument("--since", required=True, help="보도일 시작 YYYY-MM-DD")
    pr.add_argument("--until", help="보도일 끝 YYYY-MM-DD (생략하면 내일까지)")
    r = sub.add_parser("related", help="회사·업종 관련 기사 검색")
    r.add_argument("queries", nargs="+", metavar="query")
    r.add_argument("--n", type=int, default=20, help="검색어마다 몇 건 (최대 100, 기본 20)")
    r.add_argument("--sort", choices=["sim", "date"], default="sim", help="sim 관련도순(기본) / date 최신순")
    sub.add_parser("export", help="누적 기사·보도자료 XLSX·CSV 다시 쓰기")
    sh = sub.add_parser("sheets", help="Google 시트")
    sh.add_argument("action", choices=["sync"])
    d = sub.add_parser("drive", help="Google Drive")
    d.add_argument("action", choices=["login", "sync"])
    sub.add_parser("unlock", help="잠금 풀기")
    return p


COMMANDS = {"init": cmd_init, "check": cmd_check, "collect": cmd_collect, "press": cmd_press, "related": cmd_related,
            "export": cmd_export, "sheets": cmd_sheets, "drive": cmd_drive, "unlock": cmd_unlock}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # 출력할 수 없는 글자로 멈추지 않게 (윈도우 콘솔 등)
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = parser().parse_args(argv)
    return COMMANDS[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
