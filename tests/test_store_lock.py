from datetime import timedelta

from audit_monitor.lock import IDLE, RUNNING, FileStatus, Lock, force_release
from audit_monitor.sheets import SheetStatus
from audit_monitor.store import Store

from conftest import FakeSpreadsheet, kst


def article(title, url, first_seen="2026-10-12 09:00", **extra):
    return {"url": url, "naver_url": "", "title": title, "description": "", "outlet": "가상일보",
            "published_at": "2026-10-12T08:00:00+09:00", "window": "10/12 09시 회차 (전일 17시~09시)",
            "category": "E 기타", "ftc_terms": [], "hearing": False, "groups": ["g"], "queries": ["q"],
            "first_seen": first_seen, **extra}


def test_store_upsert_keeps_first_seen_and_order(tmp_path):
    store = Store(tmp_path / "m.sqlite")
    store.upsert_articles([("k1", article("하나", "https://a/1")), ("k2", article("둘", "https://a/2"))])
    store.upsert_articles([("k1", article("하나(고침)", "https://a/1", first_seen="2026-10-13 09:00",
                                          groups=["g", "h"], queries=["q", "r"], hearing=True))])
    rows = store.articles()
    assert [k for k, _ in rows] == ["k1", "k2"]
    first = rows[0][1]
    assert first["title"] == "하나(고침)" and first["first_seen"] == "2026-10-12 09:00"
    assert first["groups"] == ["g", "h"] and first["hearing"] is True
    assert store.first_seen("k2") == "2026-10-12 09:00" and store.first_seen("없음") is None
    store.close()
    # 다시 열어도 그대로
    assert Store(tmp_path / "m.sqlite").articles()[0][1]["queries"] == ["q", "r"]


def test_store_last_until_only_moves_forward(tmp_path):
    store = Store(tmp_path / "m.sqlite")
    assert store.last_until() is None
    store.set_last_until("2026-10-12T12:00:00+09:00")
    store.set_last_until("2026-10-10T00:00:00+09:00")  # 과거 기간 다시 받기
    assert store.last_until() == "2026-10-12T12:00:00+09:00"
    store.set_last_until("2026-10-12T17:00:00+09:00")
    assert store.last_until() == "2026-10-12T17:00:00+09:00"


def test_store_press_and_runs(tmp_path):
    store = Store(tmp_path / "m.sqlite")
    item = {"url": "https://p/1", "source": "공정위", "kind": "보도자료", "org": "총괄과", "date": "2026-10-12",
            "title": "가상", "body": "본문", "member": "", "party": "", "committee": "", "submitters": ["가상공사"],
            "category": "D 공정거래 일반", "ftc_terms": ["공정위"], "hearing": False, "first_seen": "2026-10-12 18:00"}
    store.add_press([item])
    store.add_press([{**item, "title": "두 번째는 무시"}])
    assert store.press_urls() == {"https://p/1"}
    assert store.press()[0]["title"] == "가상" and store.press()[0]["submitters"] == ["가상공사"]
    raw = {"collected_at": "2026-10-12T18:00:00+09:00", "since": "2026-10-12T12:00:00+09:00",
           "until": "2026-10-12T18:00:00+09:00", "computer": "시험PC"}
    store.add_run("261012_1800", raw, {"수집 회차": "261012_1800"})
    assert store.runs()[0]["summary"] == {"수집 회차": "261012_1800"}


class Clock:
    def __init__(self, start):
        self.t = start

    def __call__(self):
        return self.t


def test_file_lock_second_computer_is_refused(tmp_path):
    status = FileStatus(tmp_path / "lock.json")
    clock = Clock(kst("2026-10-12 09:00"))
    a = Lock(status, "PC-A", settle_seconds=0, now=clock, sleep=lambda s: None)
    b = Lock(status, "PC-B", settle_seconds=0, now=clock, sleep=lambda s: None)
    assert a.acquire() is None
    assert status.read()[:2] == [RUNNING, "PC-A"]
    assert b.acquire() == "PC-A"
    a.release()
    assert status.read()[0] == IDLE
    assert b.acquire() is None


def test_stale_lock_is_taken_over(tmp_path):
    status = FileStatus(tmp_path / "lock.json")
    clock = Clock(kst("2026-10-12 09:00"))
    crashed = Lock(status, "PC-A", settle_seconds=0, now=clock, sleep=lambda s: None)
    assert crashed.acquire() is None  # 그대로 멈췄다고 친다
    late = Lock(status, "PC-B", settle_seconds=0, now=clock, sleep=lambda s: None)
    clock.t += timedelta(minutes=29)
    assert late.acquire() == "PC-A"
    clock.t += timedelta(minutes=2)
    assert late.acquire() is None
    crashed.release()  # 늦게 깨어난 쪽은 남의 잠금을 풀지 않는다
    assert status.read()[:2] == [RUNNING, "PC-B"]


def test_near_simultaneous_start_last_writer_wins(tmp_path):
    status = FileStatus(tmp_path / "lock.json")
    clock = Clock(kst("2026-10-12 09:00"))

    def other_computer_writes_meanwhile(_):
        status.write([RUNNING, "PC-B", "2026-10-12 09:00", "bbbbbbbb"])

    a = Lock(status, "PC-A", settle_seconds=2, now=clock, sleep=other_computer_writes_meanwhile)
    assert a.acquire() == "PC-B"
    assert a.token is None
    a.release()
    assert status.read()[3] == "bbbbbbbb"  # 진 쪽은 이긴 쪽의 잠금을 풀지 않는다


def test_force_release_and_broken_file(tmp_path):
    path = tmp_path / "lock.json"
    path.write_text("{깨진", encoding="utf-8")
    status = FileStatus(path)
    assert status.read() == ["", "", "", ""]
    force_release(status, "PC-A")
    assert status.read()[0] == IDLE


def test_sheet_status_uses_a2_d2():
    book = FakeSpreadsheet("s1")
    ws = book.add_worksheet("실행 상태", 10, 4)
    status = SheetStatus(ws)
    clock = Clock(kst("2026-10-12 09:00"))
    lock = Lock(status, "PC-A", settle_seconds=0, now=clock, sleep=lambda s: None)
    assert lock.acquire() is None
    assert ws.row_values(2)[:3] == [RUNNING, "PC-A", "2026-10-12 09:00"]
    assert Lock(status, "PC-B", settle_seconds=0, now=clock, sleep=lambda s: None).acquire() == "PC-A"
    lock.release()
    assert ws.row_values(2)[0] == IDLE
