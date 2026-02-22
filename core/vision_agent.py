"""
L4: Vision Fallback 에이전트
- DOM 텍스트로 판단 불가 시 스크린샷 기반 분석
- 번호 오버레이 → 비전 모델로 요소 식별
- Qwen2.5-VL 또는 Ollama 비전 모델 활용 (설치된 경우)

Note: 비전 모델이 없으면 스크린샷만 저장하고 DOM 힌트를 반환
"""

import os
import base64
import logging
from datetime import datetime

_logger = logging.getLogger("agent_loop")

SCREENSHOT_DIR = os.path.join(os.path.dirname(__file__), '..', 'output', 'screenshots')
os.makedirs(SCREENSHOT_DIR, exist_ok=True)


def _check_vision_model() -> str | None:
    """설치된 비전 모델 확인 (Ollama)"""
    try:
        import requests
        resp = requests.get("http://localhost:11434/api/tags", timeout=3)
        models = [m["name"] for m in resp.json().get("models", [])]
        vision_models = [m for m in models if "vl" in m.lower() or "vision" in m.lower()]
        return vision_models[0] if vision_models else None
    except Exception:
        return None


async def capture_annotated_screenshot(page, elements: list = None) -> str:
    """
    스크린샷 캡처 + 번호 오버레이 (요소 식별용)
    Returns: 스크린샷 파일 경로
    """
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    screenshot_path = os.path.join(SCREENSHOT_DIR, f"vision_{ts}.png")

    # 번호 오버레이 JS (인터랙션 가능 요소에 번호 표시)
    if elements:
        overlay_js = """
        (elements) => {
            // 기존 오버레이 제거
            document.querySelectorAll('.rpa-overlay').forEach(el => el.remove());

            const sel = 'a, button, input, select, textarea, [role="button"], [onclick], [tabindex]';
            const interactable = Array.from(document.querySelectorAll(sel))
                .filter(el => {
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                });

            interactable.forEach((el, idx) => {
                if (idx >= 50) return;  // 최대 50개
                const rect = el.getBoundingClientRect();
                const overlay = document.createElement('div');
                overlay.className = 'rpa-overlay';
                overlay.style.cssText = `
                    position: fixed;
                    left: ${rect.left - 2}px;
                    top: ${rect.top - 2}px;
                    width: ${rect.width + 4}px;
                    height: ${rect.height + 4}px;
                    border: 2px solid red;
                    z-index: 99999;
                    pointer-events: none;
                `;
                const label = document.createElement('span');
                label.style.cssText = `
                    position: absolute;
                    top: -12px; left: -2px;
                    background: red; color: white;
                    font-size: 10px; padding: 0 3px;
                    font-weight: bold;
                `;
                label.textContent = idx.toString();
                overlay.appendChild(label);
                document.body.appendChild(overlay);
            });
        }
        """
        try:
            await page.evaluate(overlay_js, elements or [])
            await page.wait_for_timeout(500)
        except Exception as e:
            _logger.warning(f"오버레이 실패: {e}")

    # 스크린샷 캡처
    try:
        await page.screenshot(path=screenshot_path, full_page=False)
        _logger.info(f"스크린샷 저장: {screenshot_path}")
    except Exception as e:
        _logger.error(f"스크린샷 실패: {e}")
        return ""

    # 오버레이 제거
    try:
        await page.evaluate(
            "() => document.querySelectorAll('.rpa-overlay').forEach(el => el.remove())"
        )
    except Exception:
        pass

    return screenshot_path


async def vision_analyze(page, goal: str, dom: dict) -> list:
    """
    비전 분석: 스크린샷을 찍고, 비전 모델이 있으면 분석하여 힌트 반환.
    비전 모델이 없으면 텍스트 없는 요소 목록만 반환.

    Returns: 추가 힌트가 포함된 요소 리스트
    """
    vision_model = _check_vision_model()

    # 텍스트 힌트 없는 요소 필터링
    unknown_elements = []
    for b in dom.get("buttons", []):
        if not any([b.get("text"), b.get("ariaLabel"), b.get("title")]):
            unknown_elements.append(b)

    if not unknown_elements:
        _logger.info("텍스트 없는 요소 없음 → Vision 불필요")
        return []

    # 스크린샷 캡처
    screenshot_path = await capture_annotated_screenshot(page, unknown_elements)
    if not screenshot_path:
        return []

    # 비전 모델 분석
    if vision_model:
        try:
            descriptions = await _call_vision_model(
                vision_model, screenshot_path, goal, unknown_elements)
            for el, desc in zip(unknown_elements, descriptions):
                el["visual_description"] = desc
            _logger.info(f"비전 분석 완료: {len(descriptions)}개 요소")
            return unknown_elements
        except Exception as e:
            _logger.error(f"비전 모델 호출 실패: {e}")

    # 비전 모델 없으면 스크린샷 경로만 기록
    _logger.info(f"비전 모델 없음. 스크린샷: {screenshot_path}")
    return []


async def _call_vision_model(model_name: str, image_path: str,
                              goal: str, elements: list) -> list:
    """Ollama 비전 모델 호출"""
    import requests

    with open(image_path, "rb") as f:
        image_b64 = base64.b64encode(f.read()).decode()

    prompt = f"""이 웹 페이지 스크린샷에서 빨간 박스로 표시된 요소들을 설명해주세요.
각 번호의 UI 요소가 무엇인지 간단히 설명해주세요.
목표: {goal}

번호별로 한 줄씩 설명해주세요:"""

    payload = {
        "model": model_name,
        "prompt": prompt,
        "images": [image_b64],
        "stream": False
    }

    resp = requests.post(
        "http://localhost:11434/api/generate",
        json=payload, timeout=60
    )
    response_text = resp.json().get("response", "")

    # 간단한 파싱: 줄 단위로 설명 추출
    descriptions = []
    for line in response_text.strip().split("\n"):
        line = line.strip()
        if line:
            descriptions.append(line)

    # 요소 수에 맞춰 패딩
    while len(descriptions) < len(elements):
        descriptions.append("식별 불가")

    return descriptions[:len(elements)]


async def capture_error_screenshot(page, error_context: str = "") -> str:
    """에러 발생 시 스크린샷 캡처 (디버깅용)"""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    screenshot_path = os.path.join(SCREENSHOT_DIR, f"error_{ts}.png")
    try:
        await page.screenshot(path=screenshot_path, full_page=False)
        _logger.info(f"에러 스크린샷: {screenshot_path} ({error_context})")
        return screenshot_path
    except Exception as e:
        _logger.error(f"에러 스크린샷 실패: {e}")
        return ""
