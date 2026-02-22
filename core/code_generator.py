import asyncio
import re
import json
import os
import time
import logging
from datetime import datetime
from core.dom_reader import AgentBrowser
from core.llm_client import call_llm
from core.experience_db import get_experience, save_experience, invalidate_experience
from core.state_validator import validate_after_action, validate_login_success, validate_final_state
from core.human_loop import detect_human_required, request_human_intervention
from core.vision_agent import vision_analyze, capture_error_screenshot


# ─── 파일 기반 디버그 로거 (반응형 루프 디버깅용) ────────────────
_LOG_DIR = os.path.join(os.path.dirname(__file__), '..', 'logs')
os.makedirs(_LOG_DIR, exist_ok=True)

_agent_logger = logging.getLogger("agent_loop")
_agent_logger.setLevel(logging.DEBUG)
_log_handler = logging.FileHandler(
    os.path.join(_LOG_DIR, "agent_loop.log"), encoding="utf-8")
_log_handler.setFormatter(logging.Formatter(
    "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
_agent_logger.addHandler(_log_handler)


# ─── 코드 템플릿 v3 ────────────────────────────────────────────
# v3 개선: SSL무시(폐쇄망), 개별에러처리, 진행상황출력, stealth, 입력전clear,
#          dialog핸들러, 한국 로케일, 팝업 닫기, 에러스크린샷 타임스탬프
CODE_TEMPLATE = '''import os
import json
import time
from datetime import datetime
from playwright.sync_api import sync_playwright

# stealth (설치된 경우만 적용)
try:
    from playwright_stealth import Stealth
    _stealth = Stealth()
except ImportError:
    _stealth = None


def find_frame(page, selector, timeout=15000):
    """iframe 포함 모든 프레임에서 셀렉터 검색 (프레임 분리 자동 복구)"""
    if not selector or not selector.strip():
        return page
    deadline = time.time() + timeout / 1000
    while True:
        for frame in page.frames:
            try:
                el = frame.query_selector(selector)
                if el and el.is_visible():
                    return frame
            except Exception as _fe:
                _es = str(_fe).lower()
                if "frame was detached" in _es or "context was destroyed" in _es:
                    page.wait_for_timeout(500)
                    break  # 프레임 목록 재조회
                continue
        if time.time() >= deadline:
            break
        page.wait_for_timeout(1000)
    raise Exception(f"셀렉터 '{{selector}}'를 찾을 수 없습니다 (timeout={{timeout}}ms)")


def safe_fill(page, selector, value, timeout=15000):
    """입력 필드 클리어 → fill 시도 → 실패시 keyboard.type fallback"""
    _f = find_frame(page, selector, timeout=timeout)
    # 기존 값 클리어 (triple-click으로 전체 선택 후 삭제)
    try:
        _f.click(selector, click_count=3, timeout=3000)
        page.keyboard.press("Backspace")
        page.wait_for_timeout(200)
    except:
        pass
    # fill 시도
    try:
        _f.fill(selector, value, timeout=5000)
    except Exception:
        _f.click(selector)
        page.wait_for_timeout(300)
        page.keyboard.type(value, delay=50)
    page.wait_for_timeout(300)  # 입력 안정화 대기 (#73)


def dismiss_popups(page):
    """한국 사이트 공통 팝업/오버레이/쿠키동의 닫기"""
    selectors = [
        "button:has-text('닫기')", "a:has-text('닫기')",
        "button:has-text('확인')", "button:has-text('동의')",
        "button:has-text('모두 동의')", "button:has-text('전체 동의')",
        "button:has-text('Accept')", "button:has-text('Allow')",
        ".btn_close", ".btn-close", "[class*=popup_close]",
        ".layer_popup .close", "img[alt='닫기']",
        ".ico_close", ".icon_close",
        "[class*=cookie] button", "[class*=consent] button",
        "[class*=privacy] button",
    ]
    for sel in selectors:
        try:
            els = page.locator(sel).all()
            for el in els:
                if el.is_visible():
                    el.click(timeout=2000)
                    page.wait_for_timeout(300)
        except:
            continue


def _log(step_msg):
    """진행 상황 콘솔 출력"""
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{{ts}}] {{step_msg}}", flush=True)


def run():
    result = {{"status": "success", "steps": [], "errors": []}}

    site_id = os.getenv("SITE_ID")
    site_pw = os.getenv("SITE_PW")
    if not site_id or not site_pw:
        result["status"] = "failed"
        result["errors"].append("SITE_ID 또는 SITE_PW 환경변수가 설정되지 않았습니다.")
        print(result)
        return result

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--lang=ko-KR", "--ignore-certificate-errors",
                   "--disable-popup-blocking"]
        )
        context = browser.new_context(
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            viewport={{"width": 1280, "height": 800}},
            ignore_https_errors=True,
            bypass_csp=True,            # CSP가 주입 스크립트 차단 방지 (#65)
            service_workers="block",     # SW 캐시로 인한 stale DOM 방지 (#66)
            accept_downloads=True,       # 다운로드 트리거 시 멈춤 방지 (#67)
        )
        context.set_default_timeout(15000)
        page = context.new_page()

        # stealth 적용 (봇 탐지 우회)
        if _stealth:
            _stealth.apply_stealth_sync(page)

        # JS alert/confirm 자동 수락 (페이지 멈춤 방지)
        page.on("dialog", lambda d: d.accept())

        # CSS 애니메이션 제거 → 클릭 안정성 향상 (#44)
        page.add_style_tag(content=(
            "*, *::before, *::after {{"
            "  animation-duration: 0s !important;"
            "  transition-duration: 0s !important;"
            "}}"
        ))

        # window.print 억제 → OS 인쇄 대화상자 차단 (#46)
        page.add_init_script("window.print = () => {{}};")

        try:
            _log("페이지 이동 중: {url}")
            page.goto("{url}", timeout=30000)
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_timeout(2000)
            dismiss_popups(page)
            result["steps"].append("페이지 이동")
            _log("페이지 이동 완료")

{actions}

        except Exception as e:
            result["status"] = "failed"
            result["errors"].append(str(e))
            _log(f"치명적 오류: {{e}}")
            try:
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                page.screenshot(path=f"rpa_error_{{ts}}.png")
                _log(f"에러 스크린샷: rpa_error_{{ts}}.png")
            except:
                pass

        finally:
            page.wait_for_timeout(5000)
            context.close()
            browser.close()

    print(json.dumps(result, ensure_ascii=False))
    return result

run()
'''

# ─── LLM 시스템 프롬프트 (JSON 전용) ──────────────────────────
ACTION_SYSTEM_PROMPT = """당신은 웹 자동화 액션 분석가입니다.
DOM 요소를 보고 필요한 액션을 JSON 배열로만 반환하세요.

규칙:
1. JSON 배열만 출력 (설명, 마크다운, 코드 금지)
2. action 타입: fill, type, click, click_text, select, wait, enter, hover, check, upload, download
3. readonly 필드는 반드시 type 액션 사용
4. visible=false 요소 사용 금지
5. selector는 DOM의 실제 id만 사용 (#id 형식)
6. 로그인: os.getenv(\\"SITE_ID\\"), os.getenv(\\"SITE_PW\\")
7. id가 없는 버튼/링크는 click_text 액션으로 value에 텍스트 사용
8. goto/navigate 액션 절대 사용 금지 (페이지 이동은 이미 처리됨)
9. 로그인 제출 버튼 id를 모르면 enter 사용 (click_text 금지)
10. 모든 액션에 4개 필드 필수: action, selector, value, comment
11. 링크 클릭도 click 또는 click_text 사용 (id가 있으면 click, 없으면 click_text)
12. 체크박스는 check 액션 사용, 드롭다운 메뉴는 hover 액션 사용

출력 형식:
[{{"action": "fill", "selector": "#id", "value": "os.getenv(\\"SITE_ID\\")", "comment": "설명"}}]"""


# ─── 인덴트 ───────────────────────────────────────────────────
I = "            "  # 12칸 인덴트 (try 블록 안)


# ─── 액션 → 코드 변환 ─────────────────────────────────────────
# 모든 셀렉터 기반 액션에 wait_for_selector를 넣어서
# 페이지 로딩이 끝나기 전에 클릭/입력을 시도하는 문제를 방지
WAIT_TIMEOUT = 15000  # 요소 대기 최대 15초


def _escape_selector(s: str) -> str:
    """CSS 셀렉터 이스케이프: #log.login → [id="log.login"] (#30)"""
    if not s:
        return s
    # #id 형식인데 id에 . : [ ] 등 특수문자가 있으면 attribute selector로 변환
    if s.startswith("#") and not s.startswith("#:"):
        raw_id = s[1:]
        if any(ch in raw_id for ch in ".:[]+~>"):
            return f'[id="{raw_id}"]'
    return s


def _q(s: str) -> str:
    """문자열을 Python 따옴표 안전하게 이스케이프 (#64)"""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _action_to_code(action: dict) -> str:
    """단일 JSON 액션 → Python 코드 라인 (v4: 따옴표이스케이프, 개별에러처리)"""
    t = action.get("action", "")
    s = _escape_selector(action.get("selector", ""))
    v = action.get("value", "")
    c = action.get("comment", "")

    # value가 int/float면 str로 변환 (#32)
    if not isinstance(v, str):
        v = str(v) if v is not None else ""

    # 환경변수 → 로컬 변수 치환
    is_var = False  # True이면 Python 변수명 (따옴표 불필요)
    if 'os.getenv("SITE_ID")' in v:
        v = v.replace('os.getenv("SITE_ID")', "site_id")
        is_var = True
    if 'os.getenv("SITE_PW")' in v:
        v = v.replace('os.getenv("SITE_PW")', "site_pw")
        is_var = True

    # 따옴표 안전 버전 (생성 코드 문자열 리터럴 내 사용)
    sq = _q(s)  # selector quoted
    vq = _q(v)  # value quoted
    cq = _q(c)  # comment quoted

    # fill/type에서 사용할 값 표현 (변수면 그대로, 리터럴이면 따옴표)
    v_expr = v if is_var else f'"{vq}"'

    L = []
    if c:
        L.append(f"{I}# {c}")
    L.append(f'{I}_log("{cq or t}")')

    if t == "fill":
        # safe_fill: fill 시도 → 실패 시 keyboard.type fallback (readonly 대응)
        L.append(f'{I}safe_fill(page, "{sq}", {v_expr}, timeout={WAIT_TIMEOUT})')

    elif t == "type":
        # readonly/hidden 필드: 프레임 검색 (숨김 허용) → JS 포커스 fallback → 키보드 입력
        if not s.strip():  # 빈 셀렉터 가드 (#37)
            L.append(f'{I}pass  # type: 빈 셀렉터 → 건너뜀')
            L.append(f'{I}result["steps"].append("{cq or t}")')
            return "\n".join(L)
        # 프레임 검색 (숨겨진 요소도 허용 - find_frame은 visibility 필요하므로 직접 검색)
        L.append(f'{I}_f = page')
        L.append(f'{I}for _frame in page.frames:')
        L.append(f'{I}    try:')
        L.append(f'{I}        if _frame.query_selector("{sq}"):')
        L.append(f'{I}            _f = _frame')
        L.append(f'{I}            break')
        L.append(f'{I}    except:')
        L.append(f'{I}        continue')
        # 기존 값 클리어
        L.append(f'{I}try:')
        L.append(f'{I}    _f.click("{sq}", click_count=3, timeout=3000)')
        L.append(f'{I}    page.keyboard.press("Backspace")')
        L.append(f'{I}    page.wait_for_timeout(200)')
        L.append(f'{I}except:')
        L.append(f'{I}    pass')
        # 클릭 시도 → 실패(not visible) 시 JS로 강제 표시+포커스
        L.append(f'{I}try:')
        L.append(f'{I}    _f.click("{sq}", timeout=3000)')
        L.append(f'{I}except:')
        L.append(f"""{I}    _js = 'el => {{ el.style.display="block"; el.style.visibility="visible"; el.focus(); }}'""")
        L.append(f'{I}    _f.locator("{sq}").first.evaluate(_js)')
        L.append(f'{I}page.wait_for_timeout(300)')
        L.append(f'{I}page.keyboard.type({v_expr}, delay=50)')

    elif t == "click":
        # scroll_into_view + 클릭 (화면 밖 요소 대응, 명시적 timeout #69)
        L.append(f'{I}_f = find_frame(page, "{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}try:')
        L.append(f'{I}    _f.locator("{sq}").first.scroll_into_view_if_needed(timeout=3000)')
        L.append(f'{I}except:')
        L.append(f'{I}    pass')
        L.append(f'{I}_f.click("{sq}", timeout={WAIT_TIMEOUT})')

    elif t == "click_text":
        # 텍스트 기반 클릭: 5가지 방법 순차 시도 (모든 프레임)
        # CSS :has-text() 내 사용: 작은따옴표+큰따옴표 모두 이스케이프 (#76)
        v_safe = v.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
        L.append(f'{I}_clicked = False')
        L.append(f'{I}# 방법1: get_by_text (텍스트 노드)')
        L.append(f'{I}for _frame in page.frames:')
        L.append(f'{I}    try:')
        L.append(f'{I}        _el = _frame.get_by_text("{vq}", exact=False).first')
        L.append(f'{I}        _el.wait_for(state="visible", timeout=5000)')
        L.append(f'{I}        _el.click()')
        L.append(f'{I}        _clicked = True')
        L.append(f'{I}        break')
        L.append(f'{I}    except:')
        L.append(f'{I}        continue')
        L.append(f'{I}# 방법2: get_by_role (버튼/링크/탭/메뉴아이템)')
        L.append(f'{I}if not _clicked:')
        L.append(f'{I}    for _frame in page.frames:')
        L.append(f'{I}        for _role in ["button", "link", "menuitem", "tab"]:')
        L.append(f'{I}            try:')
        L.append(f'{I}                _el = _frame.get_by_role(_role, name="{vq}").first')
        L.append(f'{I}                _el.wait_for(state="visible", timeout=3000)')
        L.append(f'{I}                _el.click()')
        L.append(f'{I}                _clicked = True')
        L.append(f'{I}                break')
        L.append(f'{I}            except:')
        L.append(f'{I}                continue')
        L.append(f'{I}        if _clicked:')
        L.append(f'{I}            break')
        L.append(f'{I}# 방법3: CSS :has-text() (버튼/링크/role=button/tab)')
        L.append(f'{I}if not _clicked:')
        L.append(f'{I}    for _frame in page.frames:')
        L.append(f'{I}        try:')
        L.append(f"{I}            _el = _frame.locator(\"button:has-text('{v_safe}'), a:has-text('{v_safe}'), [role=button]:has-text('{v_safe}'), [role=tab]:has-text('{v_safe}')\").first")
        L.append(f'{I}            _el.wait_for(state="visible", timeout=3000)')
        L.append(f'{I}            _el.click()')
        L.append(f'{I}            _clicked = True')
        L.append(f'{I}            break')
        L.append(f'{I}        except:')
        L.append(f'{I}            continue')
        L.append(f'{I}# 방법4: JavaScript evaluate click')
        L.append(f'{I}if not _clicked:')
        L.append(f'{I}    for _frame in page.frames:')
        L.append(f'{I}        try:')
        L.append(f'{I}            _el = _frame.get_by_text("{vq}", exact=False).first')
        L.append(f'{I}            _el.evaluate("el => el.click()")')
        L.append(f'{I}            _clicked = True')
        L.append(f'{I}            break')
        L.append(f'{I}        except:')
        L.append(f'{I}            continue')
        L.append(f'{I}# 방법5: force click (오버레이 우회)')
        L.append(f'{I}if not _clicked:')
        L.append(f'{I}    for _frame in page.frames:')
        L.append(f'{I}        try:')
        L.append(f'{I}            _el = _frame.get_by_text("{vq}", exact=False).first')
        L.append(f'{I}            _el.click(force=True)')
        L.append(f'{I}            _clicked = True')
        L.append(f'{I}            break')
        L.append(f'{I}        except:')
        L.append(f'{I}            continue')
        L.append(f'{I}if not _clicked:')
        L.append(f"{I}    raise Exception(\"'{v_safe}' 텍스트를 찾을 수 없습니다\")")
        L.append(f'{I}page.wait_for_timeout(2000)')

    elif t == "enter":
        L.append(f'{I}page.keyboard.press("Enter")')

    elif t == "hover":
        # 메뉴 호버 → 서브메뉴 노출 (명시적 timeout #69)
        L.append(f'{I}_f = find_frame(page, "{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}_f.hover("{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}page.wait_for_timeout(1000)')

    elif t == "check":
        # 체크박스 체크 (명시적 timeout #69)
        L.append(f'{I}_f = find_frame(page, "{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}_f.locator("{sq}").first.check(timeout={WAIT_TIMEOUT})')

    elif t == "uncheck":
        # 체크박스 해제 (명시적 timeout #69)
        L.append(f'{I}_f = find_frame(page, "{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}_f.locator("{sq}").first.uncheck(timeout={WAIT_TIMEOUT})')

    elif t == "select":
        # 네이티브 select: value 우선, 실패 시 label로 재시도 (#61, #71 빈 셀렉터 가드)
        if not s.strip():
            L.append(f'{I}pass  # select: 빈 셀렉터 → 건너뜀')
            L.append(f'{I}result["steps"].append("{cq or t}")')
            return "\n".join(L)
        L.append(f'{I}_f = find_frame(page, "{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}try:')
        L.append(f'{I}    _f.select_option("{sq}", value="{vq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}except:')
        L.append(f'{I}    _f.select_option("{sq}", label="{vq}", timeout={WAIT_TIMEOUT})')

    elif t == "select_custom":
        # 커스텀 드롭다운: 트리거 클릭 → 옵션 텍스트 클릭
        L.append(f'{I}# 커스텀 드롭다운: 트리거 클릭 후 옵션 선택')
        L.append(f'{I}_f = find_frame(page, "{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}_f.click("{sq}")')
        L.append(f'{I}page.wait_for_timeout(500)')
        v_safe = v.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
        L.append(f"{I}page.locator(\"[data-value='{v_safe}'], li:has-text('{v_safe}'), button:has-text('{v_safe}')\").first.click()")

    elif t == "wait":
        # int 강제 변환 + 범위 제한 (#68)
        try:
            _wv = max(100, min(int(float(str(v))), 60000))
        except (ValueError, TypeError):
            _wv = 2000
        L.append(f'{I}page.wait_for_timeout({_wv})')

    elif t == "screenshot":
        L.append(f'{I}page.screenshot(path="{vq or "screenshot.png"}")')

    elif t == "goto":
        # SSL 에러 대비 재시도
        L.append(f'{I}try:')
        L.append(f'{I}    page.goto("{vq}", timeout=30000)')
        L.append(f'{I}except Exception as _e:')
        L.append(f'{I}    _log(f"goto 실패, 재시도: {{_e}}")')
        L.append(f'{I}    page.wait_for_timeout(2000)')
        L.append(f'{I}    page.goto("{vq}", timeout=30000)')
        L.append(f'{I}page.wait_for_load_state("domcontentloaded")')
        L.append(f'{I}dismiss_popups(page)')

    elif t == "page_transition":
        # networkidle 대신 domcontentloaded + 고정 대기
        L.append(f'{I}page.wait_for_timeout(3000)')
        L.append(f'{I}try:')
        L.append(f'{I}    page.wait_for_load_state("domcontentloaded", timeout=10000)')
        L.append(f'{I}except:')
        L.append(f'{I}    page.wait_for_timeout(3000)')
        L.append(f'{I}dismiss_popups(page)')

    elif t == "upload":
        # 파일 업로드: input[type=file] 직접 → FileChooser fallback (#74)
        L.append(f'{I}try:')
        L.append(f'{I}    page.locator("input[type=\'file\']").set_input_files("{vq}")')
        L.append(f'{I}except:')
        L.append(f'{I}    with page.expect_file_chooser() as _fc_info:')
        L.append(f'{I}        _f = find_frame(page, "{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}        _f.click("{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}    _fc_info.value.set_files("{vq}")')

    elif t == "download":
        # 파일 다운로드: 클릭 → 다운로드 대기 → 저장 (#75)
        L.append(f'{I}_f = find_frame(page, "{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}with page.expect_download() as _dl_info:')
        L.append(f'{I}    _f.click("{sq}", timeout={WAIT_TIMEOUT})')
        L.append(f'{I}_dl = _dl_info.value')
        L.append(f'{I}_dl.save_as(f"downloads/{{_dl.suggested_filename}}")')
        L.append(f'{I}_log(f"다운로드: {{_dl.suggested_filename}}")')

    elif t == "dismiss_popups":
        L.append(f'{I}dismiss_popups(page)')

    else:
        L.append(f'{I}# 알 수 없는 액션: {t}')

    L.append(f'{I}result["steps"].append("{cq or t}")')

    # ── 개별 액션 try/except 래핑 (#27) ──
    # wait, page_transition, dismiss_popups는 래핑 불필요
    if t not in ("wait", "page_transition", "dismiss_popups", "enter", "screenshot"):
        wrapped = []
        wrapped.append(f"{I}try:")
        for line in L:
            if line.strip():
                wrapped.append(f"    {line}")
            else:
                wrapped.append(line)
        wrapped.append(f'{I}except Exception as _e:')
        wrapped.append(f'{I}    _log(f"액션 실패 (계속 진행): {cq or t} → {{_e}}")')
        wrapped.append(f'{I}    result["errors"].append(f"{cq or t}: {{_e}}")')
        wrapped.append(f'{I}    try:')
        wrapped.append(f'{I}        ts = datetime.now().strftime("%Y%m%d_%H%M%S")')
        wrapped.append(f'{I}        page.screenshot(path=f"rpa_error_{{ts}}.png")')
        wrapped.append(f'{I}    except:')
        wrapped.append(f'{I}        pass')
        return "\n".join(wrapped)

    return "\n".join(L)


# ─── LLM 응답 파싱 (3단계 복구) ───────────────────────────────
def parse_actions_from_llm(response: str) -> list:
    """LLM 응답 → JSON 액션 리스트 (v3: 마크다운 제거, value 캡처 강화)"""
    # 0차: 마크다운 코드블록 제거 (#31)
    cleaned = re.sub(r'```(?:json|JSON)?\s*', '', response)
    cleaned = re.sub(r'```\s*', '', cleaned)
    # trailing comma 제거 (#70): LLM이 ,] 또는 ,} 생성하는 버그 대응
    cleaned = re.sub(r',(\s*[\]}])', r'\1', cleaned)

    json_match = re.search(r'\[.*\]', cleaned, re.DOTALL)
    if json_match:
        raw = json_match.group()
        # 1차: 정상 파싱
        try:
            actions = json.loads(raw)
            if isinstance(actions, list) and actions:
                return actions
        except json.JSONDecodeError:
            pass
        # 2차: os.getenv 따옴표 문제 수정 (따옴표 없이 쓴 경우 + 따옴표 안에 쓴 경우)
        fixed = raw
        # 패턴1: "value": os.getenv("SITE_ID") → "value": "os.getenv(\"SITE_ID\")"
        fixed = re.sub(
            r'"value"\s*:\s*os\.getenv\("([^"]+)"\)',
            lambda m: f'"value": "os.getenv(\\"{m.group(1)}\\")"',
            fixed)
        # 패턴2: "value": "os.getenv("SITE_ID")" → 이중 따옴표 수정
        fixed = re.sub(
            r'"value"\s*:\s*"os\.getenv\("([^"]+)"\)"',
            lambda m: f'"value": "os.getenv(\\"{m.group(1)}\\")"',
            fixed)
        # trailing comma 재적용
        fixed = re.sub(r',(\s*[\]}])', r'\1', fixed)
        try:
            actions = json.loads(fixed)
            if isinstance(actions, list) and actions:
                return actions
        except json.JSONDecodeError:
            pass

    # 3차: 정규식 추출 (#38: value 필드도 캡처)
    actions = []
    for m in re.finditer(
        r'"action"\s*:\s*"(\w+)".*?"selector"\s*:\s*"([^"]*)"'
        r'.*?"value"\s*:\s*"([^"]*)".*?"comment"\s*:\s*"([^"]*)"',
        cleaned
    ):
        act, sel, val, cmt = m.group(1), m.group(2), m.group(3), m.group(4)
        actions.append({"action": act, "selector": sel, "value": val, "comment": cmt})

    # value 패턴 없이 action/selector/comment만 있는 경우 fallback
    if not actions:
        for m in re.finditer(
            r'"action"\s*:\s*"(\w+)".*?"selector"\s*:\s*"([^"]*)".*?"comment"\s*:\s*"([^"]*)"',
            cleaned
        ):
            act, sel, cmt = m.group(1), m.group(2), m.group(3)
            val = ""
            if "아이디" in cmt or "id" in cmt.lower():
                val = 'os.getenv("SITE_ID")'
            elif "비밀번호" in cmt or "패스워드" in cmt or "password" in cmt.lower():
                val = 'os.getenv("SITE_PW")'
            actions.append({"action": act, "selector": sel, "value": val, "comment": cmt})
    return actions


# ─── DOM → LLM 프롬프트 빌더 ──────────────────────────────────
def _build_llm_prompt(goal: str, dom: dict) -> str:
    """DOM 정보로 LLM 프롬프트 생성 (v2: 링크, 체크박스, 커스텀셀렉트 포함)"""
    compact = {
        "inputs": [
            {"id": i["id"], "name": i["name"], "type": i["type"],
             "placeholder": i.get("placeholder", ""),
             "readonly": i.get("readonly", False), "visible": i.get("visible", True)}
            for i in dom.get("inputs", []) if i.get("id") or i.get("name")
        ],
        "buttons": [
            {"id": b["id"], "text": b.get("text", ""), "type": b.get("type", "")}
            for b in dom.get("buttons", []) if b.get("id") or b.get("text")
        ],
        "links": [
            {"text": l.get("text", ""), "id": l.get("id", "")}
            for l in dom.get("links", [])[:20]  # 상위 20개만
            if l.get("text")
        ],
        "checkboxes": [
            {"id": c["id"], "label": c.get("label", ""), "checked": c.get("checked", False)}
            for c in dom.get("checkboxes", []) if c.get("id")
        ],
        "forms": dom.get("forms", [])
    }

    input_ids = [f"#{i['id']}" for i in compact["inputs"]
                 if i.get("id") and i.get("visible", True)]
    readonly_ids = [i["id"] for i in compact["inputs"]
                    if i.get("readonly") and i.get("visible", True)]
    btn_sels = []
    for b in compact["buttons"]:
        if b.get("id"):
            btn_sels.append(f"#{b['id']}")
        elif b.get("text"):
            btn_sels.append(f"text={b['text']}")

    link_sels = []
    for l in compact["links"]:
        if l.get("id"):
            link_sels.append(f"#{l['id']}({l['text']})")
        elif l.get("text"):
            link_sels.append(f"text={l['text']}")

    return f"""목표: {goal}

DOM 요소:
{json.dumps(compact, ensure_ascii=False)}

사용 가능한 input: {input_ids}
사용 가능한 button: {btn_sels}
사용 가능한 link: {link_sels[:15]}
readonly 필드: {readonly_ids or "없음"}

규칙:
- selector는 위 DOM의 실제 id/text만 사용 (예시 id 복사 금지!)
- 로그인 정보: os.getenv("SITE_ID"), os.getenv("SITE_PW")
- action 타입: fill(일반입력), type(readonly입력), click(id로 클릭), click_text(텍스트로 클릭), enter(Enter키 제출), hover(마우스올려놓기), check(체크박스)
- 링크/버튼 클릭: id가 있으면 click + selector="#id", 없으면 click_text + value에 텍스트
- 로그인/제출 버튼 id를 모르면 반드시 enter 사용
- goto/navigate 액션 절대 사용 금지 (페이지 이동은 이미 처리됨)
- 모든 필드(action, selector, value, comment) 빠짐없이 포함

JSON 배열만 반환:
[
  {{"action": "fill", "selector": "#실제id", "value": "os.getenv(\\"SITE_ID\\")", "comment": "아이디 입력"}},
  {{"action": "fill", "selector": "#실제pw", "value": "os.getenv(\\"SITE_PW\\")", "comment": "비밀번호 입력"}},
  {{"action": "enter", "selector": "", "value": "", "comment": "로그인"}}
]
"""


# ─── 유효한 액션 타입 (v2: hover, check, select_custom, dismiss_popups 추가) ──
VALID_ACTIONS = {
    "fill", "type", "click", "click_text", "enter",
    "select", "select_custom", "wait", "screenshot",
    "goto", "page_transition", "hover", "check", "uncheck",
    "dismiss_popups", "upload", "download",
}

# ─── 액션 타입 오타 보정 맵 (v2: 확장) ──────────────────────
ACTION_TYPO_MAP = {
    "clik": "click", "clck": "click", "cllick": "click", "clcik": "click",
    "fil": "fill", "fll": "fill", "input": "fill", "write": "fill",
    "typ": "type", "tpe": "type", "keyboard_type": "type",
    "entr": "enter", "ente": "enter", "submit": "enter",
    "press_enter": "enter", "press": "enter", "return": "enter",
    "wai": "wait", "wat": "wait", "sleep": "wait", "delay": "wait",
    "click_txt": "click_text", "clicktext": "click_text",
    "clickText": "click_text", "text_click": "click_text",
    "click_by_text": "click_text",
    "navigate": "goto", "nav": "goto", "go": "goto", "open": "goto",
    "mouseover": "hover", "mouse_over": "hover",
    "tick": "check", "checkbox": "check",
    "dropdown": "select", "choose": "select",
    "custom_select": "select_custom",
    "file_upload": "upload", "attach": "upload", "attachment": "upload",
    "file_download": "download", "save_file": "download",
}

# ─── 로그인 관련 키워드 (v2: 한국어 확장) ──────────────────
LOGIN_KEYWORDS = {
    "로그인", "login", "sign in", "signin", "sign_in", "log in",
    "로그 인", "log_in", "ログイン",  # 일본어도 간혹
}


# ─── 액션 후처리 (LLM 생성 버그 종합 보정) ───────────────────
def _fix_actions(actions: list) -> list:
    """
    LLM이 생성한 JSON 액션의 모든 알려진 버그를 자동 보정.

    ── 0단계: 개별 액션 정규화 ──
      - None/누락 필드 → 기본값
      - 액션 타입 오타 보정
      - selector에 # 접두사 누락 → 추가
      - click_text의 value/selector 뒤바뀜 → swap
      - wait value → int 변환 + 범위 제한

    ── 1단계: 불필요 액션 제거 ──
      - goto/navigate 제거 (템플릿이 이미 URL 이동 처리)
      - 빈 selector의 fill/type 제거
      - 빈 value의 fill/type 제거 (환경변수 제외)
      - 알 수 없는 action 타입 제거

    ── 2단계: 액션 보정 ──
      - input 셀렉터를 click → enter
      - click에 빈 selector → enter
      - click_text에 빈 value → enter
      - click_text에 로그인 관련 텍스트 → enter

    ── 3단계: 시퀀스 보정 ──
      - 연속 동일 액션 중복 제거
      - 중복 enter 제거 (최대 1개)
    """
    if not actions:
        return actions

    # ═══ 0단계: 개별 액션 정규화 ═══
    for a in actions:
        # 필드 기본값 보장
        a.setdefault("action", "")
        a.setdefault("selector", "")
        a.setdefault("value", "")
        a.setdefault("comment", "")

        # None 방지 + int/float → str 변환 (#32)
        for key in ("action", "selector", "value", "comment"):
            if a[key] is None:
                a[key] = ""
            elif key != "value" and not isinstance(a[key], str):
                a[key] = str(a[key])
        # value는 wait 제외하고 str 보장
        if a.get("action") != "wait" and not isinstance(a.get("value"), str):
            a["value"] = str(a["value"]) if a["value"] is not None else ""

        # 액션 타입 오타 보정
        act = str(a["action"]).strip().lower()
        a["action"] = ACTION_TYPO_MAP.get(act, act)

        # selector 정규화: 순수 id 문자열이면 # 추가
        sel = str(a.get("selector", "")).strip()
        if sel and not sel.startswith(("#", ".", "[", "text=", "/")):
            # 'id', 'password' 같은 순수 문자열 → #id, #password
            if sel.replace("_", "").replace("-", "").isalnum():
                a["selector"] = f"#{sel}"

        # click_text: value가 비고 selector에 텍스트가 있으면 swap
        if a["action"] == "click_text":
            val = str(a.get("value", "")).strip()
            sel = str(a.get("selector", "")).strip()
            if not val and sel:
                # selector에 들어간 텍스트를 value로 이동
                if sel.startswith("text="):
                    a["value"] = sel[5:]
                elif not sel.startswith("#"):
                    a["value"] = sel
                a["selector"] = ""

        # wait value → int 변환 + 범위 제한 (100ms ~ 60초)
        if a["action"] == "wait":
            try:
                wv = int(float(str(a["value"])))
                a["value"] = max(100, min(wv, 60000))
            except (ValueError, TypeError):
                a["value"] = 2000

    # ═══ 1단계: 불필요 액션 제거 ═══
    filtered = []
    for a in actions:
        act = a.get("action", "")

        # goto: 초기 URL과 같은 goto는 제거 (템플릿이 이미 처리)
        # 로그인 페이지 등 다른 URL로의 goto는 유지
        if act == "goto":
            goto_url = (a.get("value") or "").strip()
            if not goto_url:
                continue
            # _fix_actions에서는 goto를 유지, build_code에서 초기 URL 비교
            pass  # goto 유지

        # 알 수 없는 액션 타입 제거
        if act not in VALID_ACTIONS:
            continue

        # fill/type에 selector 없으면 실행 불가 → 제거
        if act in ("fill", "type") and not a.get("selector", "").strip():
            continue

        # fill/type에 value 없으면 의미 없음 → 제거
        # (단, os.getenv 같은 환경변수 치환은 유지)
        if act in ("fill", "type"):
            val = str(a.get("value", "")).strip()
            if not val:
                continue

        # select에 selector나 value 없으면 제거
        if act == "select":
            if not a.get("selector", "").strip() or not a.get("value", "").strip():
                continue

        filtered.append(a)
    actions = filtered

    # ═══ 2단계: 액션 보정 ═══
    input_sels = {a["selector"] for a in actions
                  if a.get("action") in ("fill", "type") and a.get("selector")}

    for a in actions:
        act = a.get("action", "")

        # input 셀렉터를 click → enter (입력 필드를 클릭하는 건 의미 없음)
        if act == "click" and a.get("selector") in input_sels:
            a["action"] = "enter"
            a["selector"] = ""

        # click에 빈 selector → enter
        if act == "click" and not a.get("selector", "").strip():
            a["action"] = "enter"
            a["selector"] = ""

        # click_text에 빈 value → enter
        if act == "click_text" and not str(a.get("value", "")).strip():
            a["action"] = "enter"
            a["selector"] = ""

        # click_text에 로그인 관련 텍스트 → enter
        # (로그인 버튼 텍스트가 사이트마다 달라서 click_text보다 enter가 안전)
        if act == "click_text":
            val_lower = str(a.get("value", "")).strip().lower()
            if val_lower in LOGIN_KEYWORDS:
                a["action"] = "enter"
                a["selector"] = ""
                a["value"] = ""

    # ═══ 3단계: 시퀀스 보정 ═══
    # 연속 동일 액션 중복 제거
    deduped = []
    for a in actions:
        if deduped:
            prev = deduped[-1]
            if (prev.get("action") == a.get("action")
                    and prev.get("selector") == a.get("selector")
                    and str(prev.get("value")) == str(a.get("value"))):
                continue
        deduped.append(a)
    actions = deduped

    # 중복 enter 제거 (1개만 유지)
    enter_count = sum(1 for a in actions if a.get("action") == "enter")
    if enter_count > 1:
        seen_enter = False
        filtered = []
        for a in actions:
            if a.get("action") == "enter":
                if not seen_enter:
                    seen_enter = True
                    filtered.append(a)
            else:
                filtered.append(a)
        actions = filtered

    return actions


# ─── 최종 코드 생성 ───────────────────────────────────────────
def build_code(actions: list, url: str) -> str:
    """액션 리스트 → 완성된 Python 코드 (v3: URL sanitization + goto 중복 제거)"""
    actions = _fix_actions(actions)

    # 초기 URL과 동일한 goto 제거 (CODE_TEMPLATE이 이미 처리)
    # 로그인 페이지 등 다른 URL로의 goto는 유지
    from urllib.parse import urlparse
    initial_host = urlparse(url).netloc.lower().replace("www.", "")
    final_actions = []
    for a in actions:
        if a.get("action") == "goto":
            goto_url = (a.get("value") or "").strip()
            goto_host = urlparse(goto_url).netloc.lower().replace("www.", "")
            if goto_host == initial_host:
                # 초기 URL과 같은 호스트 → 중복 제거 (템플릿이 이미 이동함)
                print(f"[build_code] 초기 URL과 동일 호스트 goto 제거: {goto_url[:60]}")
                continue
            # 다른 호스트 (예: nid.naver.com) → 유지
            print(f"[build_code] 다른 호스트 goto 유지: {goto_url[:60]}")
        final_actions.append(a)
    actions = final_actions

    code_lines = [_action_to_code(a) for a in actions]
    # URL 특수문자 이스케이프 (#34): 따옴표, 백슬래시
    safe_url = url.replace("\\", "\\\\").replace('"', '\\"')
    return CODE_TEMPLATE.format(url=safe_url, actions="\n\n".join(code_lines))


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 에이전트 루프: 단계별 DOM 읽기 → LLM → 실행 → 다음 단계
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# ─── 단계 분리: LLM 기반 ──────────────────────────────────────
STEP_DECOMPOSE_PROMPT = """당신은 웹 자동화 작업 분석가입니다.
사용자의 자연어 요청을 순서대로 실행할 단계로 분리하세요.

규칙:
1. JSON 배열만 출력 (설명, 마크다운, 코드 금지)
2. 각 단계는 하나의 페이지 조작 단위
3. 로그인이 포함되면 반드시 첫 번째 단계로
4. 대기 시간이 있으면 wait 단계로 분리
5. 버튼/링크 클릭은 click 단계, target에 정확한 텍스트
6. 마우스를 올려서 메뉴를 열어야 하면 hover 단계 사용
7. 체크박스 선택은 check 단계, 드롭다운 선택은 select 단계

단계 타입:
- login: 로그인 (아이디/비밀번호 입력 + 제출)
- click: 특정 버튼/링크 클릭 (target 필수)
- fill: 입력 필드에 값 입력
- hover: 마우스 올려놓기 (메뉴 열기 등, target 필수)
- check: 체크박스 선택 (target 필수)
- select: 드롭다운 선택 (target=선택할 값)
- wait: 대기 (value에 밀리초, 예: 10000 = 10초)
- navigate: 다른 페이지로 이동

예시 입력: "로그인 이후, 앱인증 버튼 누르고 Push 요청 버튼 누르고 10초 대기하다가 START 버튼 눌러줘"
예시 출력:
[
  {"step": 1, "type": "login", "description": "로그인 수행"},
  {"step": 2, "type": "click", "target": "앱인증", "description": "앱인증 버튼 클릭"},
  {"step": 3, "type": "click", "target": "Push 요청", "description": "Push 요청 버튼 클릭"},
  {"step": 4, "type": "wait", "value": 10000, "description": "10초 대기"},
  {"step": 5, "type": "click", "target": "START", "description": "START 버튼 클릭"}
]"""


def _dedup_login_steps(steps: list) -> list:
    """
    LOGIN 단계가 있으면, 그 직후의 FILL(아이디/비밀번호)/CLICK(로그인) 중복을 제거.
    LLM이 login을 [LOGIN, FILL(id), FILL(pw), CLICK(로그인)]으로 분리하는 문제 방지.
    """
    has_login = any(s.get("type") == "login" for s in steps)
    if not has_login:
        return steps

    filtered = []
    login_seen = False
    for s in steps:
        stype = s.get("type", "")
        desc = s.get("description", "").lower()
        target = s.get("target", "").lower()

        if stype == "login":
            login_seen = True
            filtered.append(s)
            continue

        # LOGIN 직후의 아이디/비밀번호 FILL 또는 로그인 CLICK은 제거
        if login_seen and stype == "fill":
            if any(kw in desc for kw in ["아이디", "id", "비밀번호", "패스워드", "password"]):
                print(f"[Agent] 중복 단계 제거: {s.get('description')}")
                continue

        if login_seen and stype == "click":
            if any(kw in (desc + target) for kw in ["로그인", "login", "sign in", "signin"]):
                print(f"[Agent] 중복 단계 제거: {s.get('description')}")
                continue

        # 로그인 관련이 아닌 단계가 나오면 중복 제거 모드 종료
        login_seen = False
        filtered.append(s)

    # step 번호 재정렬
    for i, s in enumerate(filtered):
        s["step"] = i + 1

    return filtered


def _ensure_login_step(steps: list, goal: str) -> list:
    """
    목표에 로그인 키워드가 있는데 LOGIN 타입 단계가 없으면 강제 삽입.
    LLM이 로그인을 click/fill로 잘못 분해하는 문제 방지.
    """
    login_keywords = ["로그인", "login", "sign in", "signin", "log in"]
    goal_lower = goal.lower()
    needs_login = any(kw in goal_lower for kw in login_keywords)

    if not needs_login:
        return steps

    has_login_step = any(s.get("type") == "login" for s in steps)
    if has_login_step:
        return steps

    # LOGIN 단계 강제 삽입 (첫 번째로)
    print("[Agent] 로그인 키워드 감지 → LOGIN 단계 강제 삽입")

    # 기존 로그인 관련 click/fill 단계 제거 (LOGIN 핸들러가 처리)
    login_related_kw = [
        "로그인", "login", "아이디", "비밀번호", "패스워드", "password",
        "id 입력", "pw 입력", "sign in",
    ]
    filtered = []
    for s in steps:
        desc = (s.get("description", "") + s.get("target", "")).lower()
        stype = s.get("type", "")
        # 로그인 관련 fill/click은 제거 (LOGIN 핸들러가 통합 처리)
        if stype in ("fill", "click") and any(kw in desc for kw in login_related_kw):
            print(f"[Agent] 로그인 관련 단계 제거 (LOGIN으로 통합): {s.get('description')}")
            continue
        filtered.append(s)

    # LOGIN 단계를 맨 앞에 삽입
    login_step = {"step": 1, "type": "login", "description": "로그인 수행"}
    filtered.insert(0, login_step)

    # step 번호 재정렬
    for i, s in enumerate(filtered):
        s["step"] = i + 1

    return filtered


def decompose_steps(goal: str, post_steps: list = None) -> list:
    """
    자연어 → 단계 분리 (LLM 우선, fallback으로 post_steps 변환)
    """
    # 1차: LLM에 직접 요청
    try:
        print(f"[Agent] LLM 단계 분리 요청: {goal[:100]}")
        response = call_llm(f"작업: {goal}", system_prompt=STEP_DECOMPOSE_PROMPT)
        parsed = _parse_steps_json(response)
        if parsed and len(parsed) >= 1:
            # LOGIN + FILL 중복 제거
            parsed = _dedup_login_steps(parsed)
            # 로그인 키워드 있는데 LOGIN 단계 없으면 강제 삽입
            parsed = _ensure_login_step(parsed, goal)
            print(f"[Agent] LLM 단계 분리 성공: {len(parsed)}개 단계")
            return parsed
    except Exception as e:
        print(f"[Agent] LLM 단계 분리 실패: {e}")

    # 2차: post_steps가 있으면 변환 (fallback)
    if post_steps:
        print("[Agent] post_steps fallback 사용")
        steps = [{"step": 1, "type": "login", "description": "로그인 수행"}]
        step_num = 2
        for ps in post_steps:
            if ps.get("action") == "click_text":
                steps.append({
                    "step": step_num,
                    "type": "click",
                    "target": ps["text"],
                    "description": ps.get("comment", f"'{ps['text']}' 클릭")
                })
                step_num += 1
            elif ps.get("action") == "wait":
                steps.append({
                    "step": step_num,
                    "type": "wait",
                    "value": ps.get("value", 10000),
                    "description": ps.get("comment", "대기")
                })
                step_num += 1
        return steps

    # 3차: 최소 로그인만
    return [{"step": 1, "type": "login", "description": "로그인 수행"}]


def _parse_steps_json(response: str) -> list:
    """LLM 단계 분리 응답 → JSON 파싱 (v3: 마크다운 코드블록 제거)"""
    # 마크다운 코드블록 제거 (#60)
    cleaned = re.sub(r'```(?:json|JSON)?\s*', '', response)
    cleaned = re.sub(r'```\s*', '', cleaned)
    json_match = re.search(r'\[.*\]', cleaned, re.DOTALL)
    if json_match:
        try:
            steps = json.loads(cleaned[json_match.start():json_match.end()])
            if isinstance(steps, list) and steps:
                # 기본 필드 보정
                for i, s in enumerate(steps):
                    s.setdefault("step", i + 1)
                    s.setdefault("type", "click")
                    s.setdefault("description", "")
                return steps
        except json.JSONDecodeError:
            pass
    return []


def _build_login_from_dom(dom: dict) -> list:
    """
    DOM에서 아이디/비밀번호 필드를 직접 찾아 로그인 액션을 구성.
    LLM이 불완전한 액션을 생성해도 이 함수가 안전망 역할.

    v2 개선:
    - 한국 사이트 키워드 확장 (loginId, userId, usr_id, mem_id, mbr_id 등)
    - type=password 우선 탐지
    - submit 버튼 DOM 기반 탐지 (enter fallback 전 시도)
    - placeholder, aria-label도 참조
    """
    inputs = dom.get("inputs", [])
    actions = []
    id_field = None
    pw_field = None

    # 한국 사이트 특화 키워드 (소문자 비교)
    id_keywords = [
        "id", "user", "login", "email", "name", "account",
        "아이디", "usr", "mem", "mbr", "txtlogin", "loginid",
        "userid", "username",
    ]
    pw_keywords = [
        "pass", "pw", "password", "비밀번호", "패스워드",
        "pwd", "passwd", "passdm", "userpw", "loginpw",
    ]
    # 제외 키워드 (검색창 등 오탐 방지)
    exclude_id_keywords = ["search", "query", "keyword", "검색", "q"]

    for inp in inputs:
        if not inp.get("visible", True):
            continue
        if inp.get("disabled", False):
            continue
        field_id = (inp.get("id") or "").lower()
        field_name = (inp.get("name") or "").lower()
        field_type = (inp.get("type") or "").lower()
        placeholder = (inp.get("placeholder") or "").lower()
        aria_label = (inp.get("ariaLabel") or "").lower()
        combined = field_id + field_name + placeholder + aria_label

        # 비밀번호 필드 (type=password 최우선, 또는 id/name에 pw 키워드)
        if field_type == "password" or any(kw in combined for kw in pw_keywords):
            if not pw_field:
                # id가 있으면 id 사용, 없으면 name fallback (#33)
                if inp.get("id") or inp.get("name"):
                    pw_field = inp
                continue

        # 아이디 필드 (id/name에 id 키워드가 있어야 함)
        if any(kw in combined for kw in id_keywords):
            # 제외 키워드 체크 (검색창 등)
            if any(kw in combined for kw in exclude_id_keywords):
                continue
            if not id_field and (inp.get("id") or inp.get("name")):
                # 비밀번호 키워드가 아닌 경우만
                if not any(kw in combined for kw in pw_keywords):
                    # text/email/tel 타입만 아이디 필드로 인정
                    if field_type in ("text", "email", "tel", ""):
                        id_field = inp

    if not id_field and not pw_field:
        return []

    # 아이디 입력 (#33: id 없으면 name fallback)
    if id_field:
        if id_field.get("id"):
            sel = f"#{id_field['id']}"
        else:
            sel = f'[name="{id_field["name"]}"]'
        is_readonly = id_field.get("readonly", False)
        actions.append({
            "action": "type" if is_readonly else "fill",
            "selector": sel,
            "value": 'os.getenv("SITE_ID")',
            "comment": "아이디 입력"
        })

    # 비밀번호 입력 (#33: id 없으면 name fallback)
    if pw_field:
        if pw_field.get("id"):
            sel = f"#{pw_field['id']}"
        else:
            sel = f'[name="{pw_field["name"]}"]'
        is_readonly = pw_field.get("readonly", False)
        actions.append({
            "action": "type" if is_readonly else "fill",
            "selector": sel,
            "value": 'os.getenv("SITE_PW")',
            "comment": "비밀번호 입력"
        })

    # ── submit 버튼 DOM 기반 탐지 (enter fallback 전 시도) ──
    submit_action = _find_submit_button(dom)
    actions.append(submit_action)

    return actions


def _find_login_link(dom: dict):
    """
    현재 페이지에 로그인 폼이 없을 때, 로그인 페이지로 이동하는 링크/버튼을 찾는다.
    반환: click 액션 dict 또는 None
    """
    login_keywords = [
        "로그인", "login", "sign in", "signin", "log in",
        "btnlogin", "btn_login", "btn-login",
    ]

    # 1순위: 버튼에서 찾기
    for btn in dom.get("buttons", []):
        btn_text = (btn.get("text") or "").lower().strip()
        btn_id = (btn.get("id") or "").lower()
        combined = btn_text + btn_id
        if any(kw in combined for kw in login_keywords):
            if btn.get("id"):
                return {
                    "action": "click",
                    "selector": f"#{btn['id']}",
                    "value": "",
                    "comment": "로그인 페이지로 이동"
                }
            elif btn_text:
                return {
                    "action": "click_text",
                    "value": btn.get("text", "").strip(),
                    "comment": "로그인 페이지로 이동"
                }

    # 2순위: 링크에서 찾기
    for link in dom.get("links", []):
        link_text = (link.get("text") or "").lower().strip()
        link_href = (link.get("href") or "").lower()
        if any(kw in link_text for kw in login_keywords) or "login" in link_href:
            if link.get("id"):
                return {
                    "action": "click",
                    "selector": f"#{link['id']}",
                    "value": "",
                    "comment": "로그인 페이지로 이동"
                }
            elif link_text:
                return {
                    "action": "click_text",
                    "value": link.get("text", "").strip(),
                    "comment": "로그인 페이지로 이동"
                }

    return None


def _find_submit_button(dom: dict) -> dict:
    """
    DOM에서 로그인/제출 버튼을 찾아 click 또는 enter 액션 반환.
    """
    login_btn_keywords = [
        "로그인", "login", "sign in", "signin", "log in", "로그 인",
        "btn_login", "btn_submit",
    ]
    buttons = dom.get("buttons", [])

    # 1순위: type=submit인 버튼 (id가 있으면 click, 없으면 enter)
    for btn in buttons:
        btn_type = (btn.get("type") or "").lower()
        if btn_type == "submit":
            if btn.get("id"):
                return {
                    "action": "click",
                    "selector": f"#{btn['id']}",
                    "value": "",
                    "comment": "로그인 버튼 클릭"
                }
            # submit 버튼은 있지만 id 없으면 → enter
            return {
                "action": "enter", "selector": "", "value": "",
                "comment": "로그인"
            }

    # 2순위: 텍스트에 로그인 키워드가 있는 버튼
    for btn in buttons:
        btn_text = (btn.get("text") or "").lower().strip()
        btn_id = (btn.get("id") or "").lower()
        combined = btn_text + btn_id
        if any(kw in combined for kw in login_btn_keywords):
            if btn.get("id"):
                return {
                    "action": "click",
                    "selector": f"#{btn['id']}",
                    "value": "",
                    "comment": "로그인 버튼 클릭"
                }
            elif btn_text:
                return {
                    "action": "click_text",
                    "selector": "",
                    "value": btn.get("text", "").strip(),
                    "comment": "로그인 버튼 클릭"
                }

    # 3순위 (fallback): Enter 키
    return {
        "action": "enter", "selector": "", "value": "",
        "comment": "로그인"
    }


def _ensure_login_complete(actions: list, dom: dict) -> list:
    """
    LLM이 생성한 로그인 액션이 불완전하면 DOM 기반으로 보완.
    - ID 입력이 없으면 추가
    - PW 입력이 없으면 추가
    - Enter/submit이 없으면 추가
    """
    has_id = any(
        a.get("action") in ("fill", "type") and "SITE_ID" in str(a.get("value", ""))
        for a in actions
    )
    has_pw = any(
        a.get("action") in ("fill", "type") and "SITE_PW" in str(a.get("value", ""))
        for a in actions
    )
    has_submit = any(
        a.get("action") in ("enter", "click", "click_text")
        and "SITE" not in str(a.get("value", ""))
        for a in actions
    )

    if has_id and has_pw and has_submit:
        return actions  # LLM이 완전한 액션 생성 → 그대로 사용

    # LLM 액션이 불완전 → DOM 기반으로 재구성
    print(f"[Agent] 로그인 액션 불완전 (ID:{has_id}, PW:{has_pw}, Submit:{has_submit})")
    dom_actions = _build_login_from_dom(dom)
    if dom_actions:
        print(f"[Agent] DOM 기반 로그인으로 대체: {len(dom_actions)}개 액션")
        return dom_actions

    # DOM에서도 못 찾으면 LLM 결과에 누락분 추가
    if not has_submit:
        actions.append({
            "action": "enter", "selector": "", "value": "",
            "comment": "로그인"
        })
    return actions


async def _run_step(agent, step_info, all_actions, creds, _progress, total):
    """개별 단계 실행 (타임아웃은 호출부에서 관리)"""
    step_num = step_info.get("step", 0)
    step_type = step_info.get("type", "")
    step_desc = step_info.get("description", "")
    step_target = step_info.get("target", "")

    _progress(step_num, total, f"{step_desc} 시작...")

    # ──────────────────────────────────────
    # LOGIN: 레시피 우선 → DOM 분석 → JS 탐색 → LLM fallback
    # ──────────────────────────────────────
    if step_type == "login":
        from core.login_recipes import get_recipe, recipe_to_actions

        login_nav_action = None
        actions = []
        used_recipe = False

        # ── 0순위: 사이트 로그인 레시피 (LLM/DOM 불필요) ──
        current_url = agent._page.url
        recipe = get_recipe(current_url)
        if recipe:
            recipe_name = recipe.get("name", "")
            _progress(step_num, total,
                      f"로그인 레시피 사용: {recipe_name}")
            print(f"[Agent] 로그인 레시피 hit: {recipe_name}")

            # 로그인 페이지 이동 (필요한 경우)
            if recipe.get("login_url"):
                login_nav_action = {
                    "action": "goto",
                    "value": recipe["login_url"],
                    "comment": f"{recipe_name} 로그인 페이지로 이동"
                }
                await agent.goto(recipe["login_url"])
                await agent.wait_for_transition()

            actions = recipe_to_actions(recipe)
            used_recipe = True

        # ── 1순위: DOM 기반 로그인 필드 탐지 ──
        if not actions:
            _progress(step_num, total, "DOM 읽는 중...")
            dom = await agent.read_dom()

            actions = _build_login_from_dom(dom)
            if actions:
                _progress(step_num, total,
                          f"DOM 기반 로그인 {len(actions)}개 액션")

        # ── 2순위: 로그인 페이지 이동 후 재시도 ──
        if not actions:
            _progress(step_num, total,
                      "로그인 폼 없음 → 로그인 페이지 URL 검색 중...")

            # 방법1: JS로 페이지 내 login URL 직접 검색
            _JS_FIND_LOGIN = """() => {
                const links = [...document.querySelectorAll('a')];
                for (const a of links) {
                    const href = a.href || '';
                    if (href.includes('login') || href.includes('signin')) return href;
                }
                return null;
            }"""
            login_url = await agent._page.evaluate(_JS_FIND_LOGIN)

            if login_url:
                _progress(step_num, total,
                          f"로그인 URL 발견 → {login_url[:60]}")
                login_nav_action = {
                    "action": "goto", "value": login_url,
                    "comment": "로그인 페이지로 이동"
                }
                await agent.goto(login_url)
            else:
                # 방법2: DOM 버튼/링크에서 로그인 링크 찾아 클릭
                login_link = _find_login_link(dom)
                if login_link:
                    _progress(step_num, total,
                              "로그인 버튼 클릭으로 이동 시도...")
                    login_nav_action = login_link
                    try:
                        await asyncio.wait_for(
                            agent.execute_actions([login_link]),
                            timeout=10
                        )
                    except (asyncio.TimeoutError, Exception) as e:
                        _progress(step_num, total,
                                  f"클릭 실패 ({e}), 계속 진행...")

            # 이동 후 새 페이지 DOM 읽기
            await agent.wait_for_transition()
            _progress(step_num, total,
                      "로그인 페이지 DOM 읽는 중...")
            dom = await agent.read_dom()
            actions = _build_login_from_dom(dom)
            if actions:
                _progress(step_num, total,
                          f"로그인 페이지 DOM 기반 {len(actions)}개 액션")

        # ── 3순위: LLM fallback ──
        if not actions:
            _progress(step_num, total, "LLM에 로그인 액션 요청 중...")
            prompt = _build_llm_prompt(
                "로그인 (아이디 입력, 비밀번호 입력, 제출)", dom)
            response = call_llm(prompt, system_prompt=ACTION_SYSTEM_PROMPT)
            actions = parse_actions_from_llm(response)

            if not actions:
                raise ValueError(
                    f"로그인 액션 생성 실패. LLM 응답: {response[:200]}")

        # 완전성 검증 + 보완 (레시피는 검증 불필요)
        if not used_recipe:
            actions = _ensure_login_complete(actions, dom)
        actions = _fix_actions(actions)
        _progress(step_num, total,
                  f"로그인 액션 {len(actions)}개, 실행 중...")

        # 로그인 페이지 이동 액션을 먼저 기록 (생성 코드에 포함)
        if login_nav_action:
            all_actions.append(login_nav_action)
            all_actions.append({
                "action": "wait", "value": 2000,
                "comment": "로그인 페이지 로딩 대기"
            })

        if creds:
            await agent.execute_actions(actions, creds)
            await agent.wait_for_transition()

        all_actions.extend(actions)
        all_actions.append({
            "action": "page_transition",
            "comment": "로그인 후 페이지 전환 대기"
        })
        _progress(step_num, total, "로그인 완료")

    # ──────────────────────────────────────
    # CLICK: click_text를 먼저 기록 → DOM/LLM으로 업그레이드
    # (타임아웃되어도 최소한 click_text는 보장)
    # ──────────────────────────────────────
    elif step_type == "click":
        # ⓪ click_text를 먼저 기록 (타임아웃 안전망)
        baseline_action = {
            "action": "click_text",
            "value": step_target,
            "comment": step_desc
        }
        all_actions.append(baseline_action)
        all_actions.append({
            "action": "wait", "value": 2000,
            "comment": f"'{step_target}' 클릭 후 대기"
        })

        # ① DOM 읽고 더 정확한 셀렉터 찾기 (업그레이드 시도)
        MAX_RETRIES = 3
        RETRY_INTERVAL = 2000
        upgraded = False

        for attempt in range(MAX_RETRIES):
            _progress(step_num, total,
                      f"DOM 읽는 중... (시도 {attempt+1}/{MAX_RETRIES})")
            dom = await agent.read_dom()
            target_lower = step_target.lower()

            # ② 1순위: DOM 버튼 + 링크에서 텍스트 직접 매칭
            matched_el = None
            # 버튼 검색
            for btn in dom.get("buttons", []):
                btn_text = btn.get("text", "").strip()
                btn_lower = btn_text.lower()
                if target_lower in btn_lower or btn_lower in target_lower:
                    matched_el = btn
                    break
            # 링크 검색 (버튼에서 못 찾으면)
            if not matched_el:
                for link in dom.get("links", []):
                    link_text = link.get("text", "").strip()
                    link_lower = link_text.lower()
                    if target_lower in link_lower or link_lower in target_lower:
                        matched_el = {"text": link_text, "id": ""}
                        break

            if matched_el and matched_el.get("id"):
                # ID 있는 요소 발견 → click으로 업그레이드
                baseline_action["action"] = "click"
                baseline_action["selector"] = f"#{matched_el['id']}"
                _progress(step_num, total,
                          f"DOM 매칭: '{step_target}' → #{matched_el['id']}")
                upgraded = True
                break
            elif matched_el:
                # 텍스트 매칭 성공 (ID 없음) → click_text 유지, 정확한 텍스트 사용
                baseline_action["value"] = matched_el.get("text", step_target)
                _progress(step_num, total,
                          f"DOM 매칭: '{step_target}' (텍스트)")
                upgraded = True
                break

            # ③ 2순위: LLM에 DOM 분석 요청
            _progress(step_num, total,
                      f"직접 매칭 실패, LLM 분석 중...")
            try:
                click_goal = (
                    f"'{step_target}' 버튼/링크를 클릭하세요. "
                    f"로그인이 아닙니다. 클릭 액션만 1개 반환하세요."
                )
                prompt = _build_llm_prompt(click_goal, dom)
                response = call_llm(
                    prompt, system_prompt=ACTION_SYSTEM_PROMPT)
                llm_actions = parse_actions_from_llm(response)
                if llm_actions:
                    # LLM 결과로 baseline 업그레이드 (click 계열만 허용)
                    act = llm_actions[0]
                    act_type = act.get("action", "")
                    if act_type in ("click", "click_text") and act.get("selector"):
                        baseline_action["action"] = act_type
                        baseline_action["selector"] = act["selector"]
                    elif act_type in ("click", "click_text") and act.get("value"):
                        baseline_action["value"] = act["value"]
                    # fill/type 등 비클릭 액션은 무시 (click_text 유지)
                    _progress(step_num, total,
                              f"LLM 분석 성공")
                    upgraded = True
                    break
            except Exception as e:
                _progress(step_num, total, f"LLM 분석 실패: {e}")

            if attempt < MAX_RETRIES - 1:
                _progress(step_num, total,
                          f"'{step_target}' 대기 중... "
                          f"({attempt+1}/{MAX_RETRIES})")
                await agent._page.wait_for_timeout(RETRY_INTERVAL)

        if not upgraded:
            _progress(step_num, total,
                      f"DOM/LLM 매칭 실패 → click_text('{step_target}') 사용")

        # 실행 (에이전트 브라우저에서)
        if creds:
            await agent.execute_actions([baseline_action], creds)
            await agent._page.wait_for_timeout(2000)

        _progress(step_num, total, f"'{step_target}' 완료")

    # ──────────────────────────────────────
    # WAIT
    # ──────────────────────────────────────
    elif step_type == "wait":
        wait_val = step_info.get("value", 10000)
        wait_action = {
            "action": "wait", "value": wait_val,
            "comment": step_desc
        }
        if creds:
            await agent.execute_actions([wait_action])
        all_actions.append(wait_action)
        _progress(step_num, total, f"대기 완료 ({wait_val}ms)")

    # ──────────────────────────────────────
    # HOVER: 메뉴 호버 → 서브메뉴 노출
    # ──────────────────────────────────────
    elif step_type == "hover":
        dom = await agent.read_dom()
        target_lower = step_target.lower()

        hover_action = {
            "action": "click_text",  # fallback: 텍스트 클릭
            "value": step_target,
            "comment": step_desc
        }

        # DOM에서 hover 대상 찾기
        for btn in dom.get("buttons", []) + dom.get("links", []):
            text = (btn.get("text") or "").strip().lower()
            if target_lower in text or text in target_lower:
                if btn.get("id"):
                    hover_action = {
                        "action": "hover",
                        "selector": f"#{btn['id']}",
                        "value": "",
                        "comment": step_desc
                    }
                break

        if creds:
            await agent.execute_actions([hover_action], creds)
            await agent._page.wait_for_timeout(1000)
        all_actions.append(hover_action)
        _progress(step_num, total, f"'{step_target}' 호버 완료")

    # ──────────────────────────────────────
    # CHECK: 체크박스 선택
    # ──────────────────────────────────────
    elif step_type == "check":
        dom = await agent.read_dom()
        target_lower = step_target.lower()

        check_action = None
        for cb in dom.get("checkboxes", []):
            label = (cb.get("label") or "").lower()
            cb_id = (cb.get("id") or "").lower()
            if target_lower in label or target_lower in cb_id:
                check_action = {
                    "action": "check",
                    "selector": f"#{cb['id']}",
                    "value": "",
                    "comment": step_desc
                }
                break

        if not check_action:
            # fallback: LLM에 요청
            prompt = _build_llm_prompt(step_desc, dom)
            response = call_llm(prompt, system_prompt=ACTION_SYSTEM_PROMPT)
            actions = parse_actions_from_llm(response)
            if actions:
                check_action = actions[0]

        if check_action:
            if creds:
                await agent.execute_actions([check_action], creds)
            all_actions.append(check_action)
        _progress(step_num, total, f"'{step_target}' 체크 완료")

    # ──────────────────────────────────────
    # SELECT: 드롭다운 선택
    # ──────────────────────────────────────
    elif step_type == "select":
        dom = await agent.read_dom()
        select_action = None

        # 네이티브 select 검색
        for sel in dom.get("selects", []):
            if sel.get("type") == "native" and sel.get("id"):
                for opt in sel.get("options", []):
                    if step_target.lower() in (opt.get("text") or "").lower():
                        select_action = {
                            "action": "select",
                            "selector": f"#{sel['id']}",
                            "value": opt.get("value", opt.get("text", "")),
                            "comment": step_desc
                        }
                        break
                if select_action:
                    break

        # 커스텀 select 검색
        if not select_action:
            for sel in dom.get("selects", []):
                if sel.get("type") == "custom":
                    for opt in sel.get("options", []):
                        if step_target.lower() in (opt.get("text") or "").lower():
                            trigger = sel.get("triggerSelector", "")
                            select_action = {
                                "action": "select_custom",
                                "selector": trigger or f"#{sel['id']}",
                                "value": opt.get("text", ""),
                                "comment": step_desc
                            }
                            break
                    if select_action:
                        break

        if not select_action:
            # fallback: LLM
            prompt = _build_llm_prompt(f"드롭다운에서 '{step_target}' 선택", dom)
            response = call_llm(prompt, system_prompt=ACTION_SYSTEM_PROMPT)
            actions = parse_actions_from_llm(response)
            if actions:
                select_action = actions[0]

        if select_action:
            if creds:
                await agent.execute_actions([select_action], creds)
            all_actions.append(select_action)
        _progress(step_num, total, f"'{step_target}' 선택 완료")

    # ──────────────────────────────────────
    # FILL: DOM → LLM → 실행
    # ──────────────────────────────────────
    elif step_type == "fill":
        dom = await agent.read_dom()
        prompt = _build_llm_prompt(step_desc, dom)
        response = call_llm(prompt, system_prompt=ACTION_SYSTEM_PROMPT)
        fill_actions = parse_actions_from_llm(response)
        if fill_actions:
            if creds:
                await agent.execute_actions(fill_actions, creds)
            all_actions.extend(fill_actions)
        _progress(step_num, total, "입력 완료")

    # ──────────────────────────────────────
    # NAVIGATE
    # ──────────────────────────────────────
    elif step_type == "navigate":
        nav_url = step_info.get("target", "")
        if nav_url:
            nav_action = {
                "action": "goto", "value": nav_url,
                "comment": step_desc
            }
            if creds:
                await agent.execute_actions([nav_action])
            all_actions.append(nav_action)
        _progress(step_num, total, "이동 완료")


# 단계별 타임아웃 (초) - 로그인 Phase 1 (레시피+LLM+실행+전환)
STEP_TIMEOUT = 120
# 전체 코드 생성 타임아웃 (초) - 14B 모델은 응답이 느려 충분한 시간 필요
TOTAL_TIMEOUT = 600
# 반응형 루프 최대 반복
MAX_REACTIVE_ITERATIONS = 15
# 반응형 루프 1회 타임아웃
REACTIVE_STEP_TIMEOUT = 45


# ─── 반응형 루프용 프롬프트 ──────────────────────────────────────
REACTIVE_ACTION_PROMPT = """당신은 웹 자동화 에이전트입니다.
현재 페이지의 DOM을 보고, 목표 달성을 위한 **다음 액션 1개만** JSON으로 반환하세요.

규칙:
1. JSON 객체 1개만 출력 (배열 아님, 설명/마크다운/코드 금지)
2. action 타입: fill, type, click, click_text, select, wait, enter, hover, check, goto
3. readonly 필드는 반드시 type 액션 사용
4. selector는 DOM의 실제 id/name만 사용 (#id 또는 [name=xxx] 형식)
5. id가 없는 버튼/링크는 click_text 액션으로 value에 DOM에 있는 정확한 텍스트 사용
6. 모든 필드 필수: action, selector, value, comment
7. 다른 페이지로 이동이 필요하면 goto 액션 사용 (value에 URL)
8. 목표가 모두 달성되었으면: {{"action": "done", "selector": "", "value": "", "comment": "완료"}}
9. 이전에 이미 수행한 액션을 반복하지 마세요
10. "바로가기", "본문으로", "skip to" 같은 접근성 링크는 절대 클릭하지 마세요
11. 목표와 직접 관련된 링크/버튼만 클릭하세요

예시 - "메일 보내기" 목표:
- 포탈 메인 페이지에서: {{"action": "click_text", "selector": "", "value": "메일", "comment": "메일 서비스로 이동"}}
- 메일함 페이지에서: {{"action": "click_text", "selector": "", "value": "메일쓰기", "comment": "새 메일 작성"}}
- 메일 작성 폼에서 받는사람: {{"action": "fill", "selector": "#toAddr", "value": "user@example.com", "comment": "받는사람 입력"}}
- 메일 작성 폼에서 제목: {{"action": "fill", "selector": "#subject", "value": "제목", "comment": "제목 입력"}}
- 메일 작성 완료: {{"action": "click_text", "selector": "", "value": "보내기", "comment": "메일 전송"}}

예시 - "검색" 목표:
- 검색창이 보이면: {{"action": "fill", "selector": "#query", "value": "검색어", "comment": "검색어 입력"}}
- 검색 실행: {{"action": "enter", "selector": "", "value": "", "comment": "검색 실행"}}"""


def _build_reactive_prompt(goal: str, dom: dict, history: list,
                           failed_actions: list = None,
                           experience_hint: dict = None) -> str:
    """반응형 루프용 프롬프트: 현재 DOM + 목표 + 이전 액션 히스토리 + 실패 컨텍스트 + 경험DB"""
    compact = {
        "url": dom.get("url", ""),
        "title": dom.get("title", ""),
        "inputs": [
            {"id": i["id"], "name": i["name"], "type": i["type"],
             "placeholder": i.get("placeholder", ""),
             "readonly": i.get("readonly", False), "visible": i.get("visible", True)}
            for i in dom.get("inputs", []) if i.get("id") or i.get("name")
        ],
        "buttons": [
            {"id": b["id"], "text": b.get("text", ""), "type": b.get("type", "")}
            for b in dom.get("buttons", []) if b.get("id") or b.get("text")
        ],
        "links": [
            {"text": l.get("text", ""), "href": l.get("href", "")[:80], "id": l.get("id", "")}
            for l in dom.get("links", [])[:30]
            if l.get("text")
            and not any(skip in l.get("text", "").lower() for skip in
                        ["바로가기", "본문으로", "콘텐츠로", "skip to", "skip nav",
                         "메인 페이지로 이동", "주요 서비스"])
        ][:25],
        "checkboxes": [
            {"id": c["id"], "label": c.get("label", "")}
            for c in dom.get("checkboxes", []) if c.get("id")
        ],
    }

    # idx 기반 통합 요소 (있으면 추가)
    actionable = dom.get("actionable", [])
    if actionable:
        compact["actionable_elements"] = [
            {"idx": a["idx"], "tag": a["tag"], "text": a.get("text", ""),
             "id": a.get("id", ""), "type": a.get("type", ""),
             "aria_label": a.get("aria_label", "")}
            for a in actionable[:40]  # 최대 40개
        ]

    # 이전 수행 액션 요약 (최근 5개)
    recent = history[-5:] if history else []
    history_str = ""
    if recent:
        history_lines = []
        for a in recent:
            history_lines.append(
                f"  - {a.get('action','')}: {a.get('comment','')}")
        history_str = "이전 수행 액션:\n" + "\n".join(history_lines)

    # 로그인 관련 필드 표시 (혼동 방지)
    page_context = ""
    current_url = compact.get("url", "")
    if "mail" in current_url:
        page_context = "주의: 이것은 메일 페이지입니다. 로그인 필드(#id, #pw)가 아닌 메일 관련 필드를 사용하세요."
    elif "login" in current_url or "signin" in current_url:
        page_context = "주의: 이것은 로그인 페이지입니다."

    # 실패한 액션 컨텍스트
    fail_str = ""
    if failed_actions:
        fail_str = "이전 실패한 액션 (같은 것을 시도하지 마세요):\n" + "\n".join(
            f"  - {f}" for f in failed_actions[-3:])

    # L2: 경험 DB 힌트
    exp_str = ""
    if experience_hint and experience_hint.get("actions"):
        exp_actions = experience_hint["actions"]
        # 로그인 액션 제외하고 후속 액션만 힌트로 제공
        post_actions = [a for a in exp_actions
                        if a.get("action") not in ("page_transition",)
                        and "로그인" not in a.get("comment", "")]
        if post_actions:
            exp_str = "참고 - 이전 성공 패턴 (현재 DOM과 다를 수 있음):\n" + "\n".join(
                f"  - {a.get('action','')}: {a.get('comment','')}"
                for a in post_actions[:5])

    return f"""목표: {goal}

현재 페이지: {current_url}
제목: {compact.get('title', '')}
{page_context}

{history_str}

{fail_str}

{exp_str}

DOM 요소:
{json.dumps(compact, ensure_ascii=False)}

다음 액션 1개를 JSON 객체로 반환하세요. 목표가 달성되었으면 action="done"을 반환하세요."""


def _parse_single_action(response: str) -> dict:
    """LLM 응답에서 단일 액션 JSON 파싱"""
    # 마크다운 제거
    cleaned = re.sub(r'```(?:json|JSON)?\s*', '', response)
    cleaned = re.sub(r'```\s*', '', cleaned)
    # trailing comma 제거
    cleaned = re.sub(r',(\s*[\]}])', r'\1', cleaned)

    # 1차: JSON 객체 파싱
    obj_match = re.search(r'\{[^{}]+\}', cleaned)
    if obj_match:
        try:
            action = json.loads(obj_match.group())
            if isinstance(action, dict) and action.get("action"):
                # 기본 필드 보정
                action.setdefault("selector", "")
                action.setdefault("value", "")
                action.setdefault("comment", "")
                return action
        except json.JSONDecodeError:
            pass

    # 2차: 배열 안에 객체가 있으면 첫 번째 추출
    arr_match = re.search(r'\[.*?\]', cleaned, re.DOTALL)
    if arr_match:
        try:
            arr = json.loads(arr_match.group())
            if isinstance(arr, list) and arr:
                a = arr[0]
                a.setdefault("selector", "")
                a.setdefault("value", "")
                a.setdefault("comment", "")
                return a
        except json.JSONDecodeError:
            pass

    # 3차: 정규식 추출
    m = re.search(r'"action"\s*:\s*"(\w+)"', cleaned)
    if m:
        action_type = m.group(1)
        sel = ""
        val = ""
        cmt = ""
        sel_m = re.search(r'"selector"\s*:\s*"([^"]*)"', cleaned)
        if sel_m:
            sel = sel_m.group(1)
        val_m = re.search(r'"value"\s*:\s*"([^"]*)"', cleaned)
        if val_m:
            val = val_m.group(1)
        cmt_m = re.search(r'"comment"\s*:\s*"([^"]*)"', cleaned)
        if cmt_m:
            cmt = cmt_m.group(1)
        return {"action": action_type, "selector": sel, "value": val, "comment": cmt}

    return {"action": "done", "selector": "", "value": "", "comment": "파싱 실패 → 완료 처리"}


def _needs_login(goal: str) -> bool:
    """목표에 로그인 키워드가 있는지 확인"""
    login_keywords = ["로그인", "login", "sign in", "signin", "log in"]
    goal_lower = goal.lower()
    return any(kw in goal_lower for kw in login_keywords)


def _extract_post_login_goal(goal: str) -> str:
    """목표에서 로그인 이후의 작업 추출 (로그인만이면 빈 문자열)"""
    # "로그인해서", "로그인하고", "로그인 후" 등의 패턴 이후 부분 추출
    patterns = [
        r'로그인\s*(?:해서|하고|한\s*(?:후|다음|뒤)에?|후에?|이후에?)\s*(.+)',
        r'(?:login|sign\s*in)\s+(?:and|then)\s+(.+)',
    ]
    result = ""
    for pat in patterns:
        m = re.search(pat, goal, re.IGNORECASE)
        if m:
            result = m.group(1).strip()
            break

    # 아이디/비밀번호 정보 제거 (LLM이 재로그인 시도하는 것 방지)
    if result:
        result = re.sub(r'아이디[는은\s:]+\s*\S+', '', result)
        result = re.sub(r'(?:패스워드|비밀번호|비번)[는은\s:]+\s*\S+', '', result)
        result = re.sub(r'id[는은\s:]+\s*\S+', '', result, flags=re.IGNORECASE)
        result = re.sub(r'(?:password|pw)[는은\s:]+\s*\S+', '', result, flags=re.IGNORECASE)
        result = result.strip().strip(',').strip()

    return result


async def _handle_login(agent, creds, all_actions, _progress):
    """
    로그인 처리 (기존 LOGIN 핸들러 추출).
    레시피 → DOM → JS 탐색 → LLM fallback 순서.
    """
    from core.login_recipes import get_recipe, recipe_to_actions

    login_nav_action = None
    actions = []
    used_recipe = False

    # ── 0순위: 사이트 로그인 레시피 ──
    current_url = agent._page.url
    recipe = get_recipe(current_url)
    if recipe:
        recipe_name = recipe.get("name", "")
        _progress(1, 2, f"로그인 레시피 사용: {recipe_name}")
        print(f"[Agent] 로그인 레시피 hit: {recipe_name}")

        if recipe.get("login_url"):
            login_nav_action = {
                "action": "goto",
                "value": recipe["login_url"],
                "comment": f"{recipe_name} 로그인 페이지로 이동"
            }
            await agent.goto(recipe["login_url"])
            await agent.wait_for_transition()

        actions = recipe_to_actions(recipe)
        used_recipe = True

    # ── 1순위: DOM 기반 ──
    if not actions:
        _progress(1, 2, "DOM 읽는 중...")
        dom = await agent.read_dom()
        actions = _build_login_from_dom(dom)
        if actions:
            _progress(1, 2, f"DOM 기반 로그인 {len(actions)}개 액션")

    # ── 2순위: 로그인 페이지 이동 후 재시도 ──
    if not actions:
        _progress(1, 2, "로그인 폼 없음 → 로그인 페이지 검색...")
        _JS_FIND_LOGIN = """() => {
            const links = [...document.querySelectorAll('a')];
            for (const a of links) {
                const href = a.href || '';
                if (href.includes('login') || href.includes('signin')) return href;
            }
            return null;
        }"""
        login_url = await agent._page.evaluate(_JS_FIND_LOGIN)

        if login_url:
            login_nav_action = {
                "action": "goto", "value": login_url,
                "comment": "로그인 페이지로 이동"
            }
            await agent.goto(login_url)
        else:
            dom = await agent.read_dom()
            login_link = _find_login_link(dom)
            if login_link:
                login_nav_action = login_link
                try:
                    await asyncio.wait_for(
                        agent.execute_actions([login_link]), timeout=10)
                except (asyncio.TimeoutError, Exception):
                    pass

        await agent.wait_for_transition()
        dom = await agent.read_dom()
        actions = _build_login_from_dom(dom)

    # ── 3순위: LLM fallback ──
    if not actions:
        _progress(1, 2, "LLM에 로그인 액션 요청...")
        dom = await agent.read_dom()
        prompt = _build_llm_prompt("로그인 (아이디 입력, 비밀번호 입력, 제출)", dom)
        response = call_llm(prompt, system_prompt=ACTION_SYSTEM_PROMPT)
        actions = parse_actions_from_llm(response)
        if not actions:
            raise ValueError(f"로그인 액션 생성 실패. LLM 응답: {response[:200]}")

    # 완전성 검증 (레시피는 불필요)
    if not used_recipe:
        dom = await agent.read_dom()
        actions = _ensure_login_complete(actions, dom)
    actions = _fix_actions(actions)

    # 기록
    if login_nav_action:
        all_actions.append(login_nav_action)
        all_actions.append({"action": "wait", "value": 2000,
                            "comment": "로그인 페이지 로딩 대기"})

    if creds:
        await agent.execute_actions(actions, creds)
        await agent.wait_for_transition()

    all_actions.extend(actions)
    all_actions.append({"action": "page_transition",
                        "comment": "로그인 후 페이지 전환 대기"})
    _progress(1, 2, "로그인 완료")


async def generate_code(goal: str, url: str,
                        steps: list = None,
                        credentials: dict = None,
                        progress_callback=None) -> str:
    """
    DOM-first 반응형 에이전트 루프 코드 생성 (v3 - DOCX 아키텍처 반영):

    Phase 0: 경험 DB 조회 (캐시된 성공 패턴 재사용)
    Phase 1: 로그인 (레시피/DOM 기반, 확정적) + 로그인 상태 검증
    Phase 2: 로그인 후 작업 (DOM → LLM → 실행 → 상태검증 → 반복)
             + Human-in-the-loop (캡차/2FA 감지)
             + Vision Fallback (DOM 판단 불가 시)
    Phase 3: 수집된 액션으로 최종 코드 생성 + 경험 DB 저장
    """

    def _progress(step, total, msg):
        print(f"[Agent Step {step}/{total}] {msg}")
        if progress_callback:
            progress_callback(step, total, msg)

    # ── 크레덴셜 준비 ──
    creds = None
    if credentials:
        creds = {
            "username": credentials.get("id", credentials.get("username", "")),
            "password": credentials.get("pw", credentials.get("password", ""))
        }

    all_actions = []
    actual_url = url
    start_time = time.time()

    # ── Phase 0: 경험 DB 조회 ──
    experience = get_experience(url, goal)
    if experience and experience.get("actions"):
        _agent_logger.info(f"경험 DB 히트! 성공률={experience.get('success_rate', 0):.0%}")
        # 경험이 있어도 실제 실행은 Phase 2에서 수행 (DOM 변경 대응)
        # 하지만 LLM 프롬프트에 힌트로 제공

    async def _agent_loop():
        nonlocal actual_url
        _agent_logger.info("_agent_loop 진입: AgentBrowser 시작 중...")

        async with AgentBrowser() as agent:
            _agent_logger.info("AgentBrowser 시작 완료. goto 시작...")
            await agent.goto(url)
            actual_url = agent.get_url()
            _agent_logger.info(f"goto 완료: {actual_url}")

            # ── Phase 1: 로그인 ──
            login_success = False
            if _needs_login(goal):
                _progress(1, 3, "로그인 처리 시작...")
                _agent_logger.info("=== Phase 1: 로그인 시작 ===")
                try:
                    await asyncio.wait_for(
                        _handle_login(agent, creds, all_actions, _progress),
                        timeout=STEP_TIMEOUT
                    )
                    _agent_logger.info(f"로그인 완료. all_actions: {len(all_actions)}개")

                    # 로그인 후 페이지 전환 대기 (충분한 시간)
                    await agent.wait_for_transition()
                    await agent.human_delay(2000, 3000)

                    # L4: 로그인 상태 검증
                    login_check = await validate_login_success(agent._page)
                    if not login_check["valid"]:
                        _agent_logger.warning(f"로그인 검증 실패: {login_check['reason']}")
                        _progress(1, 3, f"로그인 검증 실패: {login_check['reason']}")
                        # 한 번 더 대기 후 재검증
                        await agent.human_delay(3000, 5000)
                        login_check2 = await validate_login_success(agent._page)
                        if login_check2["valid"]:
                            _agent_logger.info("재검증 통과 (지연된 리다이렉트)")
                            login_success = True
                        else:
                            _agent_logger.error(f"로그인 최종 실패: {login_check2['reason']}")
                    else:
                        _agent_logger.info("로그인 상태 검증 통과")
                        login_success = True
                except asyncio.TimeoutError:
                    _progress(1, 3, f"로그인 타임아웃 ({STEP_TIMEOUT}초)")
                    _agent_logger.error(f"!!! 로그인 타임아웃 ({STEP_TIMEOUT}초) !!!")
                    # 타임아웃이어도 현재 페이지 확인
                    try:
                        timeout_check = await validate_login_success(agent._page)
                        if timeout_check["valid"]:
                            _agent_logger.info("타임아웃이지만 로그인은 성공한 상태")
                            login_success = True
                    except Exception:
                        pass
                except Exception as e:
                    _progress(1, 3, f"로그인 실패: {e}")
                    _agent_logger.error(f"로그인 실패: {e}", exc_info=True)
            else:
                login_success = True  # 로그인 불필요한 경우

            # ── Phase 2: 로그인 후 작업 (반응형 루프) ──
            post_goal = _extract_post_login_goal(goal)
            _agent_logger.info(f"=== Phase 2 시작 ===")
            _agent_logger.info(f"원래 goal: {goal}")
            _agent_logger.info(f"추출된 post_goal: '{post_goal}'")
            _agent_logger.info(f"현재 URL: {agent._page.url}")
            _agent_logger.info(f"로그인 성공 여부: {login_success}")
            _agent_logger.info(f"로그인 후 all_actions 수: {len(all_actions)}")

            # 로그인 실패 시 Phase 2 진입 차단
            if not login_success and _needs_login(goal):
                _agent_logger.error("로그인 실패 → Phase 2 건너뜀")
                _progress(2, 3, "로그인 실패로 후속 작업 불가")

            elif post_goal:
                _progress(2, 3, f"후속 작업 시작: {post_goal[:50]}")
                _agent_logger.info(f"반응형 루프 시작: {post_goal}")

                # 중복 액션 감지용
                action_history_keys = []
                consecutive_fail_count = 0
                failed_actions = []
                vision_attempted = False  # Vision은 1회만 시도

                login_page_count = 0  # 로그인 페이지 연속 감지 횟수

                for i in range(MAX_REACTIVE_ITERATIONS):
                    _agent_logger.info(f"--- 반복 {i+1}/{MAX_REACTIVE_ITERATIONS} ---")
                    try:
                        # DOM 읽기
                        _progress(2, 3, f"DOM 읽는 중... (반복 {i+1}/{MAX_REACTIVE_ITERATIONS})")
                        dom = await agent.read_dom()
                        _agent_logger.info(f"DOM URL: {dom.get('url','')}")
                        _agent_logger.info(f"DOM title: {dom.get('title','')}")
                        _agent_logger.info(f"DOM inputs: {len(dom.get('inputs',[]))}, buttons: {len(dom.get('buttons',[]))}, links: {len(dom.get('links',[]))}, actionable: {len(dom.get('actionable',[]))}")

                        # 로그인 페이지 감지 → 자동 탈출
                        current_dom_url = dom.get("url", "").lower()
                        if any(kw in current_dom_url for kw in ["login", "signin", "nidlogin"]):
                            login_page_count += 1
                            _agent_logger.warning(f"로그인 페이지 감지 ({login_page_count}회 연속)")
                            if login_page_count >= 2:
                                _agent_logger.error("로그인 페이지에 갇힘 → Phase 2 중단")
                                _progress(2, 3, "로그인 페이지 탈출 불가 - 중단")
                                break
                        else:
                            login_page_count = 0

                        # L4: Human-in-the-loop 감지 (캡차/2FA)
                        human_check = detect_human_required(
                            dom.get("url", ""), dom.get("title", ""), dom)
                        if human_check:
                            _agent_logger.warning(f"Human intervention 필요: {human_check}")
                            _progress(2, 3, f"사용자 개입 필요: {human_check['reason']}")
                            try:
                                intervention = await asyncio.wait_for(
                                    request_human_intervention(
                                        agent._page, human_check["reason"],
                                        human_check["type"]),
                                    timeout=120
                                )
                                if intervention.get("resolved"):
                                    _agent_logger.info("사용자 개입 완료, 계속 진행")
                                    await agent.wait_for_transition()
                                    continue
                            except asyncio.TimeoutError:
                                _agent_logger.warning("사용자 개입 대기 타임아웃")

                        # L4: Vision Fallback (연속 실패 3회 이상이면 시도)
                        if consecutive_fail_count >= 3 and not vision_attempted:
                            _agent_logger.info("연속 실패 → Vision Fallback 시도")
                            _progress(2, 3, "Vision 분석 중...")
                            vision_hints = await vision_analyze(
                                agent._page, post_goal, dom)
                            if vision_hints:
                                _agent_logger.info(f"Vision 힌트: {len(vision_hints)}개 요소")
                            vision_attempted = True

                        # LLM에 다음 액션 요청 (경험DB 힌트 + 실패 컨텍스트)
                        prompt = _build_reactive_prompt(
                            post_goal, dom, all_actions,
                            failed_actions=failed_actions,
                            experience_hint=experience)
                        _agent_logger.debug(f"LLM 프롬프트:\n{prompt[:500]}...")
                        _progress(2, 3, f"LLM 분석 중... (반복 {i+1})")

                        try:
                            response = call_llm(prompt, system_prompt=REACTIVE_ACTION_PROMPT)
                            _agent_logger.info(f"LLM 원본 응답:\n{response[:500]}")
                        except Exception as llm_e:
                            _agent_logger.error(f"LLM 호출 실패: {llm_e}")
                            consecutive_fail_count += 1
                            if consecutive_fail_count >= 5:
                                _agent_logger.error("연속 5회 LLM 실패 → 루프 종료")
                                break
                            continue

                        action = _parse_single_action(response)
                        _agent_logger.info(f"파싱된 액션: {json.dumps(action, ensure_ascii=False)}")

                        # 완료 체크
                        if action.get("action") == "done":
                            _progress(2, 3, "LLM 판단: 목표 달성 완료")
                            _agent_logger.info("LLM이 done 반환 → 루프 종료")
                            break

                        # 유효성 검증
                        act_type = action.get("action", "")
                        if act_type not in VALID_ACTIONS:
                            _agent_logger.warning(f"무효한 액션 타입: {act_type}")
                            consecutive_fail_count += 1
                            if consecutive_fail_count >= 5:
                                _agent_logger.error("연속 5회 무효 → 루프 종료")
                                break
                            continue

                        # 중복 액션 감지
                        action_key = (
                            action.get("action", ""),
                            action.get("selector", ""),
                            action.get("value", "")
                        )
                        dup_count = action_history_keys.count(action_key)
                        if dup_count >= 2:
                            _agent_logger.warning(f"중복 3회째: {action_key}")
                            failed_actions.append(f"{action.get('action')} {action.get('selector')} → 중복으로 건너뜀")
                            consecutive_fail_count += 1
                            if consecutive_fail_count >= 5:
                                _agent_logger.error("연속 5회 중복/실패 → 루프 종료")
                                break
                            continue

                        # 액션 보정
                        action_list = _fix_actions([action])
                        if not action_list:
                            _agent_logger.warning("액션 보정 후 제거됨")
                            continue
                        action = action_list[0]

                        # 실행
                        prev_url = agent._page.url
                        _progress(2, 3, f"실행: {action.get('comment', action.get('action'))}")
                        _agent_logger.info(f"실행 시작: {json.dumps(action, ensure_ascii=False)}")
                        exec_success = False
                        try:
                            await asyncio.wait_for(
                                agent.execute_actions([action], creds),
                                timeout=REACTIVE_STEP_TIMEOUT
                            )
                            exec_success = True
                            _agent_logger.info("실행 성공!")
                        except asyncio.TimeoutError:
                            _progress(2, 3, f"액션 타임아웃")
                            _agent_logger.error(f"액션 타임아웃 ({REACTIVE_STEP_TIMEOUT}초): {action.get('comment')}")
                            await capture_error_screenshot(agent._page, f"timeout_{i}")
                        except Exception as exec_e:
                            _progress(2, 3, f"액션 실행 실패: {exec_e}")
                            _agent_logger.error(f"액션 실행 실패: {exec_e}")
                            await capture_error_screenshot(agent._page, f"error_{i}")

                        # 성공한 액션만 기록 + 상태 검증
                        if exec_success:
                            # L4: 상태 검증
                            state_check = await validate_after_action(
                                agent._page, action, prev_url)
                            if not state_check["valid"]:
                                _agent_logger.warning(f"상태 검증 실패: {state_check['reason']}")
                                # 실패로 처리하되 액션은 기록 (DOM이 바뀌었을 수 있음)

                            all_actions.append(action)
                            action_history_keys.append(action_key)
                            consecutive_fail_count = 0
                            _agent_logger.info(f"all_actions에 추가 (총 {len(all_actions)}개)")

                            # 페이지 전환 대기
                            if act_type in ("click", "click_text", "goto", "enter"):
                                await agent.wait_for_transition()
                                all_actions.append({
                                    "action": "wait", "value": 1000,
                                    "comment": f"{action.get('comment', '')} 후 대기"
                                })
                        else:
                            fail_desc = f"{action.get('action')} {action.get('selector')} → 실행 실패"
                            failed_actions.append(fail_desc)
                            action_history_keys.append(action_key)
                            consecutive_fail_count += 1
                            _agent_logger.warning(f"실패 기록: {fail_desc} (연속 실패: {consecutive_fail_count})")
                            if consecutive_fail_count >= 5:
                                _agent_logger.error("연속 5회 실패 → 루프 종료")
                                break

                    except Exception as e:
                        _progress(2, 3, f"반응형 루프 오류: {e}")
                        _agent_logger.error(f"반응형 루프 예외 {i+1}: {e}", exc_info=True)
                        consecutive_fail_count += 1
                        if consecutive_fail_count >= 5:
                            _agent_logger.error("연속 5회 오류 → 루프 종료")
                            break
                        continue

                _agent_logger.info(f"=== 반응형 루프 종료 === 최종 all_actions: {len(all_actions)}개")
            else:
                _progress(2, 3, "로그인만 수행 (후속 작업 없음)")
                _agent_logger.info("post_goal 비어있음 → Phase 2 건너뜀")

            # L4: 최종 비즈니스 결과 검증 (브라우저가 아직 열려있는 상태에서)
            try:
                final_check = await validate_final_state(agent._page, goal)
                _agent_logger.info(f"최종 검증: valid={final_check['valid']}, reason={final_check.get('reason', '')}")
                if not final_check["valid"]:
                    _agent_logger.warning(f"최종 검증 실패: {final_check['reason']}")
            except Exception as e:
                _agent_logger.warning(f"최종 검증 중 오류 (무시): {e}")

    _agent_logger.info(f"=== generate_code v3 시작 === goal={goal}, url={url}")
    _agent_logger.info(f"TOTAL_TIMEOUT={TOTAL_TIMEOUT}s, STEP_TIMEOUT={STEP_TIMEOUT}s, REACTIVE_STEP_TIMEOUT={REACTIVE_STEP_TIMEOUT}s")
    if experience:
        _agent_logger.info(f"경험 DB 히트: 성공률={experience.get('success_rate', 0):.0%}")

    try:
        await asyncio.wait_for(_agent_loop(), timeout=TOTAL_TIMEOUT)
    except asyncio.TimeoutError:
        _progress(3, 3,
                  f"전체 타임아웃 ({TOTAL_TIMEOUT}초). 수집된 액션으로 코드 생성...")
        _agent_logger.error(f"!!! 전체 타임아웃 ({TOTAL_TIMEOUT}초) !!! all_actions: {len(all_actions)}개")

    elapsed_ms = int((time.time() - start_time) * 1000)
    _agent_logger.info(f"=== generate_code 종료 === all_actions: {len(all_actions)}개, 소요: {elapsed_ms}ms")
    for idx, a in enumerate(all_actions):
        _agent_logger.info(f"  액션[{idx}]: {json.dumps(a, ensure_ascii=False)}")

    if not all_actions:
        invalidate_experience(url, goal)
        raise ValueError("코드 생성 실패: 실행된 액션이 없습니다.")

    # ── Phase 3: 코드 생성 + 경험 DB 저장 ──
    _progress(3, 3, f"전체 {len(all_actions)}개 액션으로 코드 생성 중...")

    # L2: 경험 DB에 성공 패턴 저장
    try:
        save_experience(url, goal, all_actions, execution_time_ms=elapsed_ms)
        _agent_logger.info("경험 DB에 저장 완료")
    except Exception as e:
        _agent_logger.warning(f"경험 DB 저장 실패: {e}")

    return build_code(all_actions, actual_url)


# ─── 테스트 ───────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    sys.path.insert(0, '/Users/leesangpyoung/workspace_ai/rpa_agent')

    goal = "로그인"
    url = "https://naver.com"

    code = asyncio.run(generate_code(goal, url))
    print("\n" + "=" * 60)
    print("생성된 코드:")
    print("=" * 60)
    print(code)
