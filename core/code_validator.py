import re
import ast
import configparser
import os
from datetime import datetime

config = configparser.ConfigParser()
config.read(os.path.join(os.path.dirname(__file__), '..', 'config.ini'))

ALLOWED_IMPORTS = set(
    config['SECURITY']['allowed_imports'].split(',')
)
BLOCKED_PATTERNS = config['SECURITY']['blocked_patterns'].split(',')
LOG_DIR = config['PATHS']['log_dir']


class CodeValidationError(Exception):
    pass


def validate_code(code: str) -> bool:
    """
    LLM 생성 코드 실행 전 안전성 검증

    검사 항목:
    1. 위험 패턴 차단 (subprocess, exec, eval 등)
    2. import 화이트리스트 검사
    3. 구문 오류 검사 (ast.parse)

    통과하면 True, 위반 시 CodeValidationError 발생
    """

    # 1. 차단 패턴 검사
    for pattern in BLOCKED_PATTERNS:
        pattern = pattern.strip()
        if re.search(rf'\b{re.escape(pattern)}\b', code):
            raise CodeValidationError(
                f"차단된 패턴 발견: '{pattern}'"
            )

    # 2. 구문 오류 검사
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise CodeValidationError(f"구문 오류: {e}")

    # 3. import 화이트리스트 검사
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name.split('.')[0]
                if module not in ALLOWED_IMPORTS:
                    raise CodeValidationError(
                        f"허용되지 않은 import: '{alias.name}'"
                    )
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                module = node.module.split('.')[0]
                if module not in ALLOWED_IMPORTS:
                    raise CodeValidationError(
                        f"허용되지 않은 import: '{node.module}'"
                    )

    return True


def log_generated_code(code: str, task_name: str):
    """생성된 코드를 감사 로그로 저장"""
    os.makedirs(LOG_DIR, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    safe_name = re.sub(r'[^\w]', '_', task_name)[:50]
    log_path = os.path.join(LOG_DIR, f"{timestamp}_{safe_name}.py")
    with open(log_path, 'w') as f:
        f.write(f"# 생성 시각: {timestamp}\n")
        f.write(f"# 작업명: {task_name}\n\n")
        f.write(code)


# 테스트용
if __name__ == "__main__":
    # 안전한 코드 테스트
    safe_code = """
import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.goto("https://naver.com")
        await browser.close()

asyncio.run(main())
"""
    print("안전한 코드 검증:", validate_code(safe_code))

    # 위험한 코드 테스트
    dangerous_code = """
import subprocess
subprocess.run(["rm", "-rf", "/"])
"""
    try:
        validate_code(dangerous_code)
    except CodeValidationError as e:
        print(f"위험 코드 차단됨: {e}")
