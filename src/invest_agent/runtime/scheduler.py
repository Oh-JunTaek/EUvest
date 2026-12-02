"""Windows 스케줄러 - 정기 실행 및 중복 실행 방지.

Windows 작업 스케줄러 연동 및 단일 프로세스 스케줄러 구현.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from invest_agent.runtime.locking import ExecutionLock
from invest_agent.storage.schema import ensure_db


@dataclass(frozen=True)
class SchedulerConfig:
    """스케줄러 설정."""
    enabled: bool = False
    interval_minutes: int = 60
    overlap_policy: str = "SKIP"  # SKIP only (per policy)
    catch_up_missed_runs: bool = False


class Scheduler:
    """단일 프로세스 스케줄러.

    지정된 간격으로 비동기 작업을 실행하며, 중복 실행을 방지한다.
    Windows 작업 스케줄러용 진입점도 제공한다.
    """

    def __init__(
        self,
        db_path: str,
        interval_minutes: int,
        task_func: Callable[[ExecutionLock], asyncio.coroutines.coroutine],
        lock: ExecutionLock | None = None,
    ):
        self.db_path = db_path
        self.interval_minutes = interval_minutes
        self.task_func = task_func
        self.lock = lock or ExecutionLock(db_path)
        self._running = False
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        """스케줄러 시작."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        """스케줄러 정지."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run_loop(self) -> None:
        """메인 실행 루프 - 동기 락과 비동기 호환."""
        while self._running:
            try:
                # 동기 락을 비동기 방식으로 사용
                acquired = await self._acquire_lock_async()
                if acquired:
                    try:
                        await self.task_func(self.lock)
                    finally:
                        await self._release_lock_async()
                else:
                    # 이미 다른 실행 중 - SKIP 정책에 따라 건너뜀
                    pass
            except Exception as e:
                # 작업 실패 로깅 (실제로는 logging 모듈 사용 권장)
                print(f"[Scheduler] Task failed: {e}", file=sys.stderr)

            # 다음 실행까지 대기
            await asyncio.sleep(self.interval_minutes * 60)

    async def _acquire_lock_async(self) -> bool:
        """비동기 환경에서 동기 락 획득."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self.lock.acquire, f"scheduler-{datetime.now(UTC).timestamp()}", 0)

    async def _release_lock_async(self) -> None:
        """비동기 환경에서 동기 락 해제."""
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self.lock.release)


async def run_scheduled_task(
    db_path: str,
    settings_path: str | None = None,
    asset_filter: list[str] | None = None,
    lock: ExecutionLock | None = None,
) -> None:
    """스케줄러용 단일 실행 진입점.

    Windows 작업 스케줄러에서 호출할 수 있는 비동기 함수.
    force=False로 실행하며, 스케줄러 레벨에서 중복 방지를 처리.
    """
    from invest_agent.runtime.orchestrator import create_orchestrator
    from invest_agent.settings import get_settings, load_settings

    ensure_db(db_path)

    settings = load_settings(settings_path) if settings_path else get_settings()
    orchestrator = create_orchestrator(db_path, settings, lock=lock)

    # 스케줄러 실행은 force=False로 실행 (스케줄러 레벨에서 중복 방지 처리)
    await orchestrator.run_once(asset_filter=asset_filter, force=False)


def install_windows_task(
    task_name: str,
    python_exe: str,
    script_path: str,
    db_path: str,
    settings_path: str | None = None,
    asset_filter: str | None = None,
    interval_minutes: int = 60,
    start_time: str = "09:00",
) -> bool:
    """Windows 작업 스케줄러에 정기 작업 등록.

    Args:
        task_name: 작업 이름
        python_exe: Python 실행 파일 경로
        script_path: 실행할 스크립트 경로 (보통 cli.py 또는 전용 러너)
        db_path: DB 경로
        settings_path: 설정 파일 경로 (선택)
        asset_filter: 자산 필터 (쉼표 구분, 선택)
        interval_minutes: 실행 간격 (분)
        start_time: 시작 시각 (HH:MM 형식)

    Returns:
        성공 여부
    """
    # 인수 구성 (--force 제거, 스케줄러 레벨에서 중복 방지)
    args = [
        "run",
        "once",
        "--db", db_path,
    ]
    if settings_path:
        args.extend(["--config", settings_path])
    if asset_filter:
        args.extend(["--asset-filter", asset_filter])

    args_str = " ".join(args)

    # PowerShell 명령 구성
    # schtasks /Create /TN "TaskName" /TR "python.exe script.py args" /SC MINUTE /MO 60 /ST 09:00 /F
    cmd = [
        "schtasks", "/Create",
        "/TN", task_name,
        "/TR", f'"{python_exe}" "{script_path}" {args_str}',
        "/SC", "MINUTE",
        "/MO", str(interval_minutes),
        "/ST", start_time,
        "/F",  # 기존 작업 덮어쓰기
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        print(f"작업 등록 성공: {result.stdout}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"작업 등록 실패: {e.stderr}")
        return False


def remove_windows_task(task_name: str) -> bool:
    """Windows 작업 스케줄러에서 작업 제거."""
    cmd = ["schtasks", "/Delete", "/TN", task_name, "/F"]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True)
        return True
    except subprocess.CalledProcessError:
        return False


def get_windows_task_status(task_name: str) -> dict:
    """Windows 작업 스케줄러 작업 상태 조회."""
    cmd = ["schtasks", "/Query", "/TN", task_name, "/V", "/FO", "CSV"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        # CSV 파싱
        lines = result.stdout.strip().split("\n")
        if len(lines) >= 2:
            headers = lines[0].split(",")
            values = lines[1].split(",")
            return dict(zip(headers, values))
    except subprocess.CalledProcessError:
        pass
    return {"TaskName": task_name, "Status": "NotFound"}


def create_scheduler_runner_script(output_path: str) -> None:
    """스케줄러 전용 실행 스크립트 생성.

    Windows 작업 스케줄러에서 직접 호출할 수 있는 독립 실행 파일 생성.
    """
    script_content = '''#!/usr/bin/env python3
"""스케줄러 전용 실행 진입점.

Windows 작업 스케줄러에서 호출용.
환경변수로 설정 전달:
- INVEST_DB_PATH: DB 경로 (필수)
- INVEST_SETTINGS_PATH: 설정 파일 경로 (선택)
- INVEST_ASSET_FILTER: 자산 필터 쉼표구분 (선택)
"""

import asyncio
import os
import sys

# 프로젝트 루트를 경로에 추가
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from invest_agent.runtime.scheduler import run_scheduled_task


async def main():
    db_path = os.environ.get("INVEST_DB_PATH", "data/agent.db")
    settings_path = os.environ.get("INVEST_SETTINGS_PATH")
    asset_filter = os.environ.get("INVEST_ASSET_FILTER")

    asset_list = None
    if asset_filter:
        asset_list = [a.strip().upper() for a in asset_filter.split(",") if a.strip()]

    await run_scheduled_task(
        db_path=db_path,
        settings_path=settings_path,
        asset_filter=asset_list,
    )


if __name__ == "__main__":
    asyncio.run(main())
'''
    Path(output_path).write_text(script_content, encoding="utf-8")


__all__ = [
    "Scheduler",
    "SchedulerConfig",
    "run_scheduled_task",
    "install_windows_task",
    "remove_windows_task",
    "get_windows_task_status",
    "create_scheduler_runner_script",
]
