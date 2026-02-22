"""
사이트별 로그인 레시피 관리.
검증된 로그인 셀렉터를 저장하여 LLM 없이 확정적으로 로그인 코드 생성.
"""
import json
import os
import copy
from urllib.parse import urlparse

_RECIPE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "data", "login_recipes.json"
)


def _domain_key(url: str) -> str:
    """URL → 도메인 키 (www. 제거)"""
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        host = url.lower()
    return host.replace("www.", "").split(":")[0]


def load_recipes() -> dict:
    """레시피 JSON 파일 로드"""
    if not os.path.exists(_RECIPE_FILE):
        return {}
    try:
        with open(_RECIPE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def get_recipe(url: str) -> dict | None:
    """URL에 매칭되는 레시피 반환. 없으면 None."""
    domain = _domain_key(url)
    recipes = load_recipes()
    # 정확한 도메인 매칭
    if domain in recipes:
        return recipes[domain]
    # 서브도메인 무시 매칭 (예: mail.naver.com → naver.com)
    parts = domain.split(".")
    if len(parts) > 2:
        parent = ".".join(parts[-2:])
        if parent in recipes:
            return recipes[parent]
    return None


def recipe_to_actions(recipe: dict) -> list:
    """레시피 → 코드 생성용 액션 리스트 변환 (SITE_ID/SITE_PW → os.getenv)"""
    actions = []
    for a in recipe.get("actions", []):
        act = copy.deepcopy(a)
        val = act.get("value", "")
        if val == "SITE_ID":
            act["value"] = 'os.getenv("SITE_ID")'
        elif val == "SITE_PW":
            act["value"] = 'os.getenv("SITE_PW")'
        actions.append(act)
    return actions


def save_recipe(url: str, name: str, login_url: str | None, actions: list):
    """새 레시피 저장 (actions는 원본 형식: value=SITE_ID/SITE_PW)"""
    domain = _domain_key(url)
    recipes = load_recipes()
    recipes[domain] = {
        "name": name,
        "login_url": login_url,
        "actions": actions,
    }
    os.makedirs(os.path.dirname(_RECIPE_FILE), exist_ok=True)
    with open(_RECIPE_FILE, "w", encoding="utf-8") as f:
        json.dump(recipes, f, ensure_ascii=False, indent=2)
    print(f"[Recipe] 저장: {domain} ({name})")


def delete_recipe(domain: str):
    """레시피 삭제"""
    recipes = load_recipes()
    domain = domain.replace("www.", "").lower()
    if domain in recipes:
        del recipes[domain]
        with open(_RECIPE_FILE, "w", encoding="utf-8") as f:
            json.dump(recipes, f, ensure_ascii=False, indent=2)
        print(f"[Recipe] 삭제: {domain}")


def list_recipes() -> list:
    """모든 레시피 요약 리스트"""
    recipes = load_recipes()
    return [
        {"domain": d, "name": r.get("name", d), "login_url": r.get("login_url")}
        for d, r in recipes.items()
    ]
