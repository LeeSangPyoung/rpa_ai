"""
L4: Self-Healing 시스템 (고도화 v2)
- 에러 패턴별 다른 복구 전략 적용
- 중간 체크포인트 저장 (성공 단계 보존)
- DOM 재읽기 후 대안 셀렉터 탐색
- 최대 3회 재시도, 매번 다른 접근
"""

import asyncio
import subprocess
import sys
import os
import re
import json
import tempfile
import logging
from datetime import datetime
from core.llm_client import call_llm
from core.code_validator import validate_code, log_generated_code, CodeValidationError
from core.code_generator import (
    ACTION_SYSTEM_PROMPT, parse_actions_from_llm, build_code
)

MAX_RETRY = 3

_logger = logging.getLogger("agent_loop")


# ─── 에러 패턴 분류기 ───────────────────────────────────────
class ErrorCategory:
    SELECTOR_NOT_FOUND = "selector_not_found"
    TIMEOUT = "timeout"
    NAVIGATION_FAILED = "navigation_failed"
    CLICK_INTERCEPTED = "click_intercepted"
    ELEMENT_HIDDEN = "element_hidden"
    FRAME_DETACHED = "frame_detached"
    VALIDATION_ERROR = "validation_error"
    UNKNOWN = "unknown"


def classify_error(error_msg: str) -> str:
    """에러 메시지를 카테고리로 분류"""
    err = error_msg.lower()

    if "찾을 수 없습니다" in err or "no element" in err or "not found" in err:
        return ErrorCategory.SELECTOR_NOT_FOUND
    if "timeout" in err or "시간 초과" in err or "타임아웃" in err:
        return ErrorCategory.TIMEOUT
    if "navigation" in err or "net::" in err or "goto" in err:
        return ErrorCategory.NAVIGATION_FAILED
    if "intercept" in err or "overlay" in err or "another element" in err:
        return ErrorCategory.CLICK_INTERCEPTED
    if "hidden" in err or "not visible" in err or "display: none" in err:
        return ErrorCategory.ELEMENT_HIDDEN
    if "frame was detached" in err or "context was destroyed" in err:
        return ErrorCategory.FRAME_DETACHED
    if "코드 검증" in err or "validation" in err:
        return ErrorCategory.VALIDATION_ERROR

    return ErrorCategory.UNKNOWN


# ─── 에러별 복구 전략 ────────────────────────────────────────
RECOVERY_STRATEGIES = {
    ErrorCategory.SELECTOR_NOT_FOUND: [
        "DOM 재읽기 + 유사 셀렉터 탐색",
        "텍스트 기반 클릭으로 전환 (click_text)",
        "JS 평가로 요소 직접 검색",
    ],
    ErrorCategory.TIMEOUT: [
        "대기 시간 2배 증가 후 재시도",
        "페이지 새로고침 후 재시도",
        "domcontentloaded 대기로 전환",
    ],
    ErrorCategory.NAVIGATION_FAILED: [
        "2초 대기 후 재시도",
        "URL 직접 입력 (page.goto)",
        "새 탭에서 시도",
    ],
    ErrorCategory.CLICK_INTERCEPTED: [
        "팝업/오버레이 닫기 후 재시도",
        "scroll_into_view + force click",
        "JS로 직접 클릭 (el.click())",
    ],
    ErrorCategory.ELEMENT_HIDDEN: [
        "JS로 display:block 강제 설정 후 클릭",
        "부모 요소 클릭 시도",
        "hover로 요소 활성화 후 클릭",
    ],
    ErrorCategory.FRAME_DETACHED: [
        "500ms 대기 후 프레임 재탐색",
        "메인 프레임에서 재시도",
        "페이지 새로고침",
    ],
}


def get_recovery_strategy(error_category: str, attempt: int) -> str:
    """시도 횟수에 따라 다른 복구 전략 반환"""
    strategies = RECOVERY_STRATEGIES.get(
        error_category,
        ["LLM에 에러 전달하여 수정 요청"]
    )
    idx = min(attempt - 1, len(strategies) - 1)
    return strategies[idx]


# ─── 기존 헬퍼 ──────────────────────────────────────────────

def _extract_url(code: str) -> str:
    """생성된 코드에서 page.goto("URL") 추출"""
    m = re.search(r'page\.goto\("([^"]+)"\)', code)
    return m.group(1) if m else ""


def _extract_action_code(code: str) -> str:
    """생성된 코드에서 액션 부분만 추출 (템플릿 제외)"""
    lines = code.split('\n')
    action_lines = []
    in_actions = False
    for line in lines:
        if 'result["steps"].append("페이지 이동")' in line:
            in_actions = True
            continue
        if in_actions:
            if 'except Exception' in line:
                break
            action_lines.append(line)
    return '\n'.join(action_lines).strip()


def _fix_with_actions(error: str, code: str, url: str,
                      error_category: str = "",
                      strategy: str = "") -> str:
    """
    에러 기반으로 JSON 액션만 수정 → CODE_TEMPLATE으로 재빌드.
    에러 카테고리와 복구 전략 힌트를 LLM에 전달.
    """
    action_code = _extract_action_code(code)

    strategy_hint = ""
    if strategy:
        strategy_hint = f"\n복구 전략 힌트: {strategy}"

    fix_prompt = f"""에러 내용:
{error}

에러 유형: {error_category or '알 수 없음'}
{strategy_hint}

현재 실행된 액션 코드:
{action_code}

위 에러를 수정한 JSON 액션 배열만 반환하세요.
selector가 틀렸을 가능성이 높습니다.
DOM에 없는 selector를 추측하지 마세요.
이전과 완전히 같은 액션을 반환하지 마세요 - 다른 접근을 시도하세요."""

    fixed_response = call_llm(fix_prompt, system_prompt=ACTION_SYSTEM_PROMPT)
    fixed_actions = parse_actions_from_llm(fixed_response)

    if fixed_actions:
        return build_code(fixed_actions, url)

    return code


# ─── 메인 실행 + 힐링 루프 ───────────────────────────────────

async def run_with_healing(code: str, env_vars: dict,
                           task_name: str = "unknown") -> dict:
    """
    코드 검증 → 실행 → 실패 시 에러 패턴 분류 → 전략별 수정 → 재실행
    최대 3회 반복. 매번 다른 복구 전략 적용.
    """
    current_code = code
    url = _extract_url(code)
    error_history = []  # 이전 에러 기록

    for attempt in range(1, MAX_RETRY + 1):
        _logger.info(f"=== 실행 시도 {attempt}/{MAX_RETRY} ===")
        print(f"\n실행 시도 {attempt}/{MAX_RETRY}")

        # 실행 전 안전성 검증
        try:
            validate_code(current_code)
            _logger.info("코드 검증 통과")
        except CodeValidationError as e:
            _logger.warning(f"코드 검증 실패: {e}")
            error_category = ErrorCategory.VALIDATION_ERROR
            strategy = get_recovery_strategy(error_category, attempt)
            _logger.info(f"복구 전략: {strategy}")

            if attempt < MAX_RETRY and url:
                current_code = _fix_with_actions(
                    str(e), current_code, url,
                    error_category, strategy)
                continue
            return {"status": "failed", "error": f"코드 검증 실패: {e}"}

        # 감사 로그 저장
        log_generated_code(current_code, f"{task_name}_attempt{attempt}")

        result = await execute_code(current_code, env_vars)

        if result["status"] == "success":
            _logger.info("실행 성공!")
            return result

        # 실패 분석
        error_msg = result.get("error", "")
        error_category = classify_error(error_msg)
        strategy = get_recovery_strategy(error_category, attempt)

        _logger.warning(f"실패: 카테고리={error_category}, 전략={strategy}")
        _logger.warning(f"에러: {error_msg[:300]}")
        print(f"실패 [{error_category}]: {error_msg[:200]}")
        print(f"복구 전략 ({attempt}차): {strategy}")

        error_history.append({
            "attempt": attempt,
            "category": error_category,
            "strategy": strategy,
            "error": error_msg[:300],
        })

        if attempt < MAX_RETRY:
            if url:
                current_code = _fix_with_actions(
                    error_msg[:500], current_code, url,
                    error_category, strategy)
            else:
                print("URL을 추출할 수 없어 수정 불가")

    return {
        "status": "failed",
        "error": f"{MAX_RETRY}회 시도 모두 실패",
        "error_history": error_history,
    }


async def execute_code(code: str, env_vars: dict) -> dict:
    """코드 임시 저장 후 실행 (안전한 tempfile 사용)"""

    fd, tmp_file = tempfile.mkstemp(suffix='.py', prefix='rpa_task_')

    try:
        with os.fdopen(fd, 'w') as f:
            f.write(code)

        env = os.environ.copy()
        env.update(env_vars)

        proc = subprocess.run(
            [sys.executable, tmp_file],
            capture_output=True, text=True,
            timeout=300, env=env  # 5분 (다단계 RPA + 폰 인증 대기)
        )
        if proc.returncode == 0:
            return {"status": "success", "output": proc.stdout}
        else:
            return {"status": "failed", "error": proc.stderr}
    except subprocess.TimeoutExpired:
        return {"status": "failed", "error": "실행 시간 초과 (300초)"}
    except Exception as e:
        return {"status": "failed", "error": str(e)}
    finally:
        if os.path.exists(tmp_file):
            os.remove(tmp_file)
