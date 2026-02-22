import asyncio
import os
import sys
from datetime import datetime
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from core.job_history import update_job_status, get_job
from core.code_validator import validate_code, CodeValidationError
from core.self_healer import run_with_healing
from core.account_manager import resolve_env_vars
from core.report_generator import generate_report

# 싱글턴 스케줄러
_scheduler = None


def get_scheduler() -> BackgroundScheduler:
    """스케줄러 싱글턴 반환"""
    global _scheduler
    if _scheduler is None:
        _scheduler = BackgroundScheduler()
        _scheduler.start()
    return _scheduler


def _run_rpa_job(job_id: int):
    """
    스케줄러에서 호출되는 RPA 작업 실행 함수
    (별도 스레드에서 실행됨 - Streamlit 컨텍스트 없음)
    """
    job = get_job(job_id)
    if not job:
        print(f"[Scheduler] Job {job_id} not found")
        return

    code = job.get("code", "")
    if not code:
        update_job_status(job_id, "failed", error="실행할 코드가 없습니다")
        return

    # 상태 업데이트: running
    update_job_status(job_id, "running")
    print(f"[Scheduler] Job {job_id} 실행 시작: {job['task_name']}")

    # 환경변수 준비 (계정 정보 자동 주입)
    env_vars = resolve_env_vars(job.get("url", ""))
    if env_vars:
        print(f"[Scheduler] 계정 연결: {env_vars.get('SITE_ID', '')}")

    # 자가 수정 Loop으로 실행
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        result = loop.run_until_complete(
            run_with_healing(code, env_vars, task_name=job["task_name"])
        )
        loop.close()

        if result["status"] == "success":
            update_job_status(
                job_id, "success",
                output=result.get("output", "")[:2000]
            )
            print(f"[Scheduler] Job {job_id} 성공")
        else:
            update_job_status(
                job_id, "failed",
                error=result.get("error", "")[:2000]
            )
            print(f"[Scheduler] Job {job_id} 실패: {result.get('error', '')[:100]}")

        # 보고서 자동 생성
        try:
            report_path = generate_report(job_id)
            print(f"[Scheduler] 보고서 생성: {report_path}")
        except Exception as re:
            print(f"[Scheduler] 보고서 생성 실패: {re}")

    except Exception as e:
        update_job_status(job_id, "failed", error=str(e)[:2000])
        print(f"[Scheduler] Job {job_id} 예외: {e}")


def schedule_job(job_id: int, schedule_str: str) -> str:
    """
    작업을 스케줄에 등록

    schedule_str 형식:
    - "now" 또는 "즉시" → 즉시 실행
    - "09:00" → 매일 09:00
    - "daily at 09:00" → 매일 09:00
    - "2026-02-22 09:00" → 특정 일시에 1회 실행
    """
    scheduler = get_scheduler()
    scheduler_job_id = f"rpa_job_{job_id}"

    # 기존 스케줄 제거
    existing = scheduler.get_job(scheduler_job_id)
    if existing:
        scheduler.remove_job(scheduler_job_id)

    schedule_str = (schedule_str or "").strip().lower()

    if not schedule_str or schedule_str in ("now", "즉시", "즉시 실행"):
        # 즉시 실행
        scheduler.add_job(
            _run_rpa_job,
            trigger=DateTrigger(),
            args=[job_id],
            id=scheduler_job_id
        )
        return "즉시 실행 등록됨"

    elif "daily" in schedule_str or (schedule_str.count(":") == 1 and len(schedule_str) <= 10):
        # 매일 반복: "09:00" 또는 "daily at 09:00"
        import re
        time_match = re.search(r'(\d{1,2}):(\d{2})', schedule_str)
        if time_match:
            hour, minute = int(time_match.group(1)), int(time_match.group(2))
            scheduler.add_job(
                _run_rpa_job,
                trigger=CronTrigger(hour=hour, minute=minute),
                args=[job_id],
                id=scheduler_job_id
            )
            return f"매일 {hour:02d}:{minute:02d} 실행 등록됨"

    else:
        # 특정 일시: "2026-02-22 09:00"
        try:
            run_date = datetime.strptime(schedule_str, "%Y-%m-%d %H:%M")
            scheduler.add_job(
                _run_rpa_job,
                trigger=DateTrigger(run_date=run_date),
                args=[job_id],
                id=scheduler_job_id
            )
            return f"{run_date} 1회 실행 등록됨"
        except ValueError:
            pass

    return f"스케줄 형식 인식 실패: '{schedule_str}'"


def cancel_job(job_id: int) -> bool:
    """스케줄 취소"""
    scheduler = get_scheduler()
    scheduler_job_id = f"rpa_job_{job_id}"
    existing = scheduler.get_job(scheduler_job_id)
    if existing:
        scheduler.remove_job(scheduler_job_id)
        return True
    return False


def list_scheduled_jobs() -> list:
    """등록된 스케줄 목록"""
    scheduler = get_scheduler()
    jobs = []
    for job in scheduler.get_jobs():
        jobs.append({
            "id": job.id,
            "next_run": str(job.next_run_time) if job.next_run_time else None,
            "trigger": str(job.trigger)
        })
    return jobs


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 배치 실행
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def _run_batch_job(batch_id: int):
    """APScheduler 스레드에서 호출되는 배치 실행 함수"""
    print(f"[Scheduler] Batch {batch_id} 실행 시작")
    try:
        from core.master_manager import run_batch_job
        run_batch_job(batch_id)
        print(f"[Scheduler] Batch {batch_id} 완료")
    except Exception as e:
        print(f"[Scheduler] Batch {batch_id} 예외: {e}")


def schedule_batch(batch_id: int, schedule_str: str) -> str:
    """배치 그룹을 스케줄에 등록"""
    scheduler = get_scheduler()
    scheduler_job_id = f"batch_{batch_id}"

    existing = scheduler.get_job(scheduler_job_id)
    if existing:
        scheduler.remove_job(scheduler_job_id)

    schedule_str = (schedule_str or "").strip().lower()

    if not schedule_str or schedule_str in ("now", "즉시", "즉시 실행"):
        scheduler.add_job(
            _run_batch_job,
            trigger=DateTrigger(),
            args=[batch_id],
            id=scheduler_job_id
        )
        return "배치 즉시 실행 등록됨"

    elif "daily" in schedule_str or (schedule_str.count(":") == 1 and len(schedule_str) <= 10):
        import re
        time_match = re.search(r'(\d{1,2}):(\d{2})', schedule_str)
        if time_match:
            hour, minute = int(time_match.group(1)), int(time_match.group(2))
            scheduler.add_job(
                _run_batch_job,
                trigger=CronTrigger(hour=hour, minute=minute),
                args=[batch_id],
                id=scheduler_job_id
            )
            return f"배치 매일 {hour:02d}:{minute:02d} 실행 등록됨"

    else:
        try:
            run_date = datetime.strptime(schedule_str, "%Y-%m-%d %H:%M")
            scheduler.add_job(
                _run_batch_job,
                trigger=DateTrigger(run_date=run_date),
                args=[batch_id],
                id=scheduler_job_id
            )
            return f"배치 {run_date} 1회 실행 등록됨"
        except ValueError:
            pass

    return f"배치 스케줄 형식 인식 실패: '{schedule_str}'"


def cancel_batch(batch_id: int) -> bool:
    """배치 스케줄 취소"""
    scheduler = get_scheduler()
    scheduler_job_id = f"batch_{batch_id}"
    existing = scheduler.get_job(scheduler_job_id)
    if existing:
        scheduler.remove_job(scheduler_job_id)
        return True
    return False
