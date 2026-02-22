"""
L4: Human-in-the-loop
- 자동 처리가 불가능한 상황 (캡차, 2FA, 보안 인증)에서 사용자 알림
- Streamlit session_state를 통한 사용자 대기/응답 처리
- 스크린샷 제공 + 타임아웃 설정
"""

import os
import asyncio
import logging
from datetime import datetime

_logger = logging.getLogger("agent_loop")

# Human intervention 상태 (Streamlit에서 접근)
_pending_intervention = None

SCREENSHOT_DIR = os.path.join(os.path.dirname(__file__), '..', 'output', 'screenshots')


class HumanInterventionRequired(Exception):
    """사람의 개입이 필요할 때 발생하는 예외"""
    def __init__(self, reason: str, screenshot_path: str = "",
                 intervention_type: str = "generic"):
        self.reason = reason
        self.screenshot_path = screenshot_path
        self.intervention_type = intervention_type
        super().__init__(reason)


def detect_human_required(page_url: str, page_title: str,
                          dom: dict, error_msg: str = "") -> dict | None:
    """
    사람의 개입이 필요한 상황 감지.
    Returns: {"type": str, "reason": str} or None
    """
    url_lower = page_url.lower()
    title_lower = page_title.lower()

    # 캡차 감지
    captcha_indicators = [
        "captcha", "recaptcha", "hcaptcha", "turnstile",
        "보안문자", "자동입력방지", "인증번호",
    ]
    for indicator in captcha_indicators:
        if indicator in url_lower or indicator in title_lower:
            return {"type": "captcha", "reason": f"캡차 감지: {indicator}"}

    # DOM 내 캡차 요소 확인
    for inp in dom.get("inputs", []):
        inp_id = (inp.get("id", "") + inp.get("name", "")).lower()
        if any(c in inp_id for c in ["captcha", "보안문자", "인증번호"]):
            return {"type": "captcha", "reason": f"캡차 입력 필드 발견: {inp_id}"}

    # 2FA / OTP 감지
    twofa_indicators = [
        "2fa", "two-factor", "otp", "인증번호", "본인확인",
        "휴대폰 인증", "sms 인증",
    ]
    for indicator in twofa_indicators:
        if indicator in url_lower or indicator in title_lower:
            return {"type": "2fa", "reason": f"2단계 인증 감지: {indicator}"}

    # 에러 메시지에서 감지
    if error_msg:
        err_lower = error_msg.lower()
        if any(c in err_lower for c in captcha_indicators):
            return {"type": "captcha", "reason": "에러에서 캡차 감지"}
        if any(c in err_lower for c in twofa_indicators):
            return {"type": "2fa", "reason": "에러에서 2FA 감지"}

    return None


async def request_human_intervention(page, reason: str,
                                      intervention_type: str = "generic",
                                      timeout: int = 120) -> dict:
    """
    사용자에게 개입을 요청하고 대기.
    Streamlit UI에서 스크린샷과 메시지를 표시.

    Returns: {"resolved": bool, "user_action": str}
    """
    global _pending_intervention

    # 스크린샷 캡처
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    screenshot_path = os.path.join(SCREENSHOT_DIR, f"human_{ts}.png")
    try:
        os.makedirs(SCREENSHOT_DIR, exist_ok=True)
        await page.screenshot(path=screenshot_path, full_page=False)
    except Exception as e:
        _logger.warning(f"개입 요청 스크린샷 실패: {e}")
        screenshot_path = ""

    _pending_intervention = {
        "type": intervention_type,
        "reason": reason,
        "screenshot": screenshot_path,
        "timestamp": datetime.now().isoformat(),
        "timeout": timeout,
        "resolved": False,
        "user_action": "",
    }

    _logger.info(f"=== Human intervention 요청 === type={intervention_type}, reason={reason}")

    # 대기 (Streamlit에서 해결될 때까지)
    elapsed = 0
    while elapsed < timeout:
        if _pending_intervention and _pending_intervention.get("resolved"):
            result = {
                "resolved": True,
                "user_action": _pending_intervention.get("user_action", ""),
            }
            _pending_intervention = None
            _logger.info(f"Human intervention 해결됨: {result['user_action']}")
            return result
        await asyncio.sleep(2)
        elapsed += 2

    # 타임아웃
    _logger.warning(f"Human intervention 타임아웃 ({timeout}초)")
    _pending_intervention = None
    return {"resolved": False, "user_action": "timeout"}


def resolve_intervention(user_action: str = "completed"):
    """Streamlit UI에서 호출: 사용자가 개입 완료를 알림"""
    global _pending_intervention
    if _pending_intervention:
        _pending_intervention["resolved"] = True
        _pending_intervention["user_action"] = user_action


def get_pending_intervention() -> dict | None:
    """Streamlit UI에서 호출: 대기 중인 개입 요청 확인"""
    return _pending_intervention


def cancel_intervention():
    """개입 요청 취소"""
    global _pending_intervention
    _pending_intervention = None
