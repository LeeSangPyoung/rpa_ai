"""
L4: 상태 검증기 (State Validator)
- 매 Step 실행 후 현재 상태가 기대 상태와 일치하는지 검증
- URL 변경, 요소 존재, 비즈니스 결과 확인
"""

import os


async def validate_after_action(page, action: dict, prev_url: str = "") -> dict:
    """
    액션 실행 후 상태 검증.
    Returns: {"valid": bool, "reason": str, "recovery": str}
    """
    act_type = action.get("action", "")
    current_url = page.url
    result = {"valid": True, "reason": "", "recovery": "none"}

    try:
        # goto 액션: URL 변경 확인
        if act_type == "goto":
            target = action.get("value", "")
            if target and target.split("//")[-1].split("/")[0] not in current_url:
                result = {
                    "valid": False,
                    "reason": f"URL 이동 실패: 목표={target}, 현재={current_url}",
                    "recovery": "retry_goto"
                }

        # click/click_text 후: 페이지가 변경되었거나 새 요소 나타남 확인
        elif act_type in ("click", "click_text", "enter"):
            # 에러 메시지 감지
            error_selectors = [
                ".error_message", ".alert-danger", "[class*=error]",
                "[class*=fail]", ".err_msg",
            ]
            for sel in error_selectors:
                try:
                    el = page.locator(sel).first
                    if await el.is_visible(timeout=1000):
                        text = await el.text_content()
                        result = {
                            "valid": False,
                            "reason": f"에러 메시지 감지: {text[:100]}",
                            "recovery": "report_error"
                        }
                        break
                except Exception:
                    continue

        # fill 액션: 값이 실제로 입력되었는지 확인
        elif act_type in ("fill", "type"):
            selector = action.get("selector", "")
            expected = action.get("value", "")
            if selector and expected:
                try:
                    actual = await page.locator(selector).first.input_value(timeout=2000)
                    if actual != expected and expected not in ("SITE_ID", "SITE_PW",
                                                                "site_id", "site_pw"):
                        result = {
                            "valid": False,
                            "reason": f"입력값 불일치: expected={expected[:30]}, actual={actual[:30]}",
                            "recovery": "retry_fill"
                        }
                except Exception:
                    pass

    except Exception as e:
        result = {
            "valid": False,
            "reason": f"검증 중 오류: {str(e)[:100]}",
            "recovery": "skip"
        }

    return result


async def validate_login_success(page) -> dict:
    """로그인 성공 여부 검증"""
    current_url = page.url

    # 로그인 페이지에 여전히 있으면 실패
    login_indicators = ["login", "signin", "nidlogin"]
    if any(ind in current_url.lower() for ind in login_indicators):
        # 에러 메시지 확인
        error_texts = []
        for sel in [".err_common", "#err_common", ".error_message",
                    "[class*=login_error]", ".alert"]:
            try:
                el = page.locator(sel).first
                if await el.is_visible(timeout=1000):
                    text = await el.text_content()
                    if text:
                        error_texts.append(text.strip()[:100])
            except Exception:
                continue

        return {
            "valid": False,
            "reason": f"로그인 페이지에 여전히 있음. 에러: {'; '.join(error_texts) or '없음'}",
            "recovery": "retry_login"
        }

    return {"valid": True, "reason": "로그인 성공", "recovery": "none"}


async def validate_final_state(page, goal: str) -> dict:
    """
    최종 비즈니스 결과 검증.
    목표별로 다른 검증 수행.
    """
    goal_lower = goal.lower()
    current_url = page.url
    title = await page.title()

    # 메일 전송 검증
    if any(kw in goal_lower for kw in ["메일 보내", "메일 전송", "send mail"]):
        success_indicators = ["전송", "보냈습니다", "완료", "sent", "발송"]
        page_text = ""
        try:
            page_text = await page.locator("body").text_content(timeout=3000)
            page_text = page_text[:2000] if page_text else ""
        except Exception:
            pass

        if any(ind in page_text for ind in success_indicators):
            return {"valid": True, "reason": "메일 전송 완료 확인"}
        if any(ind in title for ind in success_indicators):
            return {"valid": True, "reason": "메일 전송 완료 (타이틀 확인)"}

        return {
            "valid": False,
            "reason": "메일 전송 완료 확인 불가",
            "recovery": "check_manually"
        }

    # 다운로드 검증
    if any(kw in goal_lower for kw in ["다운로드", "download", "받아"]):
        download_dir = "./output/downloads"
        if os.path.exists(download_dir) and os.listdir(download_dir):
            return {"valid": True, "reason": "다운로드 파일 존재 확인"}
        return {
            "valid": False,
            "reason": "다운로드 파일 미발견",
            "recovery": "check_manually"
        }

    # 검색 검증
    if any(kw in goal_lower for kw in ["검색", "search"]):
        # 검색 결과 존재 확인
        try:
            results = await page.locator(
                ".search_result, .total_tit, [class*=search_result], "
                "[class*=result]"
            ).count()
            if results > 0:
                return {"valid": True, "reason": f"검색 결과 {results}개 발견"}
        except Exception:
            pass
        return {"valid": True, "reason": "검색 실행 완료 (결과 확인 불확실)"}

    # 기본: 에러 없으면 성공으로 간주
    return {"valid": True, "reason": "작업 실행 완료 (자동 검증 해당 없음)"}
