"""선택 기능: 회차 폴더(out/<회차>/)를 Google Drive 「<folder>/rounds/<회차>/」에 올린다 (google.yaml 의 drive).

  audit-monitor drive login   # 처음 한 번, 그리고 로그인이 만료됐을 때 (브라우저가 열린다)
  audit-monitor drive sync    # 빠진 회차 올리기 (collect 가 끝날 때 저절로 한다)

권한은 drive.file — 이 앱이 만든 파일과 폴더만 보고 고칠 수 있다. 그래서 앱이 폴더를 직접 만들고,
그 폴더는 어디로 옮겨도 이름으로 다시 찾는다. 올린 파일이 바뀌면(md5) 그 자리에서 갱신해 링크가 유지된다.
OAuth 앱이 '테스트' 상태면 Google 이 로그인을 7일마다 만료시킨다.
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import unicodedata
from collections import defaultdict
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
API = "https://www.googleapis.com/drive/v3/files"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"
RUNS_FOLDER = "rounds"
MIME_OVERRIDES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".json": "application/json",
    ".csv": "text/csv",
}


class LoginNeeded(RuntimeError):
    """토큰이 없거나 만료됨. audit-monitor drive login 으로 해결한다."""


def enabled(conf: dict) -> bool:
    """Drive 설정과 앱 열쇠(OAuth 클라이언트 파일)가 있는가."""
    return bool(conf) and Path(conf["client_file"]).exists()


def _nfc(name: str) -> str:
    """macOS 일부 디스크는 한글 이름을 NFD 로 돌려준다. 비교·업로드 전에 NFC 로."""
    return unicodedata.normalize("NFC", name)


def _md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mime(path: Path) -> str:
    return MIME_OVERRIDES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def _q(text: str) -> str:
    return text.replace("\\", "\\\\").replace("'", "\\'")


def _save_token(path: Path, creds) -> None:
    path.write_text(creds.to_json(), encoding="utf-8")
    os.chmod(path, 0o600)


def login(conf: dict) -> None:
    from google_auth_oauthlib.flow import InstalledAppFlow  # 선택 의존성

    flow = InstalledAppFlow.from_client_secrets_file(str(conf["client_file"]), SCOPES)
    creds = flow.run_local_server(
        port=0, open_browser=True, timeout_seconds=600,
        authorization_prompt_message="브라우저에서 Google 계정을 고르고 [허용]을 누르세요.\n"
                                     "브라우저가 열리지 않으면 이 주소를 여세요:\n{url}",
        success_message="로그인됐습니다. 이 창을 닫아도 됩니다.",
    )
    _save_token(Path(conf["token_file"]), creds)


def load_credentials(conf: dict):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    token = Path(conf["token_file"])
    if not token.exists():
        raise LoginNeeded("Drive 로그인 기록이 없습니다")
    creds = Credentials.from_authorized_user_file(str(token), SCOPES)
    if creds.valid:
        return creds
    if not creds.refresh_token:
        raise LoginNeeded("Drive 로그인 정보가 불완전합니다")
    try:
        creds.refresh(Request())
    except RefreshError:
        raise LoginNeeded("Drive 로그인이 만료됐습니다 (테스트 상태 앱은 7일마다 만료)") from None
    _save_token(token, creds)
    return creds


class Drive:
    """Drive REST API 를 직접 부른다. session 은 google.auth AuthorizedSession (시험에서는 가짜)."""

    def __init__(self, session):
        self.session = session

    @classmethod
    def login_session(cls, conf: dict) -> "Drive":
        from google.auth.transport.requests import AuthorizedSession
        return cls(AuthorizedSession(load_credentials(conf)))

    def _check(self, response, what: str):
        if response.status_code >= 400:
            try:
                message = response.json().get("error", {}).get("message", "")
            except ValueError:
                message = response.text[:200]
            raise RuntimeError(f"Drive {what} 실패 HTTP {response.status_code}: {message}")
        return response

    def list(self, query: str) -> list[dict]:
        files, token = [], None
        while True:
            params = {"q": query, "pageSize": 1000, "spaces": "drive",
                      "fields": "nextPageToken,files(id,name,mimeType,parents,createdTime,webViewLink,md5Checksum)"}
            if token:
                params["pageToken"] = token
            data = self._check(self.session.get(API, params=params), "목록 조회").json()
            files += data.get("files", [])
            token = data.get("nextPageToken")
            if not token:
                return files

    def find_folder(self, name: str, parent_id: str | None = None) -> dict | None:
        query = f"name = '{_q(name)}' and mimeType = '{FOLDER_MIME}' and trashed = false"
        if parent_id:
            query += f" and '{parent_id}' in parents"
        found = sorted(self.list(query), key=lambda f: f.get("createdTime", ""))
        return found[0] if found else None

    def create_folder(self, name: str, parent_id: str | None = None) -> dict:
        body = {"name": name, "mimeType": FOLDER_MIME}
        if parent_id:
            body["parents"] = [parent_id]
        response = self.session.post(API, params={"fields": "id,name,webViewLink"}, json=body)
        return self._check(response, f"폴더 만들기({name})").json()

    def folder(self, name: str, parent_id: str | None = None) -> dict:
        return self.find_folder(name, parent_id) or self.create_folder(name, parent_id)

    def update(self, file_id: str, path: Path) -> None:
        """이 앱이 만든 파일의 내용을 바꾼다 (링크 유지)."""
        mime, data = _mime(path), path.read_bytes()
        start = self.session.patch(
            f"{UPLOAD_API}/{file_id}", params={"uploadType": "resumable", "fields": "id"},
            headers={"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(len(data))}, json={},
        )
        location = self._check(start, f"갱신 시작({path.name})").headers["Location"]
        self._check(self.session.put(location, data=data, headers={"Content-Type": mime}), f"갱신({path.name})")

    def upload(self, path: Path, parent_id: str | None, name: str | None = None) -> str:
        """파일 하나를 올린다(Google 형식으로 바꾸지 않음). resumable 업로드."""
        mime, data = _mime(path), path.read_bytes()
        start = self.session.post(
            UPLOAD_API, params={"uploadType": "resumable", "fields": "id"},
            headers={"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(len(data))},
            json={"name": name or _nfc(path.name), **({"parents": [parent_id]} if parent_id else {})},
        )
        location = self._check(start, f"업로드 시작({path.name})").headers["Location"]
        response = self.session.put(location, data=data, headers={"Content-Type": mime})
        return self._check(response, f"업로드({path.name})").json()["id"]


def round_files(run_dir: Path) -> list[Path]:
    """회차 폴더에서 올릴 파일: 엑셀과 raw.json."""
    return sorted(p for p in run_dir.iterdir() if p.suffix == ".xlsx" or p.name == "raw.json")


def sync(conf: dict, out_dir: Path, drive: Drive | None = None) -> tuple[int, int, str]:
    """빠진 회차를 올린다. (새로 만든 회차 폴더 수, 올리거나 갱신한 파일 수, 맨 위 폴더 링크)"""
    drive = drive or Drive.login_session(conf)
    top = drive.folder(conf["folder"])
    runs = drive.folder(RUNS_FOLDER, top["id"])
    run_folders = {f["name"]: f["id"] for f in
                   drive.list(f"'{runs['id']}' in parents and mimeType = '{FOLDER_MIME}' and trashed = false")}
    # drive.file 권한이라 이 앱이 올린 파일만 보인다
    files_by_parent: dict[str, dict[str, dict]] = defaultdict(dict)
    for f in drive.list(f"mimeType != '{FOLDER_MIME}' and trashed = false"):
        for parent in f.get("parents", []):
            files_by_parent[parent][_nfc(f["name"])] = f

    new_folders = uploaded = 0
    for run_dir in sorted(out_dir.iterdir()) if out_dir.exists() else []:
        if not (run_dir / "raw.json").exists():
            continue
        folder_id = run_folders.get(run_dir.name)
        if folder_id is None:
            folder_id = drive.create_folder(run_dir.name, runs["id"])["id"]
            new_folders += 1
        for path in round_files(run_dir):
            existing = files_by_parent[folder_id].get(_nfc(path.name))
            if existing is None:
                drive.upload(path, folder_id, _nfc(path.name))
                uploaded += 1
            elif existing.get("md5Checksum") != _md5(path):
                drive.update(existing["id"], path)
                uploaded += 1
    return new_folders, uploaded, top.get("webViewLink") or f"https://drive.google.com/drive/folders/{top['id']}"


def status(conf: dict, drive: Drive | None = None) -> str:
    """점검용 한 줄. 폴더를 만들지 않는다."""
    drive = drive or Drive.login_session(conf)
    top = drive.find_folder(conf["folder"])
    if not top:
        return f"로그인 OK · 「{conf['folder']}」 폴더는 첫 업로드 때 만든다"
    return f"로그인 OK · 「{conf['folder']}」 {top.get('webViewLink', '')}"
