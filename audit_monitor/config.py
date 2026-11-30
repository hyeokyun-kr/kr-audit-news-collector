"""작업 폴더와 설정 파일.

작업 폴더: 명령줄 --home → 환경변수 AUDIT_MONITOR_HOME → 지금 폴더.

<작업 폴더>/
  .env                    네이버 API 키, 컴퓨터 이름 (audit-monitor init 이 만든다)
  keywords.yaml           (있으면) 검색어·분류 규칙. 없으면 패키지 기본값(defaults/keywords.yaml)
  outlets.yaml            (있으면) 도메인 → 매체명. 없으면 패키지 기본값
  google.yaml             (있으면) Google 시트·Drive 설정. 없으면 로컬 파일만
  data/monitor.sqlite     기사·보도자료·회차 누적 (URL 기준 중복 없음)
  data/lock.json          동시 실행 잠금 (Google 시트를 쓰지 않을 때)
  data/related/           관련 기사 검색 기록
  out/<YYMMDD_HHMM>/      회차 결과: articles.xlsx, press.xlsx(새 보도자료가 있을 때), raw.json
  out/articles_all.xlsx   지금까지 모은 기사 전체 (+ articles_all.csv, press_all.csv)
"""
from __future__ import annotations

import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import __version__

KST = timezone(timedelta(hours=9))
REPO_URL = "https://github.com/hyeokyun-kr/kr-audit-news-collector"
USER_AGENT = f"kr-audit-monitor/{__version__} (+{REPO_URL})"
DEFAULTS = Path(__file__).resolve().parent / "defaults"
TIME_FMT = "%Y-%m-%d %H:%M"


def load_env(path: Path) -> dict:
    """KEY=VALUE 줄만 읽는다 (# 주석, 따옴표 허용)."""
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def parse_time(text: str) -> datetime:
    """'YYYY-MM-DD HH:MM' (KST)."""
    return datetime.strptime(text.strip(), TIME_FMT).replace(tzinfo=KST)


class Settings:
    def __init__(self, home: Path | str | None = None, env: dict | None = None):
        self.home = Path(home or os.environ.get("AUDIT_MONITOR_HOME") or ".").resolve()
        self.env = {**load_env(self.home / ".env"), **os.environ} if env is None else dict(env)
        self.data = self.home / "data"
        self.db_path = self.data / "monitor.sqlite"
        self.related_dir = self.data / "related"
        self.out = self.home / "out"
        lock = self.env.get("AUDIT_MONITOR_LOCK")
        self.lock_path = self._path(lock) if lock else self.data / "lock.json"

    def _path(self, value: str) -> Path:
        p = Path(value).expanduser()
        return p if p.is_absolute() else self.home / p

    # ── 설정 파일 ──

    def config_file(self, name: str) -> Path:
        """작업 폴더에 사본이 있으면 그것, 없으면 패키지 기본값."""
        own = self.home / name
        return own if own.exists() else DEFAULTS / name

    def keywords(self) -> dict:
        config = yaml.safe_load(self.config_file("keywords.yaml").read_text(encoding="utf-8")) or {}
        if not config.get("groups"):
            raise ValueError(f"{self.config_file('keywords.yaml')} 에 groups(검색어 묶음)가 없습니다")
        return config

    def outlets(self) -> dict:
        return (yaml.safe_load(self.config_file("outlets.yaml").read_text(encoding="utf-8")) or {}).get("outlets", {})

    def google_file(self) -> Path:
        value = self.env.get("AUDIT_MONITOR_GOOGLE")
        return self._path(value) if value else self.home / "google.yaml"

    def google(self) -> dict:
        """google.yaml 내용. 없으면 {} (로컬 파일만 쓴다). 파일 경로는 작업 폴더 기준으로 바꾼다."""
        path = self.google_file()
        if not path.exists():
            return {}
        conf = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        sheets = conf.get("sheets") or {}
        if sheets:
            sheets["credentials_file"] = self._path(sheets.get("credentials_file") or "service_account.json")
            sheets["spreadsheets"] = [s for s in sheets.get("spreadsheets") or []
                                      if s.get("id") and s["id"] != "YOUR_SPREADSHEET_ID"]
        drive = conf.get("drive") or {}
        if drive:
            drive["client_file"] = self._path(drive.get("client_file") or "oauth_client.json")
            drive["token_file"] = self._path(drive.get("token_file") or "drive_token.json")
            drive["folder"] = drive.get("folder") or "kr-audit-monitor"
        return {"sheets": sheets if sheets.get("spreadsheets") else {}, "drive": drive}

    # ── 값 ──

    @property
    def computer(self) -> str:
        return self.env.get("COMPUTER_NAME") or socket.gethostname().removesuffix(".local")

    @property
    def naver_keys(self) -> tuple[str, str]:
        return self.env.get("NAVER_CLIENT_ID", ""), self.env.get("NAVER_CLIENT_SECRET", "")

    @property
    def naver_api(self) -> str:
        return (self.env.get("NAVER_API") or "hub").strip().lower()
