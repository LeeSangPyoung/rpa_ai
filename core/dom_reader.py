import asyncio
import random
from playwright.async_api import async_playwright
from playwright_stealth import Stealth
import json

stealth = Stealth()

# ─── 봇 감지 우회: User-Agent 로테이션 풀 ──────────────────
USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2.1 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:122.0) Gecko/20100101 Firefox/122.0",
]


# DOM 추출 JavaScript (메인 페이지 + iframe 모두 탐색)
# v2: 확장된 버튼/링크/입력 추출 + aria 속성 + 커스텀 드롭다운 + 체크박스
DOM_EXTRACT_JS = """
() => {
    function extractFromDoc(doc, frameLabel) {
        const result = {inputs: [], buttons: [], selects: [], forms: [], links: [], checkboxes: []};

        // ─── 입력 필드 (확장: aria-label, placeholder, role, data-testid) ───
        doc.querySelectorAll('input, textarea').forEach(el => {
            try {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                const visible = style.display !== 'none'
                    && style.visibility !== 'hidden'
                    && style.opacity !== '0'
                    && rect.width > 0 && rect.height > 0;
                if (el.type !== 'hidden') {
                    result.inputs.push({
                        tag: el.tagName.toLowerCase(),
                        id: el.id, name: el.name, type: el.type,
                        placeholder: el.placeholder || '',
                        ariaLabel: el.getAttribute('aria-label') || '',
                        role: el.getAttribute('role') || '',
                        testId: el.getAttribute('data-testid') || '',
                        class: el.className?.split?.(' ')?.[0] || '',
                        readonly: el.readOnly || false,
                        disabled: el.disabled || false,
                        visible: visible, frame: frameLabel
                    });
                }
            } catch(e) {}
        });

        // ─── 체크박스 / 라디오 ───
        doc.querySelectorAll('input[type=checkbox], input[type=radio]').forEach(el => {
            try {
                const label = el.labels?.[0]?.innerText?.trim()?.substring(0, 50) || '';
                const ariaLabel = el.getAttribute('aria-label') || '';
                result.checkboxes.push({
                    id: el.id, name: el.name, type: el.type,
                    checked: el.checked, label: label || ariaLabel,
                    frame: frameLabel
                });
            } catch(e) {}
        });

        // ─── 버튼 (확장: div[role=button], span[onclick], label.btn) ───
        doc.querySelectorAll(
            'button, input[type=submit], input[type=button], [role=button], ' +
            'a.btn, a[class*=button], a[class*=btn], ' +
            'div[onclick], span[onclick], label[class*=btn]'
        ).forEach(el => {
            try {
                const text = (el.innerText || el.value || '').trim().substring(0, 80);
                const ariaLabel = el.getAttribute('aria-label') || '';
                const displayText = text || ariaLabel;
                if (displayText) {
                    result.buttons.push({
                        id: el.id, text: displayText,
                        ariaLabel: ariaLabel,
                        type: el.type || el.tagName.toLowerCase(),
                        role: el.getAttribute('role') || '',
                        testId: el.getAttribute('data-testid') || '',
                        class: el.className?.split?.(' ')?.[0] || '',
                        href: el.href || '',
                        frame: frameLabel
                    });
                }
            } catch(e) {}
        });

        // ─── 클릭 가능 요소 (확장: class*=click, data-action) ───
        doc.querySelectorAll(
            '[onclick], [class*=clickable], [class*=menu-item], ' +
            '[data-action], [tabindex="0"]'
        ).forEach(el => {
            try {
                const text = (el.innerText || '').trim().substring(0, 80);
                if (text && !result.buttons.some(b => b.text === text)) {
                    result.buttons.push({
                        id: el.id, text: text,
                        ariaLabel: el.getAttribute('aria-label') || '',
                        type: 'clickable',
                        role: el.getAttribute('role') || '',
                        testId: el.getAttribute('data-testid') || '',
                        class: el.className?.split?.(' ')?.[0] || '',
                        href: '',
                        frame: frameLabel
                    });
                }
            } catch(e) {}
        });

        // ─── 셀렉트 (네이티브 + 커스텀 드롭다운) ───
        doc.querySelectorAll('select').forEach(el => {
            const options = [];
            el.querySelectorAll('option').forEach(opt => {
                options.push({value: opt.value, text: opt.text.trim().substring(0, 50)});
            });
            result.selects.push({
                id: el.id, name: el.name, type: 'native',
                options: options.slice(0, 20), frame: frameLabel
            });
        });

        // 커스텀 드롭다운 (한국 사이트 패턴)
        doc.querySelectorAll(
            '.select_box, .custom-select, [class*=dropdown], [class*=selectbox]'
        ).forEach(el => {
            try {
                const trigger = el.querySelector(
                    '.btn_select, .select_trigger, [class*=select_btn], button'
                );
                const optItems = el.querySelectorAll(
                    '.opt_item button, .option_item, li[data-value], [class*=opt_]'
                );
                const options = [];
                optItems.forEach(opt => {
                    options.push({
                        value: opt.getAttribute('data-value') || opt.innerText?.trim(),
                        text: opt.innerText?.trim().substring(0, 50)
                    });
                });
                if (trigger || options.length) {
                    result.selects.push({
                        id: el.id || trigger?.id || '',
                        name: '',
                        type: 'custom',
                        triggerSelector: trigger ? (trigger.id ? '#' + trigger.id : '.btn_select') : '',
                        options: options.slice(0, 20),
                        frame: frameLabel
                    });
                }
            } catch(e) {}
        });

        // ─── 폼 ───
        doc.querySelectorAll('form').forEach(el => {
            result.forms.push({
                id: el.id, action: el.action, method: el.method,
                frame: frameLabel
            });
        });

        // ─── 링크 (확장: 더 넓은 범위, 텍스트 80자, 숨김 링크 제외) ───
        doc.querySelectorAll(
            'nav a, .menu a, .gnb a, .lnb a, .snb a, ' +
            '.tab_list a, [class*=menu] a, [class*=nav] a, a[href]'
        ).forEach(el => {
            try {
                const text = (el.innerText || '').trim().substring(0, 80);
                const ariaLabel = el.getAttribute('aria-label') || '';
                const displayText = text || ariaLabel;
                if (!displayText) return;
                if (result.links.some(l => l.text === displayText)) return;

                // 숨김 링크 필터 (접근성/스킵 네비게이션)
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                const isHidden = style.display === 'none'
                    || style.visibility === 'hidden'
                    || style.opacity === '0'
                    || rect.width === 0 || rect.height === 0
                    || rect.left < -100 || rect.top < -100;
                if (isHidden) return;

                // 스킵 네비게이션 텍스트 패턴 제외
                const skipPatterns = ['바로가기', '본문으로', '콘텐츠로', 'skip to', 'skip nav'];
                const lowerText = displayText.toLowerCase();
                if (skipPatterns.some(p => lowerText.includes(p))) return;

                result.links.push({
                    text: displayText, href: el.href,
                    ariaLabel: ariaLabel,
                    id: el.id || '',
                    frame: frameLabel
                });
            } catch(e) {}
        });

        return result;
    }

    // 메인 페이지
    const main = extractFromDoc(document, 'main');
    const result = {
        url: window.location.href,
        title: document.title,
        inputs: main.inputs,
        buttons: main.buttons,
        selects: main.selects,
        forms: main.forms,
        links: main.links,
        checkboxes: main.checkboxes
    };

    // iframe 탐색 (cross-origin 제외)
    document.querySelectorAll('iframe').forEach((iframe, idx) => {
        try {
            const iframeDoc = iframe.contentDocument || iframe.contentWindow?.document;
            if (iframeDoc) {
                const frameLabel = 'iframe_' + idx;
                const iframeData = extractFromDoc(iframeDoc, frameLabel);
                for (const key of Object.keys(iframeData)) {
                    for (const item of iframeData[key]) {
                        item.frame = frameLabel;
                        if (key === 'buttons') {
                            if (!result.buttons.some(b => b.text === item.text)) {
                                result.buttons.push(item);
                            }
                        } else {
                            result[key] = result[key] || [];
                            result[key].push(item);
                        }
                    }
                }
            }
        } catch(e) {}
    });

    return result;
}
"""


# ─── idx 기반 통합 인터랙션 요소 추출 (DOCX L3 설계) ──────────
# 모든 인터랙션 가능 요소에 idx 번호를 매겨 LLM이 번호로 선택 가능
IDX_EXTRACT_JS = """
() => {
    const sel = 'a, button, input, select, textarea, [role="button"], [onclick], [tabindex]';
    return Array.from(document.querySelectorAll(sel))
        .map((el, idx) => {
            const rect = el.getBoundingClientRect();
            if (rect.width === 0 || rect.height === 0) return null;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') return null;
            const img = el.querySelector("img");
            const svgTitle = el.querySelector("svg title");
            const text = (el.innerText || el.value || '').trim().substring(0, 50);
            const ariaLabel = el.getAttribute("aria-label") || '';
            // 스킵 네비게이션 제외
            const displayText = text || ariaLabel;
            const skipPatterns = ['바로가기', '본문으로', '콘텐츠로', 'skip to', 'skip nav'];
            if (skipPatterns.some(p => displayText.toLowerCase().includes(p))) return null;
            return {
                idx: idx,
                tag: el.tagName.toLowerCase(),
                type: el.type || '',
                id: el.id || '',
                name: el.name || '',
                text: text,
                aria_label: ariaLabel,
                title: el.getAttribute("title") || '',
                alt: img ? img.alt : '',
                img_src: img ? img.src.split("/").pop() : '',
                svg_title: svgTitle?.textContent || '',
                placeholder: el.placeholder || '',
                parent_text: (el.parentElement?.innerText || '').trim().substring(0, 30),
                readonly: el.readOnly || false,
                disabled: el.disabled || false
            };
        }).filter(Boolean);
}
"""


# ─── AgentBrowser: 지속 브라우저 세션 ─────────────────────────
class AgentBrowser:
    """
    에이전트 루프용 지속 브라우저 세션.
    브라우저를 한 번 열고, 단계별로 DOM 읽기 → 액션 실행을 반복한다.
    """

    def __init__(self):
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

    async def start(self):
        """브라우저 시작 (한국 로케일 + dialog 핸들러 + stealth + 봇 우회)"""
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=True,
            args=['--lang=ko-KR', '--ignore-certificate-errors',
                  '--disable-blink-features=AutomationControlled']
        )
        # User-Agent 랜덤 선택 (봇 감지 우회)
        ua = random.choice(USER_AGENTS)
        self._context = await self._browser.new_context(
            user_agent=ua,
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            viewport={"width": 1280, "height": 800},
            ignore_https_errors=True,   # 폐쇄망 자체 서명 인증서 대응 (#26)
            bypass_csp=True,            # CSP가 주입 스크립트 차단 방지 (#65)
            service_workers="block",     # SW 캐시로 인한 stale DOM 방지 (#66)
        )
        self._context.set_default_timeout(15000)
        self._context.set_default_navigation_timeout(30000)
        self._page = await self._context.new_page()
        await stealth.apply_stealth_async(self._page)

        # JS dialog (alert/confirm/prompt) 자동 수락 → 페이지 멈춤 방지
        self._page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))

        # navigator.webdriver 플래그 숨김
        await self._page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            window.chrome = {runtime: {}};
        """)

        print(f"[Agent] 브라우저 시작 (ko-KR, stealth, UA={ua[:50]}...)")

    async def close(self):
        """브라우저 종료"""
        try:
            if self._browser:
                await self._browser.close()
            if self._playwright:
                await self._playwright.stop()
        except Exception:
            pass
        print("[Agent] 브라우저 종료")

    async def goto(self, url: str, retries: int = 2):
        """페이지 이동 + 재시도 + 팝업 자동 닫기 (#36/#39)"""
        last_err = None
        for attempt in range(retries + 1):
            try:
                await self._page.goto(url, timeout=30000)
                await self._page.wait_for_load_state("domcontentloaded")
                await self._page.wait_for_timeout(2000)
                # 한국 사이트 팝업/오버레이 자동 닫기
                await self.dismiss_popups()
                print(f"[Agent] 페이지 이동: {url}")
                return
            except Exception as e:
                last_err = e
                print(f"[Agent] goto 실패 (시도 {attempt+1}/{retries+1}): {e}")
                if attempt < retries:
                    await self._page.wait_for_timeout(2000)
        print(f"[Agent] goto 최종 실패: {last_err}")
        raise last_err

    def get_url(self) -> str:
        """현재 URL"""
        return self._page.url

    async def read_dom(self, timeout: int = 10) -> dict:
        """현재 페이지의 DOM 추출 (전체 timeout초 제한)"""
        await self._page.wait_for_timeout(500)

        # 메인 페이지 DOM 추출 (timeout초 제한)
        try:
            elements = await asyncio.wait_for(
                self._page.evaluate(DOM_EXTRACT_JS), timeout=timeout)
        except asyncio.TimeoutError:
            print(f"[Agent] DOM 읽기 타임아웃 ({timeout}초), 빈 DOM 반환")
            return {"inputs": [], "buttons": [], "selects": [], "forms": [],
                    "links": [], "checkboxes": [], "actionable": []}

        # iframe 보충 (개별 3초 제한, 전체 최대 3개 프레임만)
        for i, frame in enumerate(self._page.frames[1:4], start=0):
            try:
                frame_elements = await asyncio.wait_for(
                    frame.evaluate(DOM_EXTRACT_JS), timeout=3)
                frame_label = f"iframe_{i}"
                for key in ["inputs", "buttons", "selects", "forms", "links", "checkboxes"]:
                    for item in frame_elements.get(key, []):
                        item["frame"] = frame_label
                        if key == "buttons":
                            if not any(b.get("text") == item.get("text") for b in elements.get(key, [])):
                                elements.setdefault(key, []).append(item)
                        else:
                            elements.setdefault(key, []).append(item)
            except Exception:
                pass

        # idx 기반 통합 인터랙션 요소 추출 (DOCX L3 설계)
        try:
            actionable = await asyncio.wait_for(
                self._page.evaluate(IDX_EXTRACT_JS), timeout=timeout)
            elements["actionable"] = actionable
        except Exception:
            elements["actionable"] = []

        btn_count = len(elements.get("buttons", []))
        input_count = len(elements.get("inputs", []))
        act_count = len(elements.get("actionable", []))
        print(f"[Agent] DOM 읽기: url={self._page.url}, buttons={btn_count}, inputs={input_count}, actionable={act_count}")
        return elements

    async def _find_frame(self, selector: str, timeout: int = 5000):
        """iframe 포함 모든 프레임에서 셀렉터 검색 (프레임 분리 자동 복구 #72)"""
        import time as _time
        deadline = _time.time() + timeout / 1000
        while True:
            for frame in self._page.frames:
                try:
                    el = await asyncio.wait_for(
                        frame.query_selector(selector), timeout=2)
                    if el:
                        try:
                            visible = await asyncio.wait_for(
                                el.is_visible(), timeout=2)
                            if visible:
                                return frame
                        except Exception:
                            pass
                except Exception as _fe:
                    _es = str(_fe).lower()
                    if "frame was detached" in _es or "context was destroyed" in _es:
                        await self._page.wait_for_timeout(500)
                        break  # 프레임 목록 재조회
                    continue
            if _time.time() >= deadline:
                break
            await self._page.wait_for_timeout(500)
        return self._page

    async def human_delay(self, min_ms: int = 100, max_ms: int = 500):
        """봇 감지 우회: 랜덤 딜레이 (인간 행동 시뮬레이션)"""
        delay = random.randint(min_ms, max_ms)
        await self._page.wait_for_timeout(delay)

    async def human_mouse_move(self, x: int, y: int, steps: int = 5):
        """봇 감지 우회: 자연스러운 마우스 커서 이동"""
        try:
            await self._page.mouse.move(x, y, steps=steps)
            await self.human_delay(50, 150)
        except Exception:
            pass

    async def human_click(self, selector: str, frame=None):
        """봇 감지 우회: 자연스러운 클릭 (마우스 이동 → 잠시 대기 → 클릭)"""
        target = frame or self._page
        try:
            el = target.locator(selector).first
            box = await el.bounding_box()
            if box:
                # 요소 중심으로 마우스 이동 (약간 랜덤 오프셋)
                cx = box["x"] + box["width"] / 2 + random.randint(-3, 3)
                cy = box["y"] + box["height"] / 2 + random.randint(-3, 3)
                await self.human_mouse_move(int(cx), int(cy))
            await el.click()
        except Exception:
            # fallback: 기본 클릭
            await target.click(selector)

    async def execute_actions(self, actions: list, credentials: dict = None):
        """
        액션 리스트 실행. 개별 액션 실패 시 로그 남기고 계속 진행.
        """
        username = credentials.get("username", "") if credentials else ""
        password = credentials.get("password", "") if credentials else ""

        for action in actions:
            act_type = action.get("action", "")
            selector = action.get("selector", "")
            raw_value = str(action.get("value", ""))
            comment = action.get("comment", "")

            if "SITE_ID" in raw_value or "site_id" in raw_value:
                actual_value = username
            elif "SITE_PW" in raw_value or "site_pw" in raw_value:
                actual_value = password
            else:
                actual_value = raw_value

            print(f"[Agent] 실행: {act_type} {selector} | {comment}")

            try:
                if act_type == "fill":
                    frame = await self._find_frame(selector)
                    # 기존 값 클리어 (triple-click + Backspace) (#54)
                    try:
                        await frame.click(selector, click_count=3, timeout=3000)
                        await self._page.keyboard.press("Backspace")
                        await self._page.wait_for_timeout(200)
                    except Exception:
                        pass
                    # fill 시도 → 실패하면 keyboard.type fallback (readonly 필드 대응)
                    try:
                        await frame.fill(selector, actual_value, timeout=10000)
                    except Exception:
                        print(f"[Agent] fill 실패, keyboard.type fallback: {selector}")
                        await frame.click(selector, timeout=5000)
                        await self._page.wait_for_timeout(300)
                        await self._page.keyboard.type(actual_value, delay=50)
                elif act_type == "type":
                    frame = await self._find_frame(selector)
                    # 기존 값 클리어 (triple-click + Backspace) (#78)
                    try:
                        await frame.click(selector, click_count=3, timeout=3000)
                        await self._page.keyboard.press("Backspace")
                        await self._page.wait_for_timeout(200)
                    except Exception:
                        pass
                    await frame.click(selector, timeout=10000)
                    await self._page.wait_for_timeout(300)
                    await self._page.keyboard.type(actual_value, delay=50)
                elif act_type == "click":
                    frame = await self._find_frame(selector)
                    # scroll into view 후 클릭 (화면 밖 요소 대응)
                    try:
                        el = frame.locator(selector).first
                        await el.scroll_into_view_if_needed(timeout=3000)
                    except Exception:
                        pass
                    await frame.click(selector, timeout=10000)
                elif act_type == "hover":
                    frame = await self._find_frame(selector)
                    await frame.hover(selector, timeout=10000)
                elif act_type == "check":
                    frame = await self._find_frame(selector)
                    await frame.locator(selector).first.check(timeout=10000)
                elif act_type == "uncheck":
                    frame = await self._find_frame(selector)
                    await frame.locator(selector).first.uncheck(timeout=10000)
                elif act_type == "click_text":
                    clicked = False
                    val = actual_value.strip()
                    # CSS :has-text() 용 이스케이프 (#77)
                    val_css = val.replace("\\", "\\\\").replace("'", "\\'")
                    # 1단계: get_by_text (텍스트 노드)
                    for frame in self._page.frames:
                        try:
                            el = frame.get_by_text(val, exact=False)
                            await el.first.wait_for(state="visible", timeout=3000)
                            await el.first.click()
                            clicked = True
                            break
                        except Exception:
                            continue
                    # 2단계: get_by_role (버튼/링크)
                    if not clicked:
                        for frame in self._page.frames:
                            for role in ["button", "link", "menuitem", "tab"]:
                                try:
                                    el = frame.get_by_role(role, name=val)
                                    await el.first.wait_for(state="visible", timeout=2000)
                                    await el.first.click()
                                    clicked = True
                                    break
                                except Exception:
                                    continue
                            if clicked:
                                break
                    # 3단계: CSS :has-text()
                    if not clicked:
                        for frame in self._page.frames:
                            try:
                                el = frame.locator(
                                    f"button:has-text('{val_css}'), "
                                    f"a:has-text('{val_css}'), "
                                    f"[role=button]:has-text('{val_css}'), "
                                    f"[role=tab]:has-text('{val_css}')"
                                ).first
                                await el.wait_for(state="visible", timeout=2000)
                                await el.click()
                                clicked = True
                                break
                            except Exception:
                                continue
                    # 4단계: force click (오버레이 우회)
                    if not clicked:
                        for frame in self._page.frames:
                            try:
                                el = frame.get_by_text(val, exact=False)
                                await el.first.click(force=True)
                                clicked = True
                                break
                            except Exception:
                                continue
                    if clicked:
                        print(f"[Agent] 텍스트 클릭 성공: '{val}'")
                    else:
                        print(f"[Agent] 텍스트 클릭 실패: '{val}'")
                elif act_type == "enter":
                    await self._page.keyboard.press("Enter")
                elif act_type == "select":
                    frame = await self._find_frame(selector)
                    # value 우선, 실패 시 label fallback (#61)
                    try:
                        await frame.select_option(selector, value=actual_value, timeout=10000)
                    except Exception:
                        await frame.select_option(selector, label=actual_value, timeout=10000)
                elif act_type == "wait":
                    await self._page.wait_for_timeout(
                        int(actual_value) if actual_value else 2000)
                elif act_type == "select_custom":
                    # 커스텀 드롭다운: 트리거 클릭 → 옵션 텍스트 클릭
                    frame = await self._find_frame(selector)
                    await frame.click(selector, timeout=10000)
                    await self._page.wait_for_timeout(500)
                    val = actual_value.strip()
                    option_loc = self._page.locator(
                        f"[data-value='{val}'], li:has-text('{val}'), "
                        f"button:has-text('{val}')"
                    ).first
                    await option_loc.click(timeout=5000)
                elif act_type == "upload":
                    # 파일 업로드 (#74)
                    try:
                        await self._page.locator("input[type='file']").set_input_files(actual_value)
                    except Exception:
                        async with self._page.expect_file_chooser() as fc_info:
                            frame = await self._find_frame(selector)
                            await frame.click(selector, timeout=10000)
                        fc = await fc_info.value
                        await fc.set_files(actual_value)
                elif act_type == "download":
                    # 파일 다운로드 (#75)
                    frame = await self._find_frame(selector)
                    async with self._page.expect_download() as dl_info:
                        await frame.click(selector, timeout=10000)
                    dl = await dl_info.value
                    await dl.save_as(f"downloads/{dl.suggested_filename}")
                    print(f"[Agent] 다운로드: {dl.suggested_filename}")
                elif act_type == "page_transition":
                    # 페이지 전환 대기 (#56)
                    await self.wait_for_transition()
                elif act_type == "dismiss_popups":
                    await self.dismiss_popups()
                elif act_type == "goto":
                    await self.goto(actual_value)  # 재시도+팝업닫기 포함

                # 봇 감지 우회: 액션 간 랜덤 딜레이
                await self.human_delay(200, 600)

            except Exception as e:
                print(f"[Agent] 액션 실패 (계속 진행): {act_type} {selector} → {e}")

    async def wait_for_transition(self, timeout: int = 15000):
        """페이지 전환 대기 (SSO/리다이렉트 등) - networkidle 미사용"""
        print("[Agent] 페이지 전환 대기...")
        await self._page.wait_for_timeout(2000)
        try:
            await self._page.wait_for_load_state("domcontentloaded", timeout=timeout)
        except Exception:
            pass
        # URL 변경 감지 (추가 대기)
        await self._page.wait_for_timeout(2000)
        print(f"[Agent] 전환 후 URL: {self._page.url}")

    async def dismiss_popups(self):
        """한국 사이트 공통 팝업/오버레이/쿠키동의 닫기 (#49)"""
        close_selectors = [
            "button:has-text('닫기')", "a:has-text('닫기')",
            "button:has-text('확인')", "button:has-text('동의')",
            "button:has-text('모두 동의')", "button:has-text('전체 동의')",
            "button:has-text('Accept')", "button:has-text('Allow')",
            ".btn_close", ".btn-close", "[class*=popup_close]",
            ".layer_popup .close", ".layer_ad .close",
            "img[alt='닫기']", "img[alt='close']",
            ".ico_close", ".icon_close",
            "[class*=cookie] button", "[class*=consent] button",
            "[class*=privacy] button",
        ]
        dismissed = 0
        for sel in close_selectors:
            try:
                els = await self._page.locator(sel).all()
                for el in els:
                    if await el.is_visible():
                        await el.click(timeout=2000)
                        await self._page.wait_for_timeout(300)
                        dismissed += 1
            except Exception:
                continue
        if dismissed:
            print(f"[Agent] 팝업 {dismissed}개 닫음")

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *args):
        await self.close()


# ─── 기존 read_dom (단발성, 하위호환) ─────────────────────────
async def read_dom(url: str, wait_selector: str = None) -> dict:
    """단발성 DOM 읽기 (기존 호환)"""
    async with AgentBrowser() as agent:
        await agent.goto(url)
        if wait_selector:
            await agent._page.wait_for_selector(wait_selector, timeout=10000)
        return await agent.read_dom()


# 테스트용 실행
if __name__ == "__main__":
    import sys

    url = sys.argv[1] if len(sys.argv) > 1 else "https://naver.com"
    result = asyncio.run(read_dom(url))
    print(json.dumps(result, ensure_ascii=False, indent=2))
