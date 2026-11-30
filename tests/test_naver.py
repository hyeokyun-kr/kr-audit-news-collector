import pytest

from audit_monitor.naver import ENDPOINTS, Naver, NaverError, normalize

from conftest import FakeNaverSession, kst, naver_item


def client(session, api="hub"):
    return Naver("test-id", "test-secret", api=api, session=session, sleep=lambda s: None, interval=0)


def test_normalize_cleans_markup_and_prefers_original_link():
    raw = naver_item("<b>국감</b> &quot;가상마트&quot; 갑질", "https://www.example.co.kr/1", "2026-10-12 10:00",
                     "공정위 &amp; 국회", naver_url="https://n.news.naver.example/1")
    item = normalize(raw)
    assert item["title"] == '국감 "가상마트" 갑질'
    assert item["description"] == "공정위 & 국회"
    assert item["url"] == "https://www.example.co.kr/1"
    assert item["naver_url"] == "https://n.news.naver.example/1"
    assert item["published_at"] == kst("2026-10-12 10:00")
    # 원문 링크가 없으면 네이버 링크, 시각이 없으면 버림
    assert normalize({**raw, "originallink": ""})["url"] == "https://n.news.naver.example/1"
    assert normalize({**raw, "pubDate": "어제"}) is None
    assert normalize({**raw, "originallink": "", "link": ""}) is None


def test_collect_keeps_period_and_stops_at_older_item():
    items = [naver_item(f"기사 {h}", f"https://a.example/{h}", f"2026-10-12 {h:02d}:00") for h in range(6, 15)]
    session = FakeNaverSession({"국감 공정위": items})
    found, capped = client(session).collect("국감 공정위", kst("2026-10-12 09:00"), kst("2026-10-12 12:00"))
    assert [i["title"] for i in found] == ["기사 11", "기사 10", "기사 9"]
    assert capped is False
    assert len(session.calls) == 1
    assert session.calls[0]["params"] == {"query": "국감 공정위", "display": 100, "start": 1, "sort": "date"}


def test_collect_flags_1000_cap():
    items = [naver_item(f"기사 {i}", f"https://a.example/{i}", "2026-10-12 10:00") for i in range(1100)]
    session = FakeNaverSession({"국감": items})
    found, capped = client(session).collect("국감", kst("2026-10-12 09:00"), kst("2026-10-12 12:00"))
    assert capped is True
    assert len(found) == 1000
    assert [c["params"]["start"] for c in session.calls] == list(range(1, 1000, 100))


def test_retry_on_429_then_success():
    items = [naver_item("기사", "https://a.example/1", "2026-10-12 10:00")]
    session = FakeNaverSession({"국감": items}, errors={("국감", 1): [429, 503]})
    found, _ = client(session).collect("국감", kst("2026-10-12 09:00"), kst("2026-10-12 12:00"))
    assert len(found) == 1 and len(session.calls) == 3


def test_auth_error_does_not_leak_key():
    session = FakeNaverSession({}, errors={("국감", 1): [401]})
    with pytest.raises(NaverError) as e:
        client(session).page("국감", 1)
    assert "test-secret" not in str(e.value) and "test-id" not in str(e.value)


def test_gives_up_after_four_attempts():
    session = FakeNaverSession({}, errors={("국감", 1): [500, 500, 500, 500]})
    with pytest.raises(NaverError, match="HTTP 500"):
        client(session).page("국감", 1)
    assert len(session.calls) == 4


@pytest.mark.parametrize("api", ["hub", "developers"])
def test_endpoint_and_headers(api):
    session = FakeNaverSession({})
    client(session, api).page("국감", 1)
    url, id_header, secret_header = ENDPOINTS[api]
    assert session.calls[0]["url"] == url
    assert session.calls[0]["headers"] == {id_header: "test-id", secret_header: "test-secret"}


def test_unknown_api_name():
    with pytest.raises(NaverError):
        Naver("a", "b", api="google", session=FakeNaverSession({}))
