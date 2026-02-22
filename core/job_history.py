import sqlite3
import os
import json
from datetime import datetime

META_DB = os.path.join(os.path.dirname(__file__), '..', 'data', 'rpa_jobs.db')


def _get_conn():
    """DB 연결 + 테이블 자동 생성"""
    os.makedirs(os.path.dirname(META_DB), exist_ok=True)
    conn = sqlite3.connect(META_DB)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS job_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_name TEXT NOT NULL,
            url TEXT,
            goal TEXT,
            status TEXT DEFAULT 'pending',
            schedule TEXT,
            code TEXT,
            output TEXT,
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            executed_at TIMESTAMP,
            completed_at TIMESTAMP
        )
    """)
    conn.commit()
    return conn


def create_job(task_name: str, url: str, goal: str, schedule: str = None, code: str = None) -> int:
    """작업 생성, job_id 반환"""
    conn = _get_conn()
    cursor = conn.execute(
        "INSERT INTO job_history (task_name, url, goal, schedule, code) VALUES (?, ?, ?, ?, ?)",
        (task_name, url, goal, schedule, code)
    )
    conn.commit()
    job_id = cursor.lastrowid
    conn.close()
    return job_id


def update_job_status(job_id: int, status: str, output: str = None, error: str = None, code: str = None):
    """작업 상태 업데이트"""
    conn = _get_conn()
    now = datetime.now().isoformat()

    if status == "running":
        conn.execute(
            "UPDATE job_history SET status = ?, executed_at = ? WHERE id = ?",
            (status, now, job_id)
        )
    elif status in ("success", "failed"):
        conn.execute(
            "UPDATE job_history SET status = ?, output = ?, error = ?, completed_at = ? WHERE id = ?",
            (status, output, error, now, job_id)
        )

    if code:
        conn.execute("UPDATE job_history SET code = ? WHERE id = ?", (code, job_id))

    conn.commit()
    conn.close()


def get_history(limit: int = 50) -> list:
    """실행 이력 조회"""
    conn = _get_conn()
    rows = conn.execute(
        """SELECT id, task_name, url, goal, status, schedule,
                  created_at, executed_at, completed_at, error
           FROM job_history ORDER BY id DESC LIMIT ?""",
        (limit,)
    ).fetchall()
    conn.close()

    return [
        {
            "id": r[0], "task_name": r[1], "url": r[2], "goal": r[3],
            "status": r[4], "schedule": r[5], "created_at": r[6],
            "executed_at": r[7], "completed_at": r[8], "error": r[9]
        }
        for r in rows
    ]


def get_job(job_id: int) -> dict:
    """작업 상세 조회"""
    conn = _get_conn()
    row = conn.execute(
        "SELECT * FROM job_history WHERE id = ?", (job_id,)
    ).fetchone()
    conn.close()

    if not row:
        return None

    cols = ["id", "task_name", "url", "goal", "status", "schedule",
            "code", "output", "error", "created_at", "executed_at", "completed_at"]
    return dict(zip(cols, row))


def delete_job(job_id: int) -> bool:
    """작업 삭제"""
    conn = _get_conn()
    cursor = conn.execute("DELETE FROM job_history WHERE id = ?", (job_id,))
    conn.commit()
    deleted = cursor.rowcount > 0
    conn.close()
    return deleted
