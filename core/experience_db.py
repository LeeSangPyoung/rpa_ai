"""
L2: 경험 DB (Experience Database)
- 성공한 작업의 액션 패턴을 저장/재사용
- 동일 의도 재요청 시 LLM 호출 건너뛰고 캐시된 Step 사용
- 실패 시 캐시 무효화 + 재탐색
"""

import json
import os
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'data', 'experience_db.json')


def _load_db() -> dict:
    if os.path.exists(DB_PATH):
        try:
            with open(DB_PATH, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return {}
    return {}


def _save_db(db: dict):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with open(DB_PATH, 'w', encoding='utf-8') as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def _make_key(site_domain: str, goal_type: str) -> str:
    """사이트:작업유형 키 생성"""
    return f"{site_domain}:{goal_type}"


def _extract_domain(url: str) -> str:
    """URL에서 도메인 추출"""
    try:
        return url.split("//")[-1].split("/")[0].replace("www.", "")
    except Exception:
        return url


def _classify_goal(goal: str) -> str:
    """목표를 카테고리로 분류"""
    goal_lower = goal.lower()
    categories = {
        "메일보내기": ["메일 보내", "메일좀 보내", "메일 작성", "send mail", "send email"],
        "메일확인": ["메일 확인", "메일 읽", "받은편지", "check mail"],
        "검색": ["검색", "search", "찾아"],
        "다운로드": ["다운로드", "download", "받아", "엑셀"],
        "로그인": ["로그인", "login", "sign in"],
        "게시글작성": ["글 작성", "글 쓰", "게시", "post", "write"],
    }
    for category, keywords in categories.items():
        if any(kw in goal_lower for kw in keywords):
            return category
    return "기타"


def save_experience(url: str, goal: str, actions: list,
                    execution_time_ms: int = 0):
    """성공한 작업 경험 저장"""
    db = _load_db()
    domain = _extract_domain(url)
    goal_type = _classify_goal(goal)
    key = _make_key(domain, goal_type)

    entry = db.get(key, {
        "domain": domain,
        "goal_type": goal_type,
        "total_runs": 0,
        "success_count": 0,
        "actions": [],
        "dom_hints": {},
    })

    entry["actions"] = actions
    entry["total_runs"] = entry.get("total_runs", 0) + 1
    entry["success_count"] = entry.get("success_count", 0) + 1
    entry["success_rate"] = entry["success_count"] / entry["total_runs"]
    entry["last_success"] = datetime.now().isoformat()
    entry["last_goal"] = goal
    entry["execution_time_ms"] = execution_time_ms

    # DOM 힌트: 액션에서 사용된 selector 목록 저장
    selectors_used = []
    for a in actions:
        sel = a.get("selector", "")
        if sel:
            selectors_used.append(sel)
    entry["dom_hints"]["required_selectors"] = selectors_used

    db[key] = entry
    _save_db(db)
    return key


def get_experience(url: str, goal: str) -> dict | None:
    """캐시된 경험 조회. 성공률 70% 이상만 반환"""
    db = _load_db()
    domain = _extract_domain(url)
    goal_type = _classify_goal(goal)
    key = _make_key(domain, goal_type)

    entry = db.get(key)
    if not entry:
        return None

    if entry.get("success_rate", 0) < 0.7:
        return None

    return entry


def invalidate_experience(url: str, goal: str):
    """실패 시 경험 캐시 무효화 (성공률 감소)"""
    db = _load_db()
    domain = _extract_domain(url)
    goal_type = _classify_goal(goal)
    key = _make_key(domain, goal_type)

    entry = db.get(key)
    if entry:
        entry["total_runs"] = entry.get("total_runs", 0) + 1
        entry["success_rate"] = entry.get("success_count", 0) / entry["total_runs"]
        if entry["success_rate"] < 0.5:
            # 성공률 50% 미만이면 캐시 삭제
            del db[key]
        else:
            db[key] = entry
        _save_db(db)


def list_experiences() -> list:
    """전체 경험 목록 반환"""
    db = _load_db()
    return [
        {
            "key": k,
            "domain": v.get("domain", ""),
            "goal_type": v.get("goal_type", ""),
            "success_rate": v.get("success_rate", 0),
            "total_runs": v.get("total_runs", 0),
            "last_success": v.get("last_success", ""),
            "last_goal": v.get("last_goal", ""),
        }
        for k, v in db.items()
    ]
