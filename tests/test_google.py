"""Google 시트·Drive (가짜 gspread·가짜 Drive 로만. Google 에 접속하지 않는다)."""
from pathlib import Path

import pytest

from audit_monitor import drive as drive_mod
from audit_monitor.config import Settings
from audit_monitor.lock import IDLE, RUNNING
from audit_monitor.sheets import ARTICLE_TAB, PRESS_TAB, RUN_TAB, STATUS_TAB, SheetDB

from conftest import FakeResponse, FakeSheetClient, FakeSpreadsheet, naver_item
from test_pipeline import naver_results, run

GOOGLE_YAML = """sheets:
  credentials_file: service_account.json
  spreadsheets:
    - id: sheet-one
    - id: sheet-two
      since: "2026-10-12 12:00"
drive:
  client_file: oauth_client.json
  token_file: drive_token.json
  folder: 시험-폴더
"""


@pytest.fixture
def google_home(home, small_keywords):
    (home / "google.yaml").write_text(GOOGLE_YAML, encoding="utf-8")
    return home


def make_settings(home):
    return Settings(home, env={"NAVER_CLIENT_ID": "id", "NAVER_CLIENT_SECRET": "secret", "COMPUTER_NAME": "시험PC"})


def tab(book, title):
    return book.worksheet(title)


def records(ws):
    header, *rows = ws.get_all_values()
    return [dict(zip(header, r)) for r in rows]


def test_google_config_paths_and_placeholder(home):
    (home / "google.yaml").write_text("sheets:\n  spreadsheets:\n    - id: YOUR_SPREADSHEET_ID\n", encoding="utf-8")
    s = make_settings(home)
    assert s.google()["sheets"] == {}  # 예시 값 그대로면 쓰지 않는다
    (home / "google.yaml").write_text(GOOGLE_YAML, encoding="utf-8")
    g = s.google()
    assert g["sheets"]["credentials_file"] == home / "service_account.json"
    assert g["drive"]["token_file"] == home / "drive_token.json"
    assert Settings(home / "없는 폴더", env={}).google() == {}  # google.yaml 이 없으면 로컬만


def test_new_spreadsheet_gets_tabs_and_reuses_blank_sheet1():
    book = FakeSpreadsheet("s")
    db = SheetDB(book)
    titles = [w.title for w in book.worksheets()]
    assert titles == [ARTICLE_TAB, PRESS_TAB, RUN_TAB, STATUS_TAB]  # 빈 Sheet1 이 '기사'가 됐다
    assert db.article_header[-2:] == ["관련 쟁점 연번", "검토 메모"]
    assert book.batches == 4


def test_collect_writes_both_sheets_and_releases_sheet_lock(google_home):
    one, two = FakeSpreadsheet("sheet-one"), FakeSpreadsheet("sheet-two")
    client = FakeSheetClient(one, two)
    code, _ = run(make_settings(google_home), "2026-10-12 09:00", "2026-10-12 18:00", sheet_client=client, drive=False)
    assert code == 0
    first = records(tab(one, ARTICLE_TAB))
    assert len(first) == 5
    assert [r["게시일시"] for r in first] == sorted(r["게시일시"] for r in first)  # 시트에는 게시 순서로
    assert {r["관련 쟁점 연번"] for r in first} == {""}
    second = records(tab(two, ARTICLE_TAB))
    assert [r["제목"] for r in second] == ["공정위, 가상마트에 과징금", "[속보] 공정위, 가상마트에 과징금"]  # 12:00 뒤만
    assert len(records(tab(one, PRESS_TAB))) == 2
    runs = records(tab(one, RUN_TAB))
    assert runs[0]["수집 회차"] == "261012_1805" and runs[0]["기간 끝"] == "2026-10-12 18:00"
    assert runs[0]["A 국감×공정위"] == "2" and runs[0]["실행 컴퓨터"] == "시험PC"
    assert tab(one, STATUS_TAB).row_values(2)[0] == IDLE
    assert not (google_home / "data" / "lock.json").exists()  # 시트가 있으면 시트로 잠근다


def test_sheet_dedup_and_columns_moved_by_people(google_home):
    one, two = FakeSpreadsheet("sheet-one"), FakeSpreadsheet("sheet-two")
    client = FakeSheetClient(one, two)
    s = make_settings(google_home)
    run(s, "2026-10-12 09:00", "2026-10-12 18:00", sheet_client=client, drive=False)
    # 사람이 맨 앞에 칸을 끼워 넣고 순서를 바꿨다
    ws = tab(one, ARTICLE_TAB)
    ws.cells = [["사람 칸"] + row for row in ws.cells]
    late = naver_item("국감 가상플랫폼 수수료 공방", "https://f.example/n1", "2026-10-12 19:00")
    run(s, now="2026-10-12 20:00", results=naver_results({"국감 공정위": [late]}), sheet_client=client, drive=False)
    rows = records(ws)
    assert len(rows) == 6                                  # 새 기사 1건만 덧붙었다
    assert rows[-1]["원문 URL"] == "https://f.example/n1" and rows[-1]["사람 칸"] == ""
    assert len(records(tab(one, RUN_TAB))) == 2


def test_other_computer_resumes_from_sheet(google_home, tmp_path):
    one, two = FakeSpreadsheet("sheet-one"), FakeSpreadsheet("sheet-two")
    client = FakeSheetClient(one, two)
    run(make_settings(google_home), "2026-10-12 09:00", "2026-10-12 18:00", sheet_client=client, drive=False)
    # 로컬 기록이 없는 다른 컴퓨터: 시트 '회차'의 마지막 기간 끝부터
    other = tmp_path / "other"
    other.mkdir()
    (other / "google.yaml").write_text(GOOGLE_YAML, encoding="utf-8")
    (other / "keywords.yaml").write_text((google_home / "keywords.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    s2 = Settings(other, env={"NAVER_CLIENT_ID": "id", "NAVER_CLIENT_SECRET": "secret", "COMPUTER_NAME": "다른PC"})
    late = naver_item("국감 가상플랫폼 수수료 공방", "https://f.example/n1", "2026-10-12 19:00")
    code, _ = run(s2, now="2026-10-12 20:00", results=naver_results({"국감 공정위": [late]}), sheet_client=client,
                  drive=False)
    assert code == 0
    rows = records(tab(one, ARTICLE_TAB))
    assert len(rows) == 6 and rows[-1]["원문 URL"] == "https://f.example/n1"
    assert records(tab(one, RUN_TAB))[-1]["기간 시작"] == "2026-10-12 18:00"
    assert records(tab(one, RUN_TAB))[-1]["실행 컴퓨터"] == "다른PC"


def test_sheet_lock_blocks_second_computer(google_home):
    one, two = FakeSpreadsheet("sheet-one"), FakeSpreadsheet("sheet-two")
    client = FakeSheetClient(one, two)
    SheetDB(one).status().write([RUNNING, "다른PC", "2026-10-12 18:00", "abcd1234"])
    code, naver = run(make_settings(google_home), "2026-10-12 09:00", "2026-10-12 18:00", sheet_client=client,
                      drive=False)
    assert code == 0 and naver.calls == 0
    assert len(records(tab(one, ARTICLE_TAB))) == 0


def test_sheet_failure_keeps_local_outputs(google_home):
    class Broken:
        def open_by_key(self, key):
            raise ConnectionError("가짜 시트 오류")

    s = make_settings(google_home)
    code, _ = run(s, "2026-10-12 09:00", "2026-10-12 18:00", sheet_client=Broken(), drive=False)
    assert code == 3  # 시트 기록 실패
    assert (s.out / "261012_1805" / "articles.xlsx").exists()
    assert (google_home / "data" / "lock.json").exists()  # 시트를 못 쓰면 잠금 파일로


# ── Drive ──

class FakeDrive:
    FOLDER = drive_mod.FOLDER_MIME

    def __init__(self):
        self.items = {}  # id → {id, name, mimeType, parents, md5Checksum}
        self.uploads, self.updates = [], []

    def _new(self, name, mime, parent, md5=None):
        i = f"id{len(self.items) + 1}"
        self.items[i] = {"id": i, "name": name, "mimeType": mime, "parents": [parent] if parent else [],
                         "md5Checksum": md5, "createdTime": i}
        return self.items[i]

    def folder(self, name, parent_id=None):
        found = [f for f in self.items.values() if f["name"] == name and f["mimeType"] == self.FOLDER
                 and (not parent_id or parent_id in f["parents"])]
        return found[0] if found else self._new(name, self.FOLDER, parent_id)

    def find_folder(self, name, parent_id=None):
        return next((f for f in self.items.values() if f["name"] == name and f["mimeType"] == self.FOLDER), None)

    def create_folder(self, name, parent_id=None):
        return self._new(name, self.FOLDER, parent_id)

    def list(self, query):
        if "in parents" in query:
            parent = query.split("'")[1]
            return [f for f in self.items.values() if parent in f["parents"] and f["mimeType"] == self.FOLDER]
        return [f for f in self.items.values() if f["mimeType"] != self.FOLDER]

    def upload(self, path, parent_id, name=None):
        self.uploads.append(name)
        return self._new(name, "file", parent_id, drive_mod._md5(Path(path)))["id"]

    def update(self, file_id, path):
        self.updates.append(self.items[file_id]["name"])
        self.items[file_id]["md5Checksum"] = drive_mod._md5(Path(path))


def test_drive_sync_uploads_new_and_changed_only(google_home):
    s = make_settings(google_home)
    (google_home / "oauth_client.json").write_text("{}", encoding="utf-8")
    conf = s.google()["drive"]
    assert drive_mod.enabled(conf)
    fake = FakeDrive()
    code, _ = run(s, "2026-10-12 09:00", "2026-10-12 18:00", sheets=False, drive_client=fake)
    assert code == 0
    assert sorted(fake.uploads) == ["articles.xlsx", "press.xlsx", "raw.json"]
    names = {f["name"] for f in fake.items.values() if f["mimeType"] == fake.FOLDER}
    assert names == {"시험-폴더", "rounds", "261012_1805"}
    # 다시: 바뀐 것 없음
    assert drive_mod.sync(conf, s.out, fake)[:2] == (0, 0)
    # raw.json 이 바뀌면 그 자리에서 갱신
    raw = s.out / "261012_1805" / "raw.json"
    raw.write_text(raw.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert drive_mod.sync(conf, s.out, fake)[:2] == (0, 1) and fake.updates == ["raw.json"]


def test_drive_disabled_without_client_file(google_home):
    s = make_settings(google_home)
    assert not drive_mod.enabled(s.google()["drive"])
    code, _ = run(s, "2026-10-12 09:00", "2026-10-12 18:00", sheets=False)  # Drive 를 부르지 않는다
    assert code == 0


def test_drive_rest_upload_is_resumable(tmp_path):
    path = tmp_path / "raw.json"
    path.write_text("{}", encoding="utf-8")

    class Session:
        def __init__(self):
            self.calls = []

        def post(self, url, params=None, headers=None, json=None):
            self.calls.append(("POST", url, params, json))
            return FakeResponse(200, {}, headers={"Location": "https://upload.example/session1"})

        def put(self, url, data=None, headers=None):
            self.calls.append(("PUT", url, headers, data))
            return FakeResponse(200, {"id": "file1"})

    session = Session()
    assert drive_mod.Drive(session).upload(path, "parent1", "raw.json") == "file1"
    post, put = session.calls
    assert post[2]["uploadType"] == "resumable" and post[3] == {"name": "raw.json", "parents": ["parent1"]}
    assert put[1] == "https://upload.example/session1" and put[2]["Content-Type"] == "application/json"


def test_drive_error_message():
    class Session:
        def get(self, url, params=None):
            return FakeResponse(403, {"error": {"message": "가짜 권한 없음"}})

    with pytest.raises(RuntimeError, match="HTTP 403: 가짜 권한 없음"):
        drive_mod.Drive(Session()).list("trashed = false")


def test_broken_google_yaml_falls_back_to_local(home, small_keywords, capsys):
    (home / "google.yaml").write_text("sheets: [깨진\n", encoding="utf-8")
    s = make_settings(home)
    code, _ = run(s, "2026-10-12 09:00", "2026-10-12 18:00")
    assert code == 0 and (s.out / "261012_1805" / "articles.xlsx").exists()
    assert "google.yaml" in capsys.readouterr().err


class SecondSheetBroken(FakeSheetClient):
    def open_by_key(self, key):
        if key == "sheet-two":
            raise PermissionError("가짜 권한 오류")
        return super().open_by_key(key)


def test_broken_second_sheet_does_not_bypass_first_sheet_lock(google_home):
    one = FakeSpreadsheet("sheet-one")
    SheetDB(one).status().write([RUNNING, "다른PC", "2026-10-12 18:00", "abcd1234"])
    code, naver = run(make_settings(google_home), "2026-10-12 09:00", "2026-10-12 18:00",
                      sheet_client=SecondSheetBroken(one), drive=False)
    assert code == 0 and naver.calls == 0  # 잠금은 첫 시트로만 본다


def test_broken_second_sheet_still_fills_first(google_home, capsys):
    one = FakeSpreadsheet("sheet-one")
    s = make_settings(google_home)
    code, _ = run(s, "2026-10-12 09:00", "2026-10-12 18:00", sheet_client=SecondSheetBroken(one), drive=False)
    assert code == 3
    assert len(records(tab(one, ARTICLE_TAB))) == 5 and tab(one, STATUS_TAB).row_values(2)[0] == IDLE
    assert "시트 2 기록 실패" in capsys.readouterr().err
    assert not (google_home / "data" / "lock.json").exists()
