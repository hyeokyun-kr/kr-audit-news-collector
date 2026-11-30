import pytest
import yaml

from audit_monitor.config import DEFAULTS, Settings
from audit_monitor.rules import CATEGORIES, Rules, canonical_url, classify, outlet_name, report_window, title_key

from conftest import kst


def test_canonical_url_merges_variants():
    a = canonical_url("http://www.example.co.kr/news/123/?id=7#top")
    b = canonical_url("https://m.example.co.kr/news/123?id=7")
    assert a == b == "https://example.co.kr/news/123?id=7"
    assert canonical_url("https://EXAMPLE.co.kr/a") == "https://example.co.kr/a"
    # 쿼리가 다르면 다른 기사
    assert canonical_url("https://example.co.kr/view?id=1") != canonical_url("https://example.co.kr/view?id=2")


def test_outlet_name_longest_suffix_wins():
    outlets = {"chosun.com": "조선일보", "biz.chosun.com": "조선비즈"}
    assert outlet_name("https://biz.chosun.com/a", outlets) == "조선비즈"
    assert outlet_name("https://www.chosun.com/a", outlets) == "조선일보"
    assert outlet_name("https://news.chosun.com:8080/a", outlets) == "조선일보"
    assert outlet_name("https://www.unknown-news.kr/a", outlets) == "unknown-news.kr"
    assert outlet_name("https://notchosun.com/a", outlets) == "notchosun.com"


@pytest.mark.parametrize("when, key, name", [
    ("2026-10-12 08:59", "2026-10-12 1", "10/12 09시 회차 (전일 17시~09시)"),
    ("2026-10-12 09:00", "2026-10-12 2", "10/12 12시 회차 (09~12시)"),
    ("2026-10-12 11:59", "2026-10-12 2", "10/12 12시 회차 (09~12시)"),
    ("2026-10-12 12:00", "2026-10-12 3", "10/12 17시 회차 (12~17시)"),
    ("2026-10-12 17:00", "2026-10-13 1", "10/13 09시 회차 (전일 17시~09시)"),
    ("2026-10-12 23:30", "2026-10-13 1", "10/13 09시 회차 (전일 17시~09시)"),
])
def test_report_window_2026_boundaries(when, key, name):
    assert report_window(kst(when)) == (key, name)


def test_report_window_custom_hours_and_validation():
    assert report_window(kst("2026-10-12 15:00"), (8, 18))[1] == "10/12 18시 회차 (08~18시)"
    assert report_window(kst("2026-10-12 19:00"), (8, 18))[1] == "10/13 08시 회차 (전일 18시~08시)"
    with pytest.raises(ValueError):
        report_window(kst("2026-10-12 15:00"), (9, 25))


def test_title_key_ignores_brackets_and_punctuation():
    assert title_key("[단독] 가상마트, 납품업체에 '갑질'") == title_key("가상마트 납품업체에 갑질!")
    assert title_key("A사 국감") != title_key("B사 국감")


def test_classify_a_to_e():
    rules = Rules(yaml.safe_load((DEFAULTS / "keywords.yaml").read_text(encoding="utf-8")))
    assert rules.classify("국감서 공정위원장 질타")[0] == CATEGORIES["A"]
    assert rules.classify("국정감사 하도급 대금 지연 지적")[0] == CATEGORIES["B"]
    assert rules.classify("국감 증인으로 가상전자 대표이사 출석")[0] == CATEGORIES["C"]
    assert rules.classify("공정위, 가상마트에 과징금")[0] == CATEGORIES["D"]
    assert rules.classify("여야 공방 이어져")[0] == CATEGORIES["E"]
    category, terms, hearing = rules.classify("국감 공정위 담합 과징금")
    assert category == CATEGORIES["A"] and hearing is True
    assert terms[:1] == ["공정위"] and "담합" in terms and "과징금" in terms


def test_classify_function_matches_rules_wrapper():
    terms = {"strong": ["공정위"], "issue": ["담합"]}
    assert classify("국감 담합", ["국감"], terms) == ("B 국감×쟁점어", ["담합"], True)
    assert classify("담합", ["국감"], terms) == ("D 공정거래 일반", ["담합"], False)


def test_default_config_2026_values(tmp_path):
    s = Settings(tmp_path, env={})
    config = s.keywords()
    queries = [q for qs in config["groups"].values() for q in qs]
    assert len(config["groups"]) == 6
    assert len(queries) == 78 and len(set(queries)) == 78
    assert config["report_windows"] == [9, 12, 17]
    assert len(s.outlets()) == 427
    assert s.outlets()["biz.chosun.com"] == "조선비즈"


def test_home_copy_overrides_default(tmp_path):
    (tmp_path / "keywords.yaml").write_text("groups:\n  시험: [가상 검색어]\n", encoding="utf-8")
    s = Settings(tmp_path, env={})
    assert s.keywords()["groups"] == {"시험": ["가상 검색어"]}
    (tmp_path / "keywords.yaml").write_text("groups: {}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        s.keywords()
