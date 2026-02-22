import os
from datetime import datetime
from jinja2 import Environment, FileSystemLoader

from core.job_history import get_job

TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), '..', 'templates')
REPORT_DIR = os.path.join(os.path.dirname(__file__), '..', 'output', 'reports')


def generate_report(job_id: int) -> str:
    """
    작업 결과를 HTML 보고서로 생성

    Returns: 생성된 보고서 파일 경로
    """
    job = get_job(job_id)
    if not job:
        raise ValueError(f"Job {job_id} not found")

    os.makedirs(REPORT_DIR, exist_ok=True)

    env = Environment(loader=FileSystemLoader(TEMPLATE_DIR))
    template = env.get_template('report.html')

    html = template.render(
        task_name=job.get("task_name", ""),
        status=job.get("status", "unknown"),
        url=job.get("url", ""),
        goal=job.get("goal", ""),
        schedule=job.get("schedule"),
        created_at=job.get("created_at", ""),
        executed_at=job.get("executed_at"),
        completed_at=job.get("completed_at"),
        output=job.get("output", ""),
        error=job.get("error", ""),
        code=job.get("code", ""),
        report_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f"report_{job_id}_{timestamp}.html"
    filepath = os.path.join(REPORT_DIR, filename)

    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(html)

    return filepath


# 테스트용
if __name__ == "__main__":
    import sys
    sys.path.insert(0, '/Users/leesangpyoung/workspace_ai/rpa_agent')
    from core.job_history import create_job, update_job_status

    # 테스트 작업 생성
    job_id = create_job(
        task_name="네이버 날씨 검색 테스트",
        url="https://naver.com",
        goal="네이버에서 날씨를 검색",
        schedule="매일 09:00",
        code='print("hello world")'
    )
    update_job_status(job_id, "success", output="검색 완료")

    # 보고서 생성
    path = generate_report(job_id)
    print(f"보고서 생성 완료: {path}")
