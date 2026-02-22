import sqlite3
import asyncio
import os
from datetime import datetime

META_DB = os.path.join(os.path.dirname(__file__), '..', 'data', 'rpa_jobs.db')


def _get_conn():
    conn = sqlite3.connect(META_DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    conn.executescript("""
    CREATE TABLE IF NOT EXISTS master_tasks (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT NOT NULL,
        url         TEXT,
        goal        TEXT,
        code        TEXT NOT NULL,
        source_job_id INTEGER,
        created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        last_run_at TIMESTAMP,
        run_count   INTEGER DEFAULT 0,
        is_active   INTEGER DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS batch_groups (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT NOT NULL,
        schedule    TEXT,
        created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        is_active   INTEGER DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS batch_items (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id           INTEGER NOT NULL REFERENCES batch_groups(id) ON DELETE CASCADE,
        master_task_id     INTEGER NOT NULL REFERENCES master_tasks(id) ON DELETE CASCADE,
        order_num          INTEGER NOT NULL,
        trigger_on_success INTEGER DEFAULT 1
    );
    """)
    conn.commit()
    return conn


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 마스터 태스크 CRUD
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def create_master_task(name, url, goal, code, source_job_id=None) -> int:
    conn = _get_conn()
    cur = conn.execute(
        "INSERT INTO master_tasks (name, url, goal, code, source_job_id) VALUES (?, ?, ?, ?, ?)",
        (name, url, goal, code, source_job_id)
    )
    conn.commit()
    task_id = cur.lastrowid
    conn.close()
    return task_id


def list_master_tasks(active_only=True) -> list:
    conn = _get_conn()
    if active_only:
        rows = conn.execute(
            "SELECT * FROM master_tasks WHERE is_active = 1 ORDER BY id DESC"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM master_tasks ORDER BY id DESC"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_master_task(task_id) -> dict:
    conn = _get_conn()
    row = conn.execute(
        "SELECT * FROM master_tasks WHERE id = ?", (task_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def update_master_task(task_id, **kwargs) -> bool:
    allowed = {"name", "url", "goal", "code", "is_active"}
    updates = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
    if not updates:
        return False
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = list(updates.values()) + [task_id]
    conn = _get_conn()
    conn.execute(f"UPDATE master_tasks SET {set_clause} WHERE id = ?", values)
    conn.commit()
    conn.close()
    return True


def delete_master_task(task_id) -> bool:
    conn = _get_conn()
    conn.execute("UPDATE master_tasks SET is_active = 0 WHERE id = ?", (task_id,))
    conn.commit()
    conn.close()
    return True


def _update_run_stats(task_id):
    conn = _get_conn()
    conn.execute(
        "UPDATE master_tasks SET last_run_at = ?, run_count = run_count + 1 WHERE id = ?",
        (datetime.now().isoformat(), task_id)
    )
    conn.commit()
    conn.close()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 배치 그룹 CRUD
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def create_batch_group(name, schedule=None) -> int:
    conn = _get_conn()
    cur = conn.execute(
        "INSERT INTO batch_groups (name, schedule) VALUES (?, ?)",
        (name, schedule)
    )
    conn.commit()
    batch_id = cur.lastrowid
    conn.close()
    return batch_id


def list_batch_groups(active_only=True) -> list:
    conn = _get_conn()
    if active_only:
        rows = conn.execute(
            "SELECT * FROM batch_groups WHERE is_active = 1 ORDER BY id DESC"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM batch_groups ORDER BY id DESC"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_batch_group(batch_id) -> dict:
    conn = _get_conn()
    row = conn.execute(
        "SELECT * FROM batch_groups WHERE id = ?", (batch_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def delete_batch_group(batch_id) -> bool:
    conn = _get_conn()
    conn.execute("UPDATE batch_groups SET is_active = 0 WHERE id = ?", (batch_id,))
    conn.commit()
    conn.close()
    return True


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 배치 아이템 관리
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def add_batch_item(batch_id, master_task_id, order_num, trigger_on_success=1) -> int:
    conn = _get_conn()
    cur = conn.execute(
        "INSERT INTO batch_items (batch_id, master_task_id, order_num, trigger_on_success) "
        "VALUES (?, ?, ?, ?)",
        (batch_id, master_task_id, order_num, trigger_on_success)
    )
    conn.commit()
    item_id = cur.lastrowid
    conn.close()
    return item_id


def get_batch_items(batch_id) -> list:
    conn = _get_conn()
    rows = conn.execute(
        "SELECT bi.*, mt.name as task_name, mt.url as task_url "
        "FROM batch_items bi "
        "JOIN master_tasks mt ON bi.master_task_id = mt.id "
        "WHERE bi.batch_id = ? "
        "ORDER BY bi.order_num",
        (batch_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def remove_batch_item(item_id) -> bool:
    conn = _get_conn()
    conn.execute("DELETE FROM batch_items WHERE id = ?", (item_id,))
    conn.commit()
    conn.close()
    return True


def update_batch_item_trigger(item_id, trigger_on_success) -> bool:
    conn = _get_conn()
    conn.execute(
        "UPDATE batch_items SET trigger_on_success = ? WHERE id = ?",
        (1 if trigger_on_success else 0, item_id)
    )
    conn.commit()
    conn.close()
    return True


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 실행 함수
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def run_master_task_now(task_id: int) -> str:
    """마스터 태스크 1개를 즉시 실행 (스케줄러에 위임)"""
    task = get_master_task(task_id)
    if not task:
        return "태스크를 찾을 수 없습니다"

    from core.job_history import create_job
    from core.scheduler import schedule_job

    job_id = create_job(
        task_name=f"[마스터] {task['name']}",
        url=task.get("url", ""),
        goal=task.get("goal", ""),
        schedule="마스터 즉시실행",
        code=task["code"]
    )
    result_msg = schedule_job(job_id, "now")
    _update_run_stats(task_id)
    return f"실행 등록됨 (job_id={job_id}) - {result_msg}"


def run_batch_job(batch_id: int):
    """
    배치 실행 (APScheduler 스레드에서 호출됨).
    순서대로 태스크를 실행하며, trigger_on_success에 따라 체인 제어.
    """
    from core.job_history import create_job, update_job_status
    from core.account_manager import resolve_env_vars
    from core.self_healer import run_with_healing
    from core.report_generator import generate_report

    items = get_batch_items(batch_id)
    if not items:
        print(f"[Batch] 배치 {batch_id}에 태스크가 없습니다")
        return

    print(f"[Batch] 배치 {batch_id} 시작: {len(items)}개 태스크")

    previous_success = True
    for item in items:
        task = get_master_task(item["master_task_id"])
        if not task:
            print(f"[Batch] 태스크 {item['master_task_id']} 없음, 건너뜀")
            continue

        # 트리거 체인: 이전 실패 시 건너뛰기
        if item["trigger_on_success"] and not previous_success:
            print(f"[Batch] '{task['name']}' 스킵 (이전 태스크 실패)")
            continue

        print(f"[Batch] '{task['name']}' 실행 시작 (순서 {item['order_num']})")

        # job_history에 레코드 생성
        job_id = create_job(
            task_name=f"[배치] {task['name']}",
            url=task.get("url", ""),
            goal=task.get("goal", ""),
            schedule="배치실행",
            code=task["code"]
        )
        update_job_status(job_id, "running")

        # 계정 매칭
        env_vars = resolve_env_vars(task.get("url", ""))

        # 실행
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(
                run_with_healing(task["code"], env_vars, task_name=task["name"])
            )
            loop.close()

            if result["status"] == "success":
                update_job_status(job_id, "success",
                                  output=result.get("output", "")[:2000])
                print(f"[Batch] '{task['name']}' 성공")
                previous_success = True
            else:
                update_job_status(job_id, "failed",
                                  error=result.get("error", "")[:2000])
                print(f"[Batch] '{task['name']}' 실패: {result.get('error', '')[:100]}")
                previous_success = False

            _update_run_stats(item["master_task_id"])

            try:
                generate_report(job_id)
            except Exception:
                pass

        except Exception as e:
            update_job_status(job_id, "failed", error=str(e)[:2000])
            print(f"[Batch] '{task['name']}' 예외: {e}")
            previous_success = False

    print(f"[Batch] 배치 {batch_id} 완료")
