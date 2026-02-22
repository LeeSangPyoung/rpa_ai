import keyring
import json
import re
import sqlite3
import os

SERVICE_NAME = "rpa_agent"


def _clean_url(url: str) -> str:
    """URL 끝에 붙은 한글 조사(에, 에서, 로, 을, 를 등) 제거"""
    if not url:
        return url
    url = url.strip()
    url = re.sub(r'[가-힣]+$', '', url).rstrip()
    return url
META_DB = os.path.join(os.path.dirname(__file__), '..', 'data', 'rpa_jobs.db')


def _get_conn():
    """DB 연결 + 테이블 자동 생성"""
    os.makedirs(os.path.dirname(META_DB), exist_ok=True)
    conn = sqlite3.connect(META_DB)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS accounts (
            site_name TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            username TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    return conn


def save_account(site_name: str, url: str, username: str, password: str):
    """계정 저장 - OS 키체인(비밀번호) + SQLite(메타정보)"""
    url = _clean_url(url)
    keyring.set_password(SERVICE_NAME, site_name, password)

    conn = _get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO accounts (site_name, url, username) VALUES (?, ?, ?)",
        (site_name, url, username)
    )
    conn.commit()
    conn.close()


def get_account(site_name: str) -> dict:
    """계정 조회 (비밀번호 포함)"""
    conn = _get_conn()
    row = conn.execute(
        "SELECT url, username FROM accounts WHERE site_name = ?",
        (site_name,)
    ).fetchone()
    conn.close()

    if not row:
        return None

    password = keyring.get_password(SERVICE_NAME, site_name)
    if not password:
        return None

    return {
        "site_name": site_name,
        "url": row[0],
        "username": row[1],
        "password": password
    }


def list_accounts() -> list:
    """등록된 계정 목록 (비밀번호 제외)"""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT site_name, url, username, created_at FROM accounts ORDER BY created_at DESC"
    ).fetchall()
    conn.close()

    return [
        {"site_name": r[0], "url": r[1], "username": r[2], "created_at": r[3]}
        for r in rows
    ]


def resolve_env_vars(url: str) -> dict:
    """URL 기반으로 등록된 계정을 찾아 환경변수 dict 반환"""
    env_vars = {}
    if not url:
        return env_vars
    accounts = list_accounts()
    for acc in accounts:
        if acc["url"] and acc["url"].split("//")[-1].split("/")[0] in url:
            full_acc = get_account(acc["site_name"])
            if full_acc:
                env_vars["SITE_ID"] = full_acc["username"]
                env_vars["SITE_PW"] = full_acc["password"]
                break
    return env_vars


def delete_account(site_name: str) -> bool:
    """계정 삭제"""
    try:
        keyring.delete_password(SERVICE_NAME, site_name)
    except keyring.errors.PasswordDeleteError:
        pass

    conn = _get_conn()
    cursor = conn.execute("DELETE FROM accounts WHERE site_name = ?", (site_name,))
    conn.commit()
    deleted = cursor.rowcount > 0
    conn.close()
    return deleted


# 테스트용
if __name__ == "__main__":
    import sys
    sys.path.insert(0, '/Users/leesangpyoung/workspace_ai/rpa_agent')

    # 저장 테스트
    save_account("test_site", "https://example.com", "testuser", "testpass123")
    print("저장 완료")

    # 목록 조회
    accounts = list_accounts()
    print(f"계정 목록: {accounts}")

    # 단건 조회
    acc = get_account("test_site")
    print(f"조회: site={acc['site_name']}, user={acc['username']}, pw={'*' * len(acc['password'])}")

    # 삭제
    delete_account("test_site")
    print(f"삭제 후 목록: {list_accounts()}")
