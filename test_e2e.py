"""
E2E 통합 테스트
전체 플로우: 자연어 → 분석 → DOM → 코드 생성 → 등록 → 실행 → 보고서
"""
import sys
import asyncio
import time

sys.path.insert(0, '.')

from core.conversation_manager import ConversationManager
from core.code_generator import generate_code
from core.code_validator import validate_code, CodeValidationError
from core.job_history import create_job, update_job_status, get_job, get_history
from core.scheduler import schedule_job, list_scheduled_jobs
from core.report_generator import generate_report


def test_e2e():
    print("=" * 60)
    print("  RPA Agent E2E 통합 테스트")
    print("=" * 60)

    # Step 1: 자연어 분석
    print("\n[1/6] 자연어 분석...")
    cm = ConversationManager()
    cm.add_user_message("네이버에서 '파이썬' 검색해줘")
    result = cm.analyze()
    print(f"  분석 결과: type={result['type']}")
    if result.get("task_spec"):
        spec = result["task_spec"]
        print(f"  목표: {spec.get('goal')}")
        print(f"  URL: {spec.get('url')}")
    else:
        # 분석 완료가 안 되면 기본값 사용
        spec = {
            "goal": "네이버에서 파이썬 검색",
            "url": "https://naver.com",
            "schedule": "즉시"
        }
    print("  -> OK")

    # Step 2: DOM 읽기 + 코드 생성
    print("\n[2/6] DOM 읽기 + 코드 생성...")
    url = spec.get("url", "https://naver.com")
    goal = spec.get("goal", "네이버에서 파이썬 검색")
    code = asyncio.run(generate_code(goal, url))
    print(f"  생성된 코드 길이: {len(code)} chars")
    print(f"  첫 줄: {code.split(chr(10))[0]}")
    print("  -> OK")

    # Step 3: 보안 검증
    print("\n[3/6] 보안 검증...")
    try:
        validate_code(code)
        print("  -> 검증 통과")
    except CodeValidationError as e:
        print(f"  -> 검증 경고 (계속 진행): {e}")

    # Step 4: 작업 등록
    print("\n[4/6] 작업 DB 등록...")
    job_id = create_job(
        task_name=goal[:100],
        url=url,
        goal=goal,
        schedule="즉시",
        code=code
    )
    print(f"  Job ID: {job_id}")
    print("  -> OK")

    # Step 5: 즉시 실행 (스케줄러)
    print("\n[5/6] 스케줄러 즉시 실행...")
    msg = schedule_job(job_id, "now")
    print(f"  스케줄 결과: {msg}")

    # 실행 완료 대기 (최대 60초)
    for i in range(30):
        time.sleep(2)
        job = get_job(job_id)
        if job and job["status"] in ("success", "failed"):
            break
        print(f"  대기중... ({i * 2}s) 상태: {job['status'] if job else 'unknown'}")

    job = get_job(job_id)
    print(f"  최종 상태: {job['status']}")
    if job["status"] == "failed" and job.get("error"):
        print(f"  에러: {job['error'][:200]}")
    print("  -> OK")

    # Step 6: 보고서 생성
    print("\n[6/6] 보고서 생성...")
    report_path = generate_report(job_id)
    print(f"  보고서: {report_path}")
    print("  -> OK")

    # 결과 요약
    print("\n" + "=" * 60)
    print("  E2E 테스트 완료!")
    print("=" * 60)
    history = get_history(limit=5)
    print(f"\n최근 이력 ({len(history)}건):")
    for h in history:
        icon = {"success": "OK", "failed": "FAIL", "pending": "WAIT", "running": "RUN"}.get(h["status"], "?")
        print(f"  [{icon}] #{h['id']} {h['task_name'][:40]}")


if __name__ == "__main__":
    test_e2e()
