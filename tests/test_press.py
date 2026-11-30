from datetime import date

import yaml

from audit_monitor import press
from audit_monitor.config import DEFAULTS
from audit_monitor.rules import CATEGORIES, Rules

from conftest import FakeWebSession, ftc_detail_html, ftc_list_html, kst, nanet_detail_html, nanet_list_html

RULES = Rules(yaml.safe_load((DEFAULTS / "keywords.yaml").read_text(encoding="utf-8")))
FTC_HOST, NANET_HOST = "www.ftc.go.kr", "lnp.nanet.go.kr"
MEMBER_BODY = ("국회 정무위원회 홍길동 의원(더불어민주당, 가상시 갑)은 공정거래위원회로부터 제출받은 자료를 분석한 결과, "
               "가상마트가 납품업체에 판촉비를 떠넘긴 사례가 있다고 밝혔다.<br>홍길동 의원은 국정감사에서 따져 묻겠다고 했다.")


def fetcher(session):
    return press.Fetcher(session=session, sleep=lambda s: None, interval=0)


def site(robots=None, ftc_rows=None, nanet_rows=None, details=None):
    """가짜 두 사이트. ftc_rows 는 보도·참고자료 게시판(key=12)에만 둔다."""
    ftc_rows = ftc_rows or []
    nanet_rows = nanet_rows or []

    def ftc_list(params):
        return ftc_list_html(ftc_rows) if params.get("key") == "12" and params.get("pageIndex") == "1" else ftc_list_html([])

    def nanet_list(params):
        return nanet_list_html(nanet_rows) if params.get("pageNum") == "1" else nanet_list_html([])

    pages = {press.FTC_LIST: ftc_list, press.NANET_LIST: nanet_list, **(details or {})}
    return FakeWebSession(pages=pages, robots=robots or {})


def test_ftc_list_filters_dates_and_builds_view_url():
    session = site(ftc_rows=[("보도자료", "50002", "가상마트 <b>과징금</b> 부과", "유통거래과", "2026-10-13"),
                             ("참고자료", "50001", "하도급 실태 조사", "기업거래정책과", "2026-10-09")])
    items = press.ftc_list(fetcher(session), date(2026, 10, 10), date(2026, 10, 14))
    assert items == [{"source": "공정위", "kind": "보도자료", "org": "유통거래과", "date": "2026-10-13",
                      "title": "가상마트 과징금 부과",
                      "url": "https://www.ftc.go.kr/www/selectBbsNttView.do?key=12&bordCd=3&nttSn=50002"}]
    # 마지막 행이 기간 앞이라 다음 쪽은 묻지 않는다 (게시판 2개 × 1쪽)
    lists = [p for u, p in session.calls if u == press.FTC_LIST]
    assert [(p["key"], p["pageIndex"]) for p in lists] == [("12", "1"), ("13", "1")]


def test_nanet_list_unescapes_twice_and_stops_short_page():
    session = site(nanet_rows=[{"controlNo": "900001", "pubDate": "20261012", "dpSereNm": "국회의원",
                                "dpPub": "홍길동 의원", "title": "가상마트 '판촉비' 전가 & 대책"},
                               {"controlNo": "x", "pubDate": "20261012", "dpSereNm": "", "dpPub": "", "title": "깨진 줄"}])
    items = press.nanet_list(fetcher(session), date(2026, 10, 10), date(2026, 10, 14))
    assert len(items) == 1
    assert items[0]["title"] == "가상마트 '판촉비' 전가 & 대책"
    assert items[0]["date"] == "2026-10-12"
    assert items[0]["url"] == "https://lnp.nanet.go.kr/policy/assemblyBodo/detail.do?controlNo=900001"


def test_bodies():
    assert press.ftc_body(ftc_detail_html("첫 줄<br>둘째&nbsp;줄</p>셋째")) == "첫 줄\n둘째 줄\n셋째"
    assert press.nanet_body(nanet_detail_html("본문 <b>강조</b>")) == "본문 강조"
    assert press.ftc_body("<html>모양이 바뀜</html>") == ""


def test_details_member_party_committee_submitters():
    item = {"kind": "국회의원", "org": "홍길동 의원", "title": "가상마트 판촉비 전가", "body": press.html_text(MEMBER_BODY)}
    assert press.details(item) == {"member": "홍길동", "party": "더불어민주당", "committee": "정무위원회",
                                   "submitters": ["공정거래위원회"]}
    # 정당이 이름 앞에 오는 꼴, 약칭 상임위
    item2 = {"kind": "국회의원", "org": "김가상 국회의원", "title": "산자위 국민의힘 김가상 의원, 납품단가 연동제 점검",
             "body": "한국가상공사로부터 받은 자료에 따르면"}
    d = press.details(item2)
    assert (d["member"], d["party"], d["committee"]) == ("김가상", "국민의힘", "산업통상자원중소벤처기업위원회")
    assert d["submitters"] == ["한국가상공사"]
    # 정당·기관 보도자료는 의원 칸을 비운다
    assert press.details({"kind": "정당", "org": "가상당", "title": "논평", "body": ""})["member"] == ""


def test_find_committee_aliases():
    assert press.find_committee("환노위 소속") == "기후에너지환경노동위원회"
    assert press.find_committee("기획재정위원회 회의") == "재정경제기획위원회"
    assert press.find_committee("정무위원 일동") == ""          # '정무위원'(사람)은 상임위가 아니다
    assert press.find_committee("국토위와 정무위원회") == "국토교통위원회"  # 먼저 나온 것


def test_collect_end_to_end_skips_known_and_classifies():
    detail_ftc = "https://www.ftc.go.kr/www/selectBbsNttView.do?key=12&bordCd=3&nttSn=50002"
    detail_old = "https://www.ftc.go.kr/www/selectBbsNttView.do?key=12&bordCd=3&nttSn=50003"
    detail_nanet = "https://lnp.nanet.go.kr/policy/assemblyBodo/detail.do?controlNo=900001"
    session = site(
        ftc_rows=[("보도자료", "50003", "이미 받은 자료", "총괄과", "2026-10-13"),
                  ("보도자료", "50002", "가상마트 과징금 부과", "유통거래과", "2026-10-13")],
        nanet_rows=[{"controlNo": "900001", "pubDate": "20261012", "dpSereNm": "국회의원", "dpPub": "홍길동 의원",
                     "title": "가상마트 판촉비 전가"}],
        details={detail_ftc: ftc_detail_html("공정거래위원회는 가상마트에 과징금을 부과했다."),
                 detail_nanet: nanet_detail_html(MEMBER_BODY)})
    known = {detail_old}
    items, stats = press.collect(date(2026, 10, 10), date(2026, 10, 14), known, RULES, fetcher(session),
                                 now=kst("2026-10-13 18:00"))
    assert [i["url"] for i in items] == [detail_nanet, detail_ftc]  # A(국감×공정위) 먼저
    assert items[0]["category"] == CATEGORIES["A"] and items[0]["member"] == "홍길동"
    assert items[1]["category"] == CATEGORIES["D"]
    assert all(i["first_seen"] == "2026-10-13 18:00" for i in items)
    assert detail_old not in [u for u, _ in session.calls]  # 이미 받은 것은 상세를 다시 받지 않는다
    assert stats["공정위"] == {"listed": 2, "new": 1, "error": ""}
    assert stats["국회도서관"] == {"listed": 1, "new": 1, "error": ""}
    assert "공정위 목록 2건 중 신규 1건" in press.stats_text(stats)


def test_robots_block_skips_only_that_source():
    session = site(robots={NANET_HOST: "User-agent: *\nDisallow: /policy/\n"},
                   ftc_rows=[("보도자료", "50002", "가상 자료", "총괄과", "2026-10-13")],
                   details={"https://www.ftc.go.kr/www/selectBbsNttView.do?key=12&bordCd=3&nttSn=50002":
                            ftc_detail_html("본문")})
    items, stats = press.collect(date(2026, 10, 10), date(2026, 10, 14), set(), RULES, fetcher(session))
    assert len(items) == 1 and items[0]["source"] == "공정위"
    assert "robots.txt" in stats["국회도서관"]["error"]
    assert not any(u == press.NANET_LIST for u, _ in session.calls)


def test_summary_and_org_label():
    item = {"body": "가" * 600, "member": "", "org": "공정위 총괄과"}
    assert press.summary(item) == "가" * 500 + "…"
    assert press.org_label(item) == "공정위 총괄과"
    assert press.org_label({**item, "member": "홍길동"}) == "홍길동"
