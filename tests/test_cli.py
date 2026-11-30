import json

from audit_monitor import __main__ as cli
from audit_monitor import press, related
from audit_monitor.lock import IDLE, RUNNING, FileStatus
from audit_monitor.naver import Naver

from conftest import FakeNaverSession, FakeWebSession, naver_item
from test_pipeline import press_site


def args(*argv):
    return cli.parser().parse_args(list(argv))


def fake_naver(results=None):
    return Naver("id", "secret", session=FakeNaverSession(results or {}), sleep=lambda s: None, interval=0)


def test_init_creates_files_once(tmp_path, capsys):
    home = tmp_path / "work"
    assert cli.main(["--home", str(home), "init"]) == 0
    for name in (".env", "keywords.yaml", "outlets.yaml", "google.example.yaml"):
        assert (home / name).exists()
    assert "NAVER_CLIENT_ID=" in (home / ".env").read_text(encoding="utf-8")
    (home / ".env").write_text("NAVER_CLIENT_ID=mine\n", encoding="utf-8")
    cli.main(["--home", str(home), "init"])
    assert (home / ".env").read_text(encoding="utf-8") == "NAVER_CLIENT_ID=mine\n"  # 덮어쓰지 않는다
    assert "이미 있음" in capsys.readouterr().out


def test_collect_without_history_exits_2(home, small_keywords, capsys):
    assert cli.cmd_collect(args("--home", str(home), "collect", "--no-press"), settle=0) == 2
    assert "--since" in capsys.readouterr().err


def test_collect_rejects_reversed_period(home, small_keywords, capsys):
    code = cli.cmd_collect(args("--home", str(home), "collect", "--since", "2026-10-12 18:00",
                                "--until", "2026-10-12 09:00"), naver=fake_naver(), settle=0)
    assert code == 2 and "늦거나 같습니다" in capsys.readouterr().err


def test_check_offline(home, small_keywords, capsys):
    web = FakeWebSession()  # robots.txt 없음 = 허용
    code = cli.cmd_check(args("--home", str(home), "check"), naver=fake_naver({"공정위": []}),
                         fetcher=press.Fetcher(session=web, sleep=lambda s: None, interval=0))
    out = capsys.readouterr().out
    assert code == 0, out
    assert "검색어 3개" in out and "준비 완료" in out and "Google 시트 — 설정 안 함" in out


def test_press_command_stores_items(home, small_keywords, capsys):
    fetcher = press.Fetcher(session=press_site(), sleep=lambda s: None, interval=0)
    code = cli.cmd_press(args("--home", str(home), "press", "--since", "2026-10-10", "--until", "2026-10-13"),
                         fetcher=fetcher)
    assert code == 0
    assert "저장소에 2건 더함" in capsys.readouterr().out
    assert cli.cmd_export(args("--home", str(home), "export")) == 0
    assert (home / "out" / "press_all.xlsx").exists()


def test_related_search_caches_and_indexes(home, capsys):
    items = [naver_item("가상마트 판촉비 논란", "https://www.chosun.com/x1", "2026-10-11 09:00", "가상 요약 " * 30)]
    naver = fake_naver({"가상마트 판촉비": items})
    assert cli.cmd_related(args("--home", str(home), "related", "가상마트 판촉비", "--n", "5", "--sort", "date"),
                           naver=naver) == 0
    out = capsys.readouterr().out
    assert "조선일보" in out and "최신순 1건" in out
    call = naver.session.calls[0]["params"]
    assert call == {"query": "가상마트 판촉비", "display": 5, "start": 1, "sort": "date"}
    found = related.index(home / "data" / "related")
    assert found["https://www.chosun.com/x1"]["query"] == "가상마트 판촉비"
    record = json.loads(next((home / "data" / "related").glob("*.json")).read_text(encoding="utf-8"))
    assert record["total"] == 1 and record["items"][0]["outlet"] == "조선일보"


def test_unlock(home):
    status = FileStatus(home / "data" / "lock.json")
    status.write([RUNNING, "멈춘PC", "2026-10-12 09:00", "abcd1234"])
    assert cli.main(["--home", str(home), "unlock"]) == 0
    assert status.read()[0] == IDLE


def test_sheets_and_drive_commands_need_config(home, capsys):
    assert cli.main(["--home", str(home), "sheets", "sync"]) == 2
    assert cli.main(["--home", str(home), "drive", "sync"]) == 2
