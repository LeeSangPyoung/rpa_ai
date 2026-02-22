# Playwright-Based Web RPA: Comprehensive Failure Patterns and Best Practices

> Compiled: 2026-02-21
> Scope: Playwright (Python) for RPA code generation systems
> Context: Template-based code generation with LLM JSON action arrays

---

## Table of Contents

1. [Element Interaction Failures](#1-element-interaction-failures)
2. [Login Automation Patterns](#2-login-automation-patterns)
3. [Navigation and Timing](#3-navigation-and-timing)
4. [Form Interaction](#4-form-interaction)
5. [Popups, Alerts, and New Tabs](#5-popups-alerts-and-new-tabs)
6. [Code Generation Robustness](#6-code-generation-robustness)
7. [Korean Website Specifics](#7-korean-website-specifics)
8. [RPA Agent Architecture Recommendations](#8-rpa-agent-architecture-recommendations)

---

## 1. Element Interaction Failures

### 1.1 Elements Cannot Be Found

#### Problem: Shadow DOM
- Modern web components encapsulate their DOM inside shadow roots
- Standard CSS selectors cannot pierce shadow boundaries
- Closed shadow DOM is completely inaccessible from outside

**Solutions:**
```python
# Playwright pierces OPEN shadow DOM by default with locators
page.locator("my-component >> .inner-button").click()

# Use the >>> shadow piercing combinator for CSS selectors
page.locator("my-custom-element >>> .inner-button").click()

# Role-based locators traverse shadow roots automatically
page.get_by_role("button", name="Submit").click()

# For closed shadow DOM, use page.evaluate() as last resort
page.evaluate("""
    const host = document.querySelector('my-component');
    // Note: Only works if you have a reference through JS
    host.shadowRoot.querySelector('.inner-button').click();
""")
```

**RPA Agent Recommendation:**
- Prefer `get_by_role()` and `get_by_text()` -- these pierce open shadow DOM automatically
- If a selector fails, add a fallback that tries `page.evaluate()` with `document.querySelector().shadowRoot`
- For closed shadow DOM: there is NO reliable workaround; log it as an unsupported scenario

#### Problem: Lazy Loading / Dynamic Content
- Elements do not exist in DOM until user scrolls or triggers an event
- SPAs load components asynchronously after initial render
- Intersection Observer-based lazy loading delays element insertion

**Solutions:**
```python
# Wait for specific element to appear (not just page load)
page.locator("#dynamic-element").wait_for(state="visible", timeout=15000)

# Scroll to trigger lazy loading
page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
await page.wait_for_timeout(1000)  # Allow content to load

# Wait for a specific network response that loads the content
with page.expect_response("**/api/data*") as response_info:
    page.locator("#load-more").click()
response = response_info.value

# For infinite scroll: scroll-and-wait loop
prev_height = 0
while True:
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(2000)
    new_height = page.evaluate("document.body.scrollHeight")
    if new_height == prev_height:
        break
    prev_height = new_height
```

#### Problem: Dynamic IDs and CSS Classes
- React/Vue/Angular generate hash-based class names (e.g., `.btn_a3x7k2`)
- IDs may be auto-generated and change on each render or deploy
- CSS-in-JS solutions produce non-deterministic class names

**Solutions:**
```python
# AVOID: Brittle selectors
page.click(".btn_a3x7k2")  # WILL BREAK on next deploy

# PREFER: Semantic selectors (in order of preference)
page.get_by_role("button", name="Submit")          # 1st: ARIA roles
page.get_by_text("Submit")                          # 2nd: Visible text
page.get_by_label("Email address")                  # 3rd: Form labels
page.get_by_test_id("submit-btn")                   # 4th: data-testid
page.locator("[name='email']")                      # 5th: name attribute
page.locator("form >> button[type='submit']")       # 6th: Structural CSS
```

#### Problem: SPA Routing (No Full Page Reload)
- React Router, Vue Router, etc. change URL without page reload
- DOM is replaced dynamically; old elements become stale
- `page.goto()` may not trigger for internal navigation

**Solutions:**
```python
# Wait for URL change after SPA navigation
page.wait_for_url("**/dashboard", timeout=10000)

# Wait for specific content to appear (more reliable)
page.locator("h1:has-text('Dashboard')").wait_for(state="visible")

# Wait for both URL and content
page.wait_for_url("**/dashboard")
page.locator("[data-page='dashboard']").wait_for(state="attached")
```

### 1.2 Elements Covered by Overlays

#### Problem: Cookie Banners, Modals, Popups
- Cookie consent banners cover entire viewport
- Marketing modals appear on first visit
- Notification permission prompts block interaction
- Chat widgets overlap with target elements

**Solutions:**
```python
# Strategy 1: Use addLocatorHandler (Playwright 1.42+) -- RECOMMENDED
# This automatically handles overlays whenever they appear
page.add_locator_handler(
    page.get_by_role("button", name="Accept cookies"),
    lambda locator: locator.click()
)

# Strategy 2: Pre-set cookies to skip consent banner
context.add_cookies([{
    "name": "cookie_consent",
    "value": "accepted",
    "domain": ".example.com",
    "path": "/"
}])

# Strategy 3: Try-dismiss helper before critical actions
async def dismiss_overlays(page):
    """Attempt to close common overlay patterns."""
    overlay_selectors = [
        # Cookie banners
        'button:has-text("Accept")',
        'button:has-text("동의")',
        'button:has-text("확인")',
        '[id*="cookie"] button',
        '[class*="cookie"] button',
        '[class*="consent"] button',
        # Close buttons
        '[aria-label="Close"]',
        '[aria-label="닫기"]',
        'button.close',
        '.modal-close',
    ]
    for sel in overlay_selectors:
        try:
            el = page.locator(sel).first
            if await el.is_visible(timeout=1000):
                await el.click()
                await page.wait_for_timeout(500)
        except:
            continue

# Strategy 4: Remove overlay from DOM
page.evaluate("""
    document.querySelectorAll('[class*="overlay"], [class*="modal-backdrop"]')
        .forEach(el => el.remove());
""")

# Strategy 5: Force click (bypasses overlay check)
page.locator("#target-button").click(force=True)
```

**RPA Agent Recommendation:**
- Register `addLocatorHandler` at browser launch for common Korean overlay patterns
- Keep a configurable list of overlay dismiss selectors per site
- Use `force=True` as a last-resort fallback (already implemented in `click_text` method 4)

### 1.3 Iframe Handling Edge Cases

#### Problem: Cross-Origin Iframes
- Same-origin policy restricts direct access to cross-origin iframe content
- Login forms frequently embedded in cross-origin iframes (Naver, Kakao, etc.)

**Solutions:**
```python
# frame_locator() -- waits for iframe and provides scoped access
login_frame = page.frame_locator("#login-iframe")
login_frame.locator("#id").fill("username")

# page.frame() -- access by name or URL pattern
frame = page.frame(name="loginFrame")
frame = page.frame(url="**/login/**")

# Current implementation: find_frame() searches all frames (GOOD)
# Enhancement: Add URL-pattern based frame detection
def find_frame_by_url(page, url_pattern, timeout=15000):
    """Find frame by URL pattern (for cross-origin iframes)."""
    import re
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        for frame in page.frames:
            if re.search(url_pattern, frame.url):
                return frame
        page.wait_for_timeout(500)
    raise Exception(f"Frame with URL pattern '{url_pattern}' not found")
```

#### Problem: Nested Iframes
- Iframe inside an iframe (common in Korean portal widgets)
- Each level requires separate frame access

**Solutions:**
```python
# Chain frame_locator for nested iframes
outer = page.frame_locator("#outer-frame")
inner = outer.frame_locator("#inner-frame")
inner.locator("#target").click()

# Iterative approach for dynamic nesting
def find_element_in_frames(page, selector, max_depth=5):
    """Recursively search through nested frames."""
    def search_frame(frame, depth=0):
        if depth > max_depth:
            return None
        try:
            el = frame.query_selector(selector)
            if el and el.is_visible():
                return frame
        except:
            pass
        for child_frame in frame.child_frames:
            result = search_frame(child_frame, depth + 1)
            if result:
                return result
        return None
    return search_frame(page.main_frame)
```

#### Problem: Dynamically Loaded Iframes
- Iframe inserted into DOM after user action (e.g., clicking "Login")
- Iframe `src` changes dynamically
- Iframe removed and re-created during flow

**Solutions:**
```python
# Wait for iframe to appear, then access it
page.locator("iframe#login-frame").wait_for(state="attached", timeout=10000)
frame = page.frame_locator("iframe#login-frame")

# Wait for frame to have content loaded
page.wait_for_function("""
    () => {
        const iframe = document.querySelector('iframe#login-frame');
        return iframe && iframe.contentDocument &&
               iframe.contentDocument.readyState === 'complete';
    }
""", timeout=15000)
```

### 1.4 Invisible Elements Blocking Interaction

#### Problem: Hidden Overlays, Zero-Opacity Elements
- Elements with `opacity: 0` or `visibility: hidden` still occupy space
- Transparent overlays (z-index tricks) block clicks
- Off-screen elements (position: absolute with negative coordinates)

**Solutions:**
```python
# Detect invisible blockers
blocking_elements = page.evaluate("""
    () => {
        const target = document.querySelector('#my-button');
        const rect = target.getBoundingClientRect();
        const centerX = rect.left + rect.width / 2;
        const centerY = rect.top + rect.height / 2;
        const topEl = document.elementFromPoint(centerX, centerY);
        if (topEl !== target && !target.contains(topEl)) {
            return {
                blocking: true,
                blocker: topEl.tagName + '.' + topEl.className,
                blockerRect: topEl.getBoundingClientRect()
            };
        }
        return { blocking: false };
    }
""")

# Remove invisible blockers
page.evaluate("""
    document.querySelectorAll('[style*="opacity: 0"], [style*="visibility: hidden"]')
        .forEach(el => {
            const rect = el.getBoundingClientRect();
            if (rect.width > 100 && rect.height > 100) {
                el.remove();  // Only remove large invisible elements
            }
        });
""")

# Scroll element into view before clicking
page.locator("#target").scroll_into_view_if_needed()
page.locator("#target").click()
```

---

## 2. Login Automation Patterns

### 2.1 Korean Website Login Patterns

#### Naver (naver.com)
**Characteristics:**
- Login form is inside an iframe (cross-origin: `nid.naver.com`)
- Password field is `readonly` -- `fill()` does NOT work
- Uses custom event listeners that require realistic keyboard input
- Has anti-bot CAPTCHA that triggers on suspicious behavior
- IP-based rate limiting and device fingerprinting

**Working Pattern (verified):**
```python
# 1. Navigate to Naver login page
page.goto("https://nid.naver.com/nidlogin.login")
page.wait_for_load_state("domcontentloaded")
page.wait_for_timeout(2000)

# 2. Find the login frame (if on main page)
# On direct login URL, elements are in main frame

# 3. ID field -- may work with fill() or may need type()
id_field = page.locator("#id")
id_field.click()
page.keyboard.type(site_id, delay=50)  # delay=50 is CRITICAL

# 4. Password field -- MUST use keyboard.type() (readonly)
pw_field = page.locator("#pw")
pw_field.click()
page.wait_for_timeout(300)
page.keyboard.type(site_pw, delay=50)  # delay=50 is CRITICAL

# 5. Submit
page.keyboard.press("Enter")
```

**Key Gotchas:**
- `delay=50` in `keyboard.type()` is MANDATORY -- Naver detects instant typing as bot
- `fill()` on password field silently fails (no error, but field stays empty)
- Direct URL `nid.naver.com/nidlogin.login` avoids iframe complexity
- CAPTCHA may appear after repeated attempts; no reliable automation workaround

#### Kakao (accounts.kakao.com)
**Characteristics:**
- Uses a custom login widget with iframe
- Email/password split into separate pages (step-by-step flow)
- Heavy anti-bot detection with reCAPTCHA
- OAuth popup window for third-party Kakao login

**Working Pattern:**
```python
page.goto("https://accounts.kakao.com/login")
page.wait_for_load_state("domcontentloaded")

# Email step
page.locator("[name='loginId']").fill(email)
page.locator("button[type='submit']").click()
page.wait_for_timeout(2000)

# Password step (new page or dynamic load)
page.locator("[name='password']").fill(password)
page.locator("button[type='submit']").click()
```

#### Nate (nate.com)
**Characteristics:**
- Login form in main page (no iframe complexity)
- Password field is readonly -- MUST use keyboard.type()
- Older DOM structure, more predictable selectors
- Lighter anti-bot detection compared to Naver

**Working Pattern (verified in existing codebase):**
```python
page.goto("https://www.nate.com")
page.wait_for_load_state("domcontentloaded")

# ID field
_f = find_frame(page, "#id_input")
_f.fill("#id_input", site_id)

# Password field (readonly)
_f = find_frame(page, "#pw_input")
_f.click("#pw_input")
page.wait_for_timeout(300)
page.keyboard.type(site_pw, delay=50)

# Submit
page.keyboard.press("Enter")
```

#### Daum (daum.net)
**Characteristics:**
- Redirects to Kakao login (merged authentication system)
- Same patterns as Kakao accounts login
- URL redirect chain: daum.net -> accounts.kakao.com

### 2.2 SSO/OAuth Redirects

#### Problem: Multi-Step Redirect Flows
- Google OAuth: opens popup window, not same-tab navigation
- Facebook Login: popup with variable URL patterns
- Apple Sign-In: popup with specific frame structure
- Kakao OAuth: popup window for third-party sites

**Solutions:**
```python
# Google OAuth in popup
with page.expect_popup() as popup_info:
    page.locator("button:has-text('Sign in with Google')").click()
google_page = popup_info.value

# Wait for Google login form to load
google_page.wait_for_load_state("domcontentloaded")
google_page.locator("[type='email']").fill("user@gmail.com")
google_page.locator("#identifierNext").click()
google_page.wait_for_timeout(2000)
google_page.locator("[type='password']").fill("password")
google_page.locator("#passwordNext").click()

# Popup auto-closes; control returns to main page
page.wait_for_load_state("networkidle")

# SSO same-tab redirect
page.locator("button:has-text('SSO Login')").click()
# Wait for redirect to SSO provider
page.wait_for_url("**/sso/login**", timeout=10000)
# Fill SSO credentials
page.locator("#username").fill("user")
page.locator("#password").fill("pass")
page.locator("button[type='submit']").click()
# Wait for redirect back to original site
page.wait_for_url("**/dashboard**", timeout=15000)
```

**RPA Agent Recommendation:**
- Token/cookie injection is preferable to automating OAuth UI
- If the user has already authenticated manually, save `storageState` and reuse it
- For Google OAuth specifically: consider using API tokens instead of UI automation

### 2.3 2FA/MFA Flows

#### Problem: Time-Based OTP
- TOTP codes change every 30 seconds
- User must provide the TOTP secret key for automation
- SMS-based 2FA requires manual intervention

**Solutions:**
```python
# TOTP automation (requires storing the TOTP secret)
import pyotp

totp = pyotp.TOTP("BASE32_SECRET_KEY")
otp_code = totp.now()

page.locator("#otp-input").fill(otp_code)
page.locator("button[type='submit']").click()

# SMS 2FA: Wait for manual input (with timeout)
# This is a fundamental limitation -- automation cannot read SMS
print("SMS verification code required. Waiting 60 seconds...")
page.wait_for_url("**/dashboard**", timeout=60000)

# App-based push notification (e.g., banking apps)
# Wait for user to approve on their phone
print("Please approve the push notification on your device...")
page.wait_for_url("**/approved**", timeout=120000)
```

**RPA Agent Recommendation:**
- For TOTP: Add TOTP secret storage alongside credentials
- For SMS: Implement a "wait for user" step with configurable timeout
- For push notifications: Already handled in existing codebase (wait steps)
- Session persistence: After successful 2FA, save browser state to avoid re-authentication

### 2.4 Anti-Bot Detection and Stealth

#### What Gets Detected
1. `navigator.webdriver` property set to `true`
2. `HeadlessChrome` in User-Agent string
3. Chrome DevTools Protocol (CDP) fingerprint
4. Missing browser plugins/extensions that real browsers have
5. Canvas/WebGL fingerprint anomalies
6. Behavioral analysis: instant typing, perfect mouse movements, no scrolling
7. TLS fingerprint differences between headless and real browsers
8. Missing `window.chrome` runtime object

#### playwright-stealth v2 Configuration
```python
from playwright_stealth import Stealth

# Basic stealth application
stealth = Stealth()
await stealth.apply_stealth_async(page)

# Custom configuration
stealth = Stealth(
    navigator_languages_override=["ko-KR", "ko", "en-US", "en"],
    init_scripts_only=False  # Apply full stealth
)
# Apply to entire context (not just page)
await stealth.apply_stealth_async(context)
```

#### Additional Stealth Measures
```python
# 1. Use non-headless mode for maximum stealth
browser = p.chromium.launch(
    headless=False,
    args=[
        "--disable-blink-features=AutomationControlled",
        "--disable-features=IsolateOrigins,site-per-process",
    ]
)

# 2. Set realistic viewport and user agent
context = browser.new_context(
    viewport={"width": 1920, "height": 1080},
    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
               "AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/120.0.0.0 Safari/537.36",
    locale="ko-KR",
    timezone_id="Asia/Seoul",
)

# 3. Human-like behavior injection
import random

async def human_delay():
    """Random delay between 100-500ms to mimic human timing."""
    await page.wait_for_timeout(random.randint(100, 500))

async def human_type(page, text, selector=None):
    """Type with variable delay per character."""
    if selector:
        await page.click(selector)
        await human_delay()
    for char in text:
        await page.keyboard.type(char, delay=random.randint(30, 100))

# 4. Mouse movement simulation
async def human_click(page, selector):
    """Click with realistic mouse movement."""
    el = page.locator(selector)
    box = await el.bounding_box()
    if box:
        # Move to element with some randomness
        x = box["x"] + box["width"] * random.uniform(0.3, 0.7)
        y = box["y"] + box["height"] * random.uniform(0.3, 0.7)
        await page.mouse.move(x, y, steps=random.randint(5, 15))
        await human_delay()
        await page.mouse.click(x, y)
```

**What Stealth CANNOT Do:**
- Bypass CAPTCHA challenges (reCAPTCHA v3, hCaptcha, etc.)
- Defeat IP-based rate limiting (need proxy rotation)
- Pass advanced behavioral analysis on banking sites
- Bypass device fingerprinting on sites that require registered devices

### 2.5 Session Management After Login

```python
# Save authenticated session state
storage = await context.storage_state(path="auth_state.json")

# Reuse in future sessions
context = browser.new_context(storage_state="auth_state.json")

# Cookie-based session persistence
cookies = await context.cookies()
# Save cookies to database/file for later reuse

# Check if session is still valid before proceeding
async def is_logged_in(page) -> bool:
    """Check login status by looking for user-specific elements."""
    try:
        await page.locator("[class*='user-name'], [class*='logout']").wait_for(
            state="visible", timeout=5000
        )
        return True
    except:
        return False

# Session refresh pattern
async def ensure_authenticated(page, login_func):
    """Login only if session has expired."""
    if not await is_logged_in(page):
        await login_func(page)
```

---

## 3. Navigation and Timing

### 3.1 SPA Page Transitions

#### Problem: React/Vue/Angular Navigation Without Full Reload
- `page.wait_for_load_state("load")` never fires on SPA navigation
- `networkidle` is unreliable: may resolve too early or hang indefinitely
- URL changes via History API do not trigger navigation events

**Solutions:**
```python
# BEST: Wait for specific UI element that indicates page loaded
page.locator("h1:has-text('Dashboard')").wait_for(state="visible", timeout=10000)

# GOOD: Wait for URL change
page.wait_for_url("**/dashboard/**", timeout=10000)

# GOOD: Wait for specific network response
with page.expect_response("**/api/dashboard/data") as resp:
    page.locator("a[href='/dashboard']").click()

# OK: domcontentloaded + selector wait (current approach)
page.wait_for_load_state("domcontentloaded")
page.locator("#main-content").wait_for(state="visible")

# AVOID: networkidle (unreliable for SPAs)
# page.wait_for_load_state("networkidle")  # DO NOT USE

# AVOID: Fixed timeouts as sole wait mechanism
# page.wait_for_timeout(5000)  # FRAGILE
```

**React-Specific Hydration Issue:**
```python
# React hydrates after initial render, re-attaching event listeners
# Clicking before hydration = click does nothing

# Solution: Wait for React-specific hydration signals
page.wait_for_function("""
    () => {
        // Check for React fiber root (indicates hydration complete)
        const root = document.getElementById('root') ||
                     document.getElementById('__next');
        return root && root._reactRootContainer !== undefined;
    }
""", timeout=10000)
```

### 3.2 Dynamic Content Loading

#### Infinite Scroll
```python
async def scroll_and_load(page, max_scrolls=20, wait_ms=2000):
    """Scroll to bottom and wait for new content to load."""
    prev_count = 0
    for i in range(max_scrolls):
        # Scroll to bottom
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(wait_ms)

        # Check if new items loaded
        current_count = page.locator(".item-class").count()
        if current_count == prev_count:
            break  # No new content loaded
        prev_count = current_count
    return prev_count
```

#### AJAX Content
```python
# Wait for specific AJAX response
with page.expect_response(lambda r: "/api/" in r.url and r.status == 200):
    page.locator("#load-data").click()

# Wait for loading spinner to disappear
page.locator(".loading-spinner").wait_for(state="hidden", timeout=15000)

# Wait for content container to have children
page.wait_for_function("""
    () => document.querySelector('#content-list').children.length > 0
""", timeout=15000)
```

### 3.3 Redirect Chains

```python
# Handle multi-step redirects
page.goto("https://example.com/login", wait_until="domcontentloaded")
# May redirect: login -> sso -> callback -> dashboard
page.wait_for_url("**/dashboard**", timeout=30000)

# Track redirect chain for debugging
page.on("response", lambda response: print(
    f"  [{response.status}] {response.url}"
    if response.status in (301, 302, 303, 307, 308)
    else None
))
```

### 3.4 Recommended Wait Strategy (Priority Order)

| Priority | Strategy | When to Use |
|----------|----------|-------------|
| 1 | `locator.wait_for(state="visible")` | Know the target element |
| 2 | `page.wait_for_url()` | URL changes predictably |
| 3 | `page.expect_response()` | Know the API endpoint |
| 4 | `page.wait_for_load_state("domcontentloaded")` | Full page navigation |
| 5 | `page.wait_for_function()` | Complex conditions |
| 6 | `page.wait_for_timeout()` | LAST RESORT only |

**NEVER use as sole wait strategy:**
- `networkidle` -- hangs on long-polling, SSE, WebSocket connections
- Fixed `wait_for_timeout` without any condition check

---

## 4. Form Interaction

### 4.1 Auto-fill vs Manual Typing

#### When fill() Works
- Standard `<input>` elements without custom event handlers
- Elements without `readonly` attribute
- Elements that accept programmatic value changes

#### When keyboard.type() is Required
- `readonly` input fields (e.g., Naver, Nate password fields)
- Inputs with custom JavaScript event listeners
- Fields that validate on `keydown`/`keyup` events
- Anti-bot protected fields

```python
# Decision logic for RPA agent
async def smart_input(page, selector, value):
    """Try fill() first, fallback to keyboard.type()."""
    el = page.locator(selector)

    # Check if readonly
    is_readonly = await el.evaluate("el => el.readOnly || el.disabled")

    if is_readonly:
        await el.click()
        await page.wait_for_timeout(300)
        await page.keyboard.type(value, delay=50)
    else:
        try:
            await el.fill(value)
            # Verify the value was actually set
            actual = await el.input_value()
            if actual != value:
                # fill() silently failed, use type()
                await el.click()
                await el.press("Control+a")
                await page.keyboard.type(value, delay=50)
        except:
            await el.click()
            await page.wait_for_timeout(300)
            await page.keyboard.type(value, delay=50)
```

### 4.2 Dropdown / Select Elements

#### Native `<select>` Elements
```python
# Standard select
page.select_option("#country", value="KR")
page.select_option("#country", label="South Korea")
page.select_option("#country", index=5)

# Multi-select
page.select_option("#tags", value=["tag1", "tag2"])
```

#### Custom Dropdown Widgets (React Select, Material UI, etc.)
```python
# Pattern: Click to open -> Wait for options -> Click option
async def select_custom_dropdown(page, trigger_selector, option_text):
    """Handle non-native custom dropdown components."""
    # Open dropdown
    await page.locator(trigger_selector).click()
    await page.wait_for_timeout(500)

    # Wait for dropdown options to appear
    # Common patterns for option containers
    option_selectors = [
        f"[role='option']:has-text('{option_text}')",
        f"[role='listbox'] >> text='{option_text}'",
        f".dropdown-menu >> text='{option_text}'",
        f"[class*='option']:has-text('{option_text}')",
        f"li:has-text('{option_text}')",
    ]

    for sel in option_selectors:
        try:
            opt = page.locator(sel).first
            if await opt.is_visible(timeout=2000):
                await opt.click()
                return True
        except:
            continue

    # Fallback: Type to search and select
    await page.keyboard.type(option_text)
    await page.wait_for_timeout(500)
    await page.keyboard.press("Enter")
    return True
```

### 4.3 Radio Buttons and Checkboxes

```python
# Native checkbox
page.locator("#agree-terms").check()
page.locator("#agree-terms").uncheck()

# Verify state
is_checked = page.locator("#agree-terms").is_checked()

# Custom checkbox (styled with CSS, actual input hidden)
# Click the visible label instead
page.locator("label[for='agree-terms']").click()

# Radio button
page.locator("input[name='gender'][value='male']").check()

# Custom radio group
page.locator("[role='radio'][value='option1']").click()
```

### 4.4 File Upload

```python
# Standard file input
page.locator("input[type='file']").set_input_files("/path/to/file.pdf")

# Multiple files
page.locator("input[type='file']").set_input_files([
    "/path/to/file1.pdf",
    "/path/to/file2.pdf",
])

# Hidden file input (triggered by button click)
with page.expect_file_chooser() as fc_info:
    page.locator("#upload-button").click()
file_chooser = fc_info.value
file_chooser.set_files("/path/to/file.pdf")

# Drag-and-drop upload area
# Use set_input_files on the hidden input, not the drop zone
page.locator("input[type='file']").set_input_files(
    "/path/to/file.pdf",
    no_wait_after=True  # Some uploads have delayed processing
)
```

### 4.5 Date Pickers

#### Native HTML Date Input
```python
# Direct fill (format: YYYY-MM-DD)
page.locator("input[type='date']").fill("2026-02-21")
```

#### Custom Calendar Widgets
```python
async def select_date_from_picker(page, trigger_sel, year, month, day):
    """Navigate a custom calendar widget to select a date."""
    # Open calendar
    await page.locator(trigger_sel).click()
    await page.wait_for_timeout(500)

    # Navigate to correct month/year
    # Common pattern: header shows "February 2026", with < > arrows
    while True:
        header = await page.locator(".calendar-header, [class*='month-year']").text_content()
        current_month = header.strip()
        target = f"{year}-{month:02d}"
        if target in current_month or f"{month}월 {year}" in current_month:
            break
        await page.locator("[class*='next'], button:has-text('>')").click()
        await page.wait_for_timeout(300)

    # Click the day
    await page.locator(f"[class*='day']:has-text('{day}')").click()

# Alternative: Direct input manipulation
page.evaluate("""
    (dateStr) => {
        const input = document.querySelector('#date-input');
        const nativeInputValueSetter = Object.getOwnPropertyDescriptor(
            window.HTMLInputElement.prototype, 'value'
        ).set;
        nativeInputValueSetter.call(input, dateStr);
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
    }
""", "2026-02-21")
```

### 4.6 Rich Text Editors (WYSIWYG, contenteditable)

```python
# contenteditable elements -- fill() works
page.locator("[contenteditable='true']").fill("Hello World")

# TinyMCE (iframe-based)
frame = page.frame_locator("#tinymce_ifr")
frame.locator("body#tinymce").fill("Hello World")

# CKEditor
page.locator(".ck-editor__main [contenteditable='true']").fill("Hello World")

# Quill
page.locator(".ql-editor").fill("Hello World")

# If fill() does not work, use keyboard
page.locator("[contenteditable='true']").click()
page.keyboard.type("Hello World")

# Insert HTML content
page.evaluate("""
    document.querySelector('[contenteditable]').innerHTML = '<p>Hello <b>World</b></p>';
    // Trigger change events
    document.querySelector('[contenteditable]').dispatchEvent(
        new Event('input', { bubbles: true })
    );
""")
```

---

## 5. Popups, Alerts, and New Tabs

### 5.1 JavaScript Dialogs (alert/confirm/prompt)

```python
# IMPORTANT: Register handler BEFORE the action that triggers the dialog
# Playwright auto-dismisses dialogs by default

# Accept all dialogs
page.on("dialog", lambda dialog: dialog.accept())

# Custom dialog handling
def handle_dialog(dialog):
    if dialog.type == "alert":
        print(f"Alert: {dialog.message}")
        dialog.accept()
    elif dialog.type == "confirm":
        dialog.accept()  # or dialog.dismiss() for "Cancel"
    elif dialog.type == "prompt":
        dialog.accept("user input text")
    elif dialog.type == "beforeunload":
        dialog.accept()  # Prevent "Leave page?" dialog

page.on("dialog", handle_dialog)

# For async Python
async def handle_dialog_async(dialog):
    await dialog.accept()

page.on("dialog", lambda dialog: asyncio.ensure_future(handle_dialog_async(dialog)))
```

**Critical RPA Agent Issue:**
- If dialog handler is NOT registered and a dialog appears, the page freezes
- Always register a default dialog handler at browser launch
- In generated code template, add `page.on("dialog", ...)` in the setup block

### 5.2 New Tab / Window Handling

```python
# Capture new tab opened by link click
with page.expect_popup() as popup_info:
    page.locator("a[target='_blank']").click()
new_page = popup_info.value
await new_page.wait_for_load_state("domcontentloaded")
# Interact with new page
print(f"New tab URL: {new_page.url}")
# Close new tab and return to original
await new_page.close()

# Handle window.open() popup
with page.expect_popup() as popup_info:
    page.evaluate("window.open('https://example.com')")
popup = popup_info.value

# Multiple new tabs: track all pages in context
context.on("page", lambda page: print(f"New page: {page.url}"))
```

### 5.3 File Downloads

```python
# Wait for download to start
with page.expect_download() as download_info:
    page.locator("#download-btn").click()
download = download_info.value

# Save to specific path
download.save_as("/path/to/downloads/" + download.suggested_filename)

# Download that opens in new tab
with page.expect_popup() as popup_info:
    page.locator("#download-link").click()
new_page = popup_info.value
with new_page.expect_download() as download_info:
    pass  # Download may start automatically
download = download_info.value
download.save_as("/path/to/file.pdf")
```

### 5.4 Cookie Consent Banners (Comprehensive)

```python
# Centralized overlay handler for RPA agent
KOREAN_CONSENT_PATTERNS = [
    # Korean text patterns
    'button:has-text("동의합니다")',
    'button:has-text("동의")',
    'button:has-text("확인")',
    'button:has-text("닫기")',
    'button:has-text("모두 동의")',
    '[class*="agree"] button',
    # Common English patterns
    'button:has-text("Accept")',
    'button:has-text("Accept All")',
    'button:has-text("OK")',
    'button:has-text("Got it")',
    'button:has-text("I agree")',
    # Generic close patterns
    '[aria-label="Close"]',
    '[aria-label="닫기"]',
    'button.close',
    '.popup-close',
    '#close-button',
]

async def handle_consent_banners(page, timeout=2000):
    """Dismiss all consent/cookie/popup banners."""
    for selector in KOREAN_CONSENT_PATTERNS:
        try:
            el = page.locator(selector).first
            if await el.is_visible(timeout=timeout):
                await el.click()
                await page.wait_for_timeout(300)
                return True
        except:
            continue
    return False
```

---

## 6. Code Generation Robustness

### 6.1 Resilient Selector Strategy

**Selector Priority (from most to least resilient):**

| Priority | Selector Type | Example | Resilience |
|----------|--------------|---------|------------|
| 1 | data-testid | `[data-testid="submit"]` | Very High |
| 2 | Role + name | `role=button[name="Submit"]` | Very High |
| 3 | Label | `label:has-text("Email")` | High |
| 4 | Visible text | `text="Submit"` | High |
| 5 | name attribute | `[name="email"]` | Medium-High |
| 6 | Stable ID | `#login-form` | Medium |
| 7 | Semantic structure | `form >> button[type="submit"]` | Medium |
| 8 | ARIA attributes | `[aria-label="Search"]` | Medium |
| 9 | CSS class | `.btn-primary` | Low |
| 10 | XPath | `//div[3]/form/button` | Very Low |

**RPA Agent Implementation:**
```python
def generate_resilient_selector(element_info: dict) -> list:
    """Generate ordered list of selector fallbacks for an element."""
    selectors = []

    # Priority 1: data-testid
    if element_info.get("data_testid"):
        selectors.append(f"[data-testid='{element_info['data_testid']}']")

    # Priority 2: Role + accessible name
    if element_info.get("role") and element_info.get("name"):
        selectors.append(f"role={element_info['role']}[name='{element_info['name']}']")

    # Priority 3: Label association
    if element_info.get("label"):
        selectors.append(f"label:has-text('{element_info['label']}')")

    # Priority 4: Visible text
    if element_info.get("text"):
        selectors.append(f"text='{element_info['text']}'")

    # Priority 5: name attribute
    if element_info.get("attr_name"):
        selectors.append(f"[name='{element_info['attr_name']}']")

    # Priority 6: ID (if not dynamic)
    if element_info.get("id") and not _is_dynamic_id(element_info["id"]):
        selectors.append(f"#{element_info['id']}")

    return selectors

def _is_dynamic_id(id_str: str) -> bool:
    """Detect likely auto-generated IDs."""
    import re
    # Hash-like patterns: react-1a2b3c, ember123, :r0:, etc.
    dynamic_patterns = [
        r'[a-f0-9]{6,}',           # hex hash
        r':\w+:',                    # React auto-IDs like :r0:
        r'ember\d+',                 # Ember
        r'mat-\w+-\d+',             # Angular Material
        r'__\w+--\w+--\w+',         # BEM with hash
        r'css-[a-z0-9]+',           # CSS-in-JS
    ]
    return any(re.search(p, id_str) for p in dynamic_patterns)
```

### 6.2 Fallback Strategy When Primary Selector Fails

```python
async def resilient_click(page, selectors: list, timeout=10000):
    """Try multiple selectors in order until one works."""
    errors = []
    for selector in selectors:
        try:
            el = page.locator(selector)
            await el.wait_for(state="visible", timeout=timeout // len(selectors))
            await el.click()
            return True
        except Exception as e:
            errors.append(f"{selector}: {e}")
            continue

    # All selectors failed -- try force click on first match
    for selector in selectors:
        try:
            el = page.locator(selector)
            if await el.count() > 0:
                await el.click(force=True)
                return True
        except:
            continue

    raise Exception(
        f"All selectors failed:\n" + "\n".join(errors)
    )

async def resilient_fill(page, selectors: list, value: str, timeout=10000):
    """Try multiple selectors for input, with fill/type fallback."""
    for selector in selectors:
        try:
            el = page.locator(selector)
            await el.wait_for(state="visible", timeout=timeout // len(selectors))

            # Try fill first
            try:
                await el.fill(value)
                actual = await el.input_value()
                if actual == value:
                    return True
            except:
                pass

            # Fallback to type
            await el.click()
            await page.keyboard.press("Control+a")
            await page.keyboard.type(value, delay=50)
            return True
        except:
            continue

    raise Exception(f"Could not fill any selector: {selectors}")
```

### 6.3 Error Recovery Patterns

#### Retry with Exponential Backoff
```python
import asyncio
import random

async def retry_action(action_func, max_retries=3, base_delay=1.0):
    """Retry an action with exponential backoff and jitter."""
    for attempt in range(max_retries):
        try:
            return await action_func()
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            delay = base_delay * (2 ** attempt) + random.uniform(0, 1)
            print(f"Attempt {attempt + 1} failed: {e}. Retrying in {delay:.1f}s...")
            await asyncio.sleep(delay)
```

#### Error Classification and Recovery
```python
class RpaErrorHandler:
    """Classify errors and apply appropriate recovery strategies."""

    @staticmethod
    async def handle_error(page, error: Exception, action: dict):
        error_str = str(error).lower()

        # 1. Element not found: Wait and retry
        if "timeout" in error_str and "waiting for" in error_str:
            await page.wait_for_timeout(3000)
            return "retry"

        # 2. Element covered by overlay: Dismiss and retry
        if "intercept" in error_str or "overlay" in error_str:
            await handle_consent_banners(page)
            return "retry"

        # 3. Navigation occurred: Re-establish context
        if "frame was detached" in error_str or "navigat" in error_str:
            await page.wait_for_load_state("domcontentloaded")
            return "retry"

        # 4. Element stale: Re-query
        if "stale" in error_str or "detached" in error_str:
            return "retry"

        # 5. Network error: Wait and retry
        if "net::" in error_str or "network" in error_str:
            await page.wait_for_timeout(5000)
            return "retry"

        # 6. Unrecoverable: Skip or abort
        return "abort"
```

#### Screenshot on Failure
```python
async def action_with_screenshot(page, action_func, step_name="action"):
    """Execute action with screenshot capture on failure."""
    try:
        return await action_func()
    except Exception as e:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        screenshot_path = f"error_{step_name}_{timestamp}.png"
        try:
            await page.screenshot(path=screenshot_path, full_page=True)
            print(f"Error screenshot saved: {screenshot_path}")
        except:
            pass
        raise
```

### 6.4 Generated Code Template Improvements

Based on analysis of the current `CODE_TEMPLATE`, recommended additions:

```python
# Add to CODE_TEMPLATE -- after browser launch, before actions
# 1. Dialog handler (prevents freezes on unexpected alerts)
page.on("dialog", lambda d: d.accept())

# 2. Overlay auto-dismissal (Playwright 1.42+)
try:
    page.add_locator_handler(
        page.get_by_text("동의", exact=False),
        lambda loc: loc.click(),
    )
    page.add_locator_handler(
        page.locator("[aria-label='닫기']"),
        lambda loc: loc.click(),
    )
except:
    pass  # Older Playwright version

# 3. Console error logging
errors = []
page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

# 4. Request failure logging
page.on("requestfailed", lambda req: print(f"Request failed: {req.url}"))
```

---

## 7. Korean Website Specifics

### 7.1 Security Module Requirements

#### Background
Korean financial and government websites historically required ActiveX controls. Post-ActiveX, they migrated to local web server-based security modules that browsers communicate with.

#### Common Security Applications

| Software | Purpose | Impact on Automation |
|----------|---------|---------------------|
| **TouchEn nxKey** | Keyboard encryption | Intercepts all keyboard input; `keyboard.type()` may not work |
| **nProtect** | Anti-virus/anti-malware | May detect and block automation tools |
| **AnySign for PC** | Digital certificate (PKI) | Required for certificate-based login |
| **IPinside Agent** | Device/IP verification | Collects system info; may flag automation |
| **Veraport** | Application installer/manager | Manages installation of above modules |
| **INISAFE CrossWeb** | SSL/TLS encryption | Certificate handling |

#### Impact on RPA Automation
- **Banking sites are effectively unautomatable** -- they require local security software that communicates via localhost web servers
- These modules detect WebDriver properties and may block Playwright
- Certificate-based authentication (공인인증서/공동인증서) requires native UI interaction that Playwright cannot handle
- **Recommendation:** For banking tasks, consider API-based approaches or official bank APIs instead of web automation

#### Partial Workarounds
```python
# Some Korean sites check for security module via localhost HTTP
# You can sometimes fake the response
async def mock_security_check(page):
    """Intercept security module checks and provide mock response."""
    await page.route("**/127.0.0.1:**", lambda route: route.fulfill(
        status=200,
        body='{"result": "success"}',
        headers={"Content-Type": "application/json"}
    ))
    # WARNING: This will NOT work for actual security operations
    # Only works for initial "is module installed?" checks
```

### 7.2 Korean Character Encoding Issues

#### Problem: EUC-KR vs UTF-8
- About 4% of Korean websites still use EUC-KR encoding
- Playwright internally uses UTF-8
- Korean text in selectors may not match if encoding is wrong
- Meta charset tag may be missing or incorrect

**Solutions:**
```python
# When using Korean text in selectors, be aware of encoding
# Playwright handles UTF-8 natively; EUC-KR pages are decoded by the browser

# If text selector fails with Korean, try alternatives:
# 1. Use the exact text as seen in browser (browser decodes correctly)
page.get_by_text("로그인")

# 2. Use partial text matching
page.get_by_text("로그인", exact=False)

# 3. Use ID/name selectors instead of text (avoid encoding issues)
page.locator("#login_btn")

# 4. For pages declaring EUC-KR, verify text content
actual_text = page.evaluate("""
    () => document.querySelector('#target').textContent
""")
# Compare with expected Korean text

# 5. Use Unicode escape as fallback for complex Korean
# "로그인" = \uB85C\uADF8\uC778
page.locator(":text('\\uB85C\\uADF8\\uC778')")
```

#### Jamo Decomposition Issue
```python
# Korean characters can be in composed (NFC) or decomposed (NFD) form
# "가" as NFC: U+AC00 (single codepoint)
# "가" as NFD: U+1100 + U+1161 (two codepoints)
# Browser text may use either form

import unicodedata

def normalize_korean(text):
    """Normalize Korean text to NFC form for consistent matching."""
    return unicodedata.normalize("NFC", text)

# Use in text selectors
target_text = normalize_korean("검색")
page.get_by_text(target_text)
```

### 7.3 Common Korean Portal DOM Patterns

#### Naver (naver.com)
```
Structure:
- Main page: Complex nested divs with data-* attributes
- Login: iframe pointing to nid.naver.com
- Search: Form with id="search_form" or similar
- Common class prefix: "Nicon_", "link_", "area_"
- Uses React in newer sections
- News/blog content loaded dynamically via AJAX
- Heavy use of role attributes in newer redesign

Key selectors:
- Login button: Various, check current DOM
- Search input: #query (main page)
- Login page (direct): #id, #pw at nid.naver.com
```

#### Daum (daum.net)
```
Structure:
- Redirects to Kakao for login
- Search: #q (search input)
- Main content: Grid layout with class-based selectors
- Transition to React-based frontend ongoing

Key selectors:
- Login: Redirects to accounts.kakao.com
- Search input: #q
- News sections: Dynamically loaded
```

#### Korean Government Sites (gov.kr)
```
Structure:
- Often require security module installation
- Heavy use of <table> layout (older sites)
- Custom UI frameworks (not React/Vue)
- Pop-up windows for forms and submissions
- Certificate login (공동인증서) common

Key challenges:
- Many open new windows with window.open()
- Alert dialogs for validation
- Complex multi-step forms
- Session timeouts shorter than typical
```

### 7.4 Korean-Specific RPA Patterns

#### Common Action Sequences
```python
# Pattern 1: Korean portal login -> content access
KOREAN_LOGIN_SEQUENCE = [
    "navigate to login page",
    "handle cookie/privacy consent",
    "enter credentials (fill or type based on readonly)",
    "submit (enter key preferred over button click)",
    "handle 2FA if required",
    "wait for redirect back to main site",
    "verify login success",
]

# Pattern 2: Korean site form submission
KOREAN_FORM_SEQUENCE = [
    "dismiss any overlays/popups",
    "fill form fields (watch for readonly/custom inputs)",
    "handle custom dropdown selections",
    "check required checkboxes (privacy/terms)",
    "handle security keyboard for sensitive fields",
    "submit form",
    "handle alert confirmations",
    "wait for completion page",
]
```

#### Anti-Bot Fingerprinting on Korean Sites
```python
# Korean sites commonly check:
# 1. WebDriver flag
page.evaluate("Object.defineProperty(navigator, 'webdriver', {get: () => false})")

# 2. Browser language (should be Korean)
context = browser.new_context(locale="ko-KR")

# 3. Timezone
context = browser.new_context(timezone_id="Asia/Seoul")

# 4. Screen resolution (Korean users typically 1920x1080)
context = browser.new_context(viewport={"width": 1920, "height": 1080})

# 5. Installed fonts (Korean fonts like Malgun Gothic)
# Cannot be easily faked, but font enumeration is limited in modern browsers
```

---

## 8. RPA Agent Architecture Recommendations

### 8.1 Improvements to Current Architecture

Based on analysis of the current codebase (`/Users/leesangpyoung/workspace_ai/rpa_agent/core/code_generator.py`), here are recommended enhancements:

#### Enhancement 1: Add Dialog Handler to CODE_TEMPLATE
```python
# Current template lacks dialog handling
# Add after page = browser.new_page():
CODE_TEMPLATE_ADDITION = '''
        # Dialog handler (prevents freezes)
        page.on("dialog", lambda d: d.accept())
'''
```

#### Enhancement 2: Improve find_frame() with URL Pattern Support
```python
def find_frame(page, selector, timeout=15000, url_pattern=None):
    """iframe including all frames: search by selector OR URL pattern."""
    import re
    deadline = time.time() + timeout / 1000
    while True:
        for frame in page.frames:
            try:
                if url_pattern and not re.search(url_pattern, frame.url):
                    continue
                el = frame.query_selector(selector)
                if el and el.is_visible():
                    return frame
            except:
                continue
        if time.time() >= deadline:
            break
        page.wait_for_timeout(1000)
    raise Exception(f"Selector '{selector}' not found (timeout={timeout}ms)")
```

#### Enhancement 3: Add Overlay Dismissal to Generated Code
```python
# Add a dismiss_overlays() function to CODE_TEMPLATE
# Call it: (a) after page load, (b) before each critical action
```

#### Enhancement 4: Expand Action Types
Add these new action types to the `_action_to_code()` function:

| New Action | Purpose |
|-----------|---------|
| `check` | Checkbox/radio button check |
| `uncheck` | Checkbox uncheck |
| `upload` | File upload |
| `select_custom` | Custom dropdown selection |
| `scroll_to` | Scroll to element |
| `dismiss_overlay` | Clear blocking overlays |
| `wait_for_text` | Wait until specific text appears |

#### Enhancement 5: Session State Persistence
```python
# After successful login, save session state
# Before login attempt, check for saved state

import json
import os

SESSION_DIR = "data/sessions"

def save_session(context, site_name):
    """Save browser session state for future reuse."""
    os.makedirs(SESSION_DIR, exist_ok=True)
    path = os.path.join(SESSION_DIR, f"{site_name}_session.json")
    storage = context.storage_state(path=path)
    return path

def load_session(browser, site_name):
    """Load saved session state if available and not expired."""
    path = os.path.join(SESSION_DIR, f"{site_name}_session.json")
    if os.path.exists(path):
        # Check if session file is not too old (e.g., < 24 hours)
        import time
        age = time.time() - os.path.getmtime(path)
        if age < 86400:  # 24 hours
            return browser.new_context(storage_state=path)
    return browser.new_context()
```

#### Enhancement 6: DOM Reader Improvements
Add to `dom_reader.py`:
- Detect shadow DOM elements and include them in DOM snapshot
- Detect iframe URLs and include frame hierarchy
- Detect `readonly` and `disabled` attributes more reliably
- Detect overlays/modals currently visible
- Include ARIA roles and labels in element descriptions

### 8.2 Error Recovery Flow

```
Action Fails
    |
    v
[Classify Error]
    |
    +--- Element Not Found ----> Wait 3s --> Retry (max 3x)
    |                                |
    |                                +---> Try fallback selectors
    |                                |
    |                                +---> Read fresh DOM --> LLM re-generate
    |
    +--- Element Covered ---------> Dismiss overlays --> Retry
    |
    +--- Frame Detached ----------> Wait for navigation --> Re-find frame --> Retry
    |
    +--- Timeout -----------------> Increase timeout --> Retry (max 2x)
    |
    +--- CAPTCHA Detected --------> Notify user --> Wait for manual solve
    |
    +--- Network Error -----------> Wait 5s --> Retry (max 3x)
    |
    +--- Unrecoverable -----------> Screenshot --> Log --> Skip/Abort
```

### 8.3 Testing Recommendations

```python
# Test matrix for Korean site automation

KOREAN_SITE_TEST_CASES = {
    "naver_login": {
        "url": "https://nid.naver.com/nidlogin.login",
        "type": "login",
        "challenges": ["readonly_password", "anti_bot", "captcha_possible"],
        "selector_strategy": "id_based",  # #id, #pw
    },
    "nate_login": {
        "url": "https://www.nate.com",
        "type": "login",
        "challenges": ["readonly_password", "iframe_possible"],
        "selector_strategy": "id_based",
    },
    "kakao_login": {
        "url": "https://accounts.kakao.com/login",
        "type": "login",
        "challenges": ["multi_step", "anti_bot", "recaptcha"],
        "selector_strategy": "name_based",
    },
    "daum_search": {
        "url": "https://www.daum.net",
        "type": "search",
        "challenges": ["dynamic_content", "ajax_loading"],
        "selector_strategy": "id_based",  # #q
    },
}
```

---

## Summary of Critical Rules

1. **NEVER use `networkidle`** -- use `domcontentloaded` + specific selector waits
2. **ALWAYS register a dialog handler** before any page interaction
3. **ALWAYS use `keyboard.type()` with `delay=50`** for readonly password fields
4. **ALWAYS try `fill()` first**, fall back to `keyboard.type()`
5. **PREFER role/text/label selectors** over CSS classes and XPath
6. **ALWAYS handle overlays** (cookie banners, modals) before critical actions
7. **ALWAYS save session state** after successful login for reuse
8. **NEVER assume DOM is static** -- always wait for elements before interacting
9. **ALWAYS use non-headless mode** for Korean sites with anti-bot detection
10. **NEVER try to automate Korean banking security modules** (TouchEn, nProtect) -- they are designed to block automation

---

## Sources

- [BrowserStack: 15 Best Practices for Playwright Testing in 2026](https://www.browserstack.com/guide/playwright-best-practices)
- [Playwright Official: Best Practices](https://playwright.dev/docs/best-practices)
- [Playwright Official: Locators](https://playwright.dev/docs/locators)
- [Playwright Official: Dialogs](https://playwright.dev/docs/dialogs)
- [Playwright Official: Downloads](https://playwright.dev/docs/downloads)
- [Playwright Official: Navigations](https://playwright.dev/docs/navigations)
- [BrowserStack: 15 Playwright Selector Best Practices in 2026](https://www.browserstack.com/guide/playwright-selectors-best-practices)
- [BrowserStack: How to Detect and Avoid Playwright Flaky Tests](https://www.browserstack.com/guide/playwright-flaky-tests)
- [Better Stack: 9 Playwright Best Practices and Pitfalls to Avoid](https://betterstack.com/community/guides/testing/playwright-best-practices/)
- [BrowserCat: Strengthen Selectors and Locators in Playwright](https://www.browsercat.com/post/strengthen-selectors-and-locators-in-playwright)
- [Scrapeless: Avoid Bot Detection With Playwright Stealth](https://www.scrapeless.com/en/blog/avoid-bot-detection-with-playwright-stealth)
- [Bright Data: Avoiding Bot Detection with Playwright Stealth](https://brightdata.com/blog/how-tos/avoid-bot-detection-with-playwright-stealth)
- [ScrapingAnt: How to Make Playwright Scraping Undetectable](https://scrapingant.com/blog/playwright-scraping-undetectable)
- [Minamino: Strategies To Make Playwright Undetectable](https://blog.minamino.io.vn/2025/strategies-to-make-playwright-undetectable/)
- [TestMu: How to Handle Playwright iFrames](https://www.testmu.ai/learning-hub/handling-iframes-in-playwright/)
- [Testing Mavens: Interacting with Shadow DOM - The Playwright Way](https://www.testingmavens.com/blogs/interacting-with-shadow-dom-the)
- [Checkly: How to Bypass TOTP-Based 2FA Login Flows](https://www.checklyhq.com/blog/how-to-bypass-totp-based-2fa-login-flows-with-playwright/)
- [Checkly: How to Automate Google Login with Playwright](https://www.checklyhq.com/docs/learn/playwright/google-login-automation/)
- [Palant: South Korea's Online Security Dead End](https://palant.info/2023/01/02/south-koreas-online-security-dead-end/)
- [Palant: TouchEn nxKey: The Keylogging Anti-Keylogger Solution](https://palant.info/2023/01/09/touchen-nxkey-the-keylogging-anti-keylogger-solution/)
- [NamuWiki: AnySign for PC](https://en.namu.wiki/w/AnySign%20for%20PC)
- [Bright Data: How to Scrape Naver](https://brightdata.com/blog/web-data/how-to-scrape-naver)
- [SKPTRICKS: Use Playwright's addLocatorHandler](https://www.skptricks.com/2025/05/use-playwrights-addlocatorhandler-to-close-unpredictable-ui-elements.html)
- [Neovasolutions: Effective Error Handling and Retries in Playwright Tests](https://www.neovasolutions.com/2024/08/15/effective-error-handling-and-retries-in-playwright-tests/)
- [Playwright Solutions: Login Test With 2FA Enabled (TOTP)](https://playwrightsolutions.com/playwright-login-test-with-2-factor-authentication-2fa-enabled/)
- [Elio Struyf: E2E Testing in MFA Environment with Playwright](https://www.eliostruyf.com/e2e-testing-mfa-environment-playwright-auth-session/)
- [Scrapfly: How to Click on Cookie Popups in Playwright](https://scrapfly.io/blog/answers/how-to-click-on-modal-alerts-like-cookie-pop-up-in-playwright)
- [SmartFlow: Robotic Process Automation using LLMs](https://arxiv.org/html/2405.12842v1)
- [playwright-stealth PyPI](https://pypi.org/project/playwright-stealth/)
