import csv
import json

from openpyxl import load_workbook

from audit_monitor import pipeline, press
from audit_monitor.lock import IDLE, RUNNING, FileStatus
from audit_monitor.naver import Naver
from audit_monitor.store import Store

from conftest import (FakeNaverSession, FakeWebSession, ftc_detail_html, ftc_list_html, kst, nanet_detail_html,
                      nanet_list_html, naver_item)

FTC_VIEW = "https://www.ftc.go.kr/www/selectBbsNttView.do?key=12&bordCd=3&nttSn=50002"
NANET_VIEW = "https://lnp.nanet.go.kr/policy/assemblyBodo/detail.do?controlNo=900001"


def naver_results(extra=None):
    """검색어 3개의 가짜 결과. 09:00 앞 기사가 하나씩 있어 거기서 멈춘다."""
    old = naver_item("지난 기사", "https://old.example/0", "2026-10-12 08:00")
    results = {
        "국감 공정위": [
            naver_item("<b>국감</b>서 공정위원장 질타", "https://www.gasang.example/a1", "2026-10-12 10:00", "가상 요약"),
            naver_item("[부고] 가상 인물", "https://b.example/obit", "2026-10-12 10:30"),
            naver_item("국감 공정위 담합 지적", "https://m.news1.kr/a3", "2026-10-12 09:30"),
            old,
        ],
        "정무위 국감": [
            naver_item("국감서 공정위원장 질타", "http://gasang.example/a1/", "2026-10-12 10:00", "가상 요약"),
            naver_item("정무위 국감, 가상전자 대표이사 증인 채택", "https://c.example/b1", "2026-10-12 11:00"),
            old,
        ],
        "공정위 과징금": [
            naver_item("공정위, 가상마트에 과징금", "https://d.example/d1", "2026-10-12 13:00"),
            naver_item("[속보] 공정위, 가상마트에 과징금", "https://e.example/d2", "2026-10-12 13:10"),
            old,
        ],
    }
    for query, items in (extra or {}).items():
        results[query] = items + results[query]
    return results


def press_site():
    def ftc_list(params):
        rows = [("보도자료", "50002", "가상마트 과징금 부과", "유통거래과", "2026-10-12")]
        return ftc_list_html(rows if params.get("key") == "12" and params.get("pageIndex") == "1" else [])

    def nanet_list(params):
        rows = [{"controlNo": "900001", "pubDate": "20261012", "dpSereNm": "국회의원", "dpPub": "홍길동 의원",
                 "title": "가상마트 판촉비 전가"}]
        return nanet_list_html(rows if params.get("pageNum") == "1" else [])

    return FakeWebSession(pages={
        press.FTC_LIST: ftc_list, press.NANET_LIST: nanet_list,
        FTC_VIEW: ftc_detail_html("공정거래위원회는 가상마트에 과징금을 부과했다."),
        NANET_VIEW: nanet_detail_html("국회 정무위원회 홍길동 의원(더불어민주당)은 국정감사에서 공정위에 물었다."),
    })


def run(settings, since=None, until=None, now="2026-10-12 18:05", results=None, web=None, **kw):
    naver = Naver("id", "secret", session=FakeNaverSession(results or naver_results()), sleep=lambda s: None, interval=0)
    fetcher = press.Fetcher(session=web or press_site(), sleep=lambda s: None, interval=0)
    code = pipeline.run(settings, since, until, naver=naver, fetcher=fetcher, now=kst(now), settle=0, log=lambda *a: None,
                        **kw)
    return code, naver


def sheet_rows(path, name):
    ws = load_workbook(path)[name]
    return [list(r) for r in ws.iter_rows(values_only=True)]


def test_first_round_writes_local_outputs(settings, small_keywords):
    code, naver = run(settings, "2026-10-12 09:00", "2026-10-12 18:00")
    assert code == 0
    round_dir = settings.out / "261012_1805"
    rows = sheet_rows(round_dir / "articles.xlsx", "기사")
    header, body = rows[0], rows[1:]
    col = {name: i for i, name in enumerate(header)}
    assert [r[col["제목"]] for r in body] == [
        "국감서 공정위원장 질타", "국감 공정위 담합 지적",            # A, 최신순
        "정무위 국감, 가상전자 대표이사 증인 채택",                    # C
        "[속보] 공정위, 가상마트에 과징금", "공정위, 가상마트에 과징금",  # D
    ]
    first = body[0]
    assert first[col["분류"]] == "A 국감×공정위"
    assert first[col["보고 창"]] == "10/12 12시 회차 (09~12시)"
    assert first[col["검색어"]] == "국감 공정위, 정무위 국감"     # 두 검색어가 잡은 같은 기사는 한 줄
    assert first[col["검색 묶음"]] == "국감_공정위"
    assert first[col["원문 URL"]] == "https://www.gasang.example/a1"
    assert body[1][col["매체"]] == "뉴스1"
    assert [r[col["같은 제목"]] for r in body[3:]] == [2, 2]
    assert [r[0] for r in sheet_rows(round_dir / "articles.xlsx", "제외")[1:]] == [1]
    by_query = sheet_rows(round_dir / "articles.xlsx", "검색어별")[1:]
    assert [r[:3] for r in by_query] == [["국감_공정위", "국감 공정위", 3], ["국감_공정위", "정무위 국감", 2],
                                          ["공정위_일반", "공정위 과징금", 2]]
    windows = sheet_rows(round_dir / "articles.xlsx", "보고 창별")[1:]
    assert [r[:2] for r in windows] == [["10/12 12시 회차 (09~12시)", 3], ["10/12 17시 회차 (12~17시)", 2]]

    raw = json.loads((round_dir / "raw.json").read_text(encoding="utf-8"))
    assert raw["since"] == "2026-10-12T09:00:00+09:00" and raw["until"] == "2026-10-12T18:00:00+09:00"
    assert raw["computer"] == "시험PC" and raw["api_calls"] == naver.calls == 3
    assert all(a["is_new"] for a in raw["articles"])
    assert [p["source"] for p in raw["press"]] == ["국회도서관", "공정위"]  # A 먼저
    assert sheet_rows(round_dir / "press.xlsx", "보도자료")[1][5] == "홍길동"

    store = Store(settings.db_path)
    assert len(store.articles()) == 6                       # 제외한 기사도 저장소에는 둔다
    assert store.last_until() == "2026-10-12T18:00:00+09:00"
    assert len(store.press()) == 2 and [r["run_id"] for r in store.runs()] == ["261012_1805"]
    store.close()
    with (settings.out / "articles_all.csv").open(encoding="utf-8-sig") as f:
        assert len(list(csv.reader(f))) == 1 + 5
    assert (settings.out / "articles_all.xlsx").exists() and (settings.out / "press_all.csv").exists()
    assert FileStatus(settings.lock_path).read()[0] == IDLE


def test_recollect_keeps_first_seen_and_resume_continues(settings, small_keywords):
    run(settings, "2026-10-12 09:00", "2026-10-12 18:00")
    # 같은 기간을 다시 받으면 신규 0, 최초 수집 시각 그대로, 보도자료는 이미 받아 새로 없음
    run(settings, "2026-10-12 09:00", "2026-10-12 18:00", now="2026-10-12 18:30")
    raw = json.loads((settings.out / "261012_1830" / "raw.json").read_text(encoding="utf-8"))
    assert not any(a["is_new"] for a in raw["articles"])
    assert {a["first_seen"] for a in raw["articles"]} == {"2026-10-12 18:05"}
    assert raw["press"] == [] and not (settings.out / "261012_1830" / "press.xlsx").exists()
    # --since 없이: 마지막 수집의 끝(18:00)부터
    late = naver_item("국감 가상플랫폼 수수료 공방", "https://f.example/n1", "2026-10-12 19:00")
    code, _ = run(settings, now="2026-10-12 20:00", results=naver_results({"국감 공정위": [late]}))
    assert code == 0
    raw = json.loads((settings.out / "261012_2000" / "raw.json").read_text(encoding="utf-8"))
    assert raw["since"] == "2026-10-12T18:00:00+09:00" and raw["until"] == "2026-10-12T20:00:00+09:00"
    assert [(a["title"], a["is_new"], a["window"]) for a in raw["articles"]] == [
        ("국감 가상플랫폼 수수료 공방", True, "10/13 09시 회차 (전일 17시~09시)")]
    store = Store(settings.db_path)
    assert len(store.articles()) == 7 and store.last_until() == "2026-10-12T20:00:00+09:00"


def test_first_run_needs_since(settings, small_keywords):
    try:
        run(settings)
    except pipeline.UsageError as exc:
        assert "--since" in str(exc)
    else:
        raise AssertionError("UsageError expected")
    assert FileStatus(settings.lock_path).read()[0] == IDLE  # 잠금은 풀고 끝낸다


def test_missing_keys_exit_2(home, small_keywords):
    from audit_monitor.config import Settings
    s = Settings(home, env={"COMPUTER_NAME": "시험PC"})
    assert pipeline.run(s, "2026-10-12 09:00", "2026-10-12 18:00", now=kst("2026-10-12 18:05"), settle=0,
                        log=lambda *a: None) == 2
    assert not s.out.exists()


def test_other_computer_running_skips_round(settings, small_keywords):
    FileStatus(settings.lock_path).write([RUNNING, "다른PC", "2026-10-12 18:00", "abcd1234"])
    code, naver = run(settings, "2026-10-12 09:00", "2026-10-12 18:00")
    assert code == 0 and naver.calls == 0 and not settings.out.exists()
    assert FileStatus(settings.lock_path).read()[1] == "다른PC"


def test_press_failure_does_not_stop_articles(settings, small_keywords):
    class Broken(FakeWebSession):
        def get(self, url, params=None, timeout=None):
            raise ConnectionError("가짜 연결 끊김")

    code, _ = run(settings, "2026-10-12 09:00", "2026-10-12 18:00", web=Broken())
    assert code == 0
    info = dict(r for r in sheet_rows(settings.out / "261012_1805" / "articles.xlsx", "수집 정보"))
    assert "⚠" in info["보도자료"] and info["기사 (중복 제거)"] == 5


def test_no_press_flag(settings, small_keywords):
    web = press_site()
    run(settings, "2026-10-12 09:00", "2026-10-12 18:00", web=web, press=False)
    assert web.calls == []
