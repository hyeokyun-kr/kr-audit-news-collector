"""여러 컴퓨터가 같이 쓸 때 동시에 수집하지 않게 하는 잠금.

상태 한 줄(상태, 컴퓨터, 시각, 토큰)을 어딘가에 둔다. Google 시트를 쓰면 '실행 상태' 탭 A2:D2,
쓰지 않으면 잠금 파일(data/lock.json, 여러 컴퓨터가 같은 폴더를 쓰면 그 폴더의 파일)이다.

  1. 읽어서 '실행 중'이고 STALE_MINUTES 안이면 → 그 컴퓨터 이름을 돌려준다(이번 회차는 건너뜀)
  2. 아니면 '실행 중·내 이름·지금·새 토큰'을 쓴다
  3. SETTLE 초 기다렸다 다시 읽어 토큰이 내 것인지 본다. 거의 동시에 시작한 컴퓨터가 있으면
     마지막에 쓴 쪽만 남으므로 진 쪽은 물러난다
  4. 끝나면 토큰이 아직 내 것일 때만 '대기'로 돌린다
멈춘 컴퓨터가 남긴 '실행 중'은 STALE_MINUTES 뒤 자동으로 무시된다.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from .config import KST, TIME_FMT

STALE_MINUTES = 30
SETTLE_SECONDS = 2.0
RUNNING, IDLE = "실행 중", "대기"


def _parse(text: str) -> datetime | None:
    try:
        return datetime.strptime(text.strip(), TIME_FMT).replace(tzinfo=KST)
    except (AttributeError, ValueError):
        return None


class FileStatus:
    """잠금 상태를 JSON 파일 하나에 둔다. 바꿀 때는 임시 파일에 쓰고 이름을 바꿔 반쯤 쓴 파일이 없게 한다."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> list[str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return ["", "", "", ""]
        return [str(data.get(k, "")) for k in ("state", "computer", "time", "token")]

    def write(self, row: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(json.dumps(dict(zip(("state", "computer", "time", "token"), row)), ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    def describe(self) -> str:
        return f"잠금 파일 {self.path}"


class Lock:
    def __init__(self, status, computer: str, stale_minutes: int = STALE_MINUTES,
                 settle_seconds: float = SETTLE_SECONDS, now=None, sleep=time.sleep):
        self.status = status
        self.computer = computer
        self.stale = timedelta(minutes=stale_minutes)
        self.settle = settle_seconds
        self.now = now or (lambda: datetime.now(KST))
        self.sleep = sleep
        self.token: str | None = None

    def acquire(self) -> str | None:
        """잡으면 None, 다른 컴퓨터가 수집 중이면 그 컴퓨터 이름."""
        state, holder, started, _ = self.status.read()
        started = _parse(started)
        if state == RUNNING and started and self.now() - started < self.stale:
            return holder or "알 수 없음"
        token = uuid.uuid4().hex[:8]
        self.status.write([RUNNING, self.computer, self.now().strftime(TIME_FMT), token])
        self.sleep(self.settle)
        _, holder, _, current = self.status.read()
        if current != token:
            return holder or "알 수 없음"
        self.token = token
        return None

    def release(self) -> None:
        if not self.token:
            return
        if self.status.read()[3] == self.token:
            self.status.write([IDLE, self.computer, self.now().strftime(TIME_FMT), ""])
        self.token = None

    def text(self) -> str:
        return " · ".join(v for v in self.status.read()[:3] if v) or "기록 없음"


def force_release(status, computer: str) -> None:
    """사람이 직접 푸는 경우 (audit-monitor unlock)."""
    status.write([IDLE, computer, datetime.now(KST).strftime(TIME_FMT), ""])
