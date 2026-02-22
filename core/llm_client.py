import requests
import configparser
import os

config = configparser.ConfigParser()
config.read(os.path.join(os.path.dirname(__file__), '..', 'config.ini'))

LLM_HOST = config['LLM']['host']
LLM_MODEL = config['LLM']['model']
TIMEOUT = int(config['LLM']['timeout'])

SYSTEM_PROMPT = """
당신은 Playwright Python 코드 생성 전문가입니다.
사용자의 업무 목표와 실제 DOM 정보를 받아 실행 가능한 코드를 생성하세요.

규칙:
1. async/await 구조 필수
2. 브라우저 실행 시 반드시 headless=False 사용 (사용자가 볼 수 있도록)
   예: await p.chromium.launch(headless=False)
3. 페이지 이동 후 wait_for_load_state("domcontentloaded") 사용
   (networkidle은 사용하지 말 것 - 타임아웃 위험)
4. 로그인 정보는 환경변수로만 처리 (하드코딩 금지)
   예: os.getenv("SITE_ID"), os.getenv("SITE_PW")
5. 각 액션에 한글 주석 필수
6. try/except 에러 처리 필수
7. 실패 시 스크린샷 저장 코드 포함
8. 마지막에 result dict 반환
   {"status": "success/failed", "steps": [], "errors": []}
9. DOM에 있는 실제 id/name/class만 사용 (추측 금지)
10. browser.close() 전에 반드시 page.wait_for_timeout(5000) 호출 (사용자가 결과를 확인할 시간 필요)
11. readonly=true인 input에는 fill() 대신 click() + page.keyboard.type() 사용
    예: page.click('#PASSDM'); page.keyboard.type(os.getenv("SITE_PW"))
12. visible=false인 요소는 사용하지 말 것 (숨겨진 필드)
13. URL은 DOM 데이터의 url 필드를 그대로 사용 (추측하여 /login 등 붙이지 말 것)

보안 규칙:
- subprocess, exec, eval, __import__ 사용 금지
- 파일 삭제(os.remove, shutil.rmtree) 코드 금지
- Playwright 자동화 코드만 생성할 것
"""


def call_llm(user_prompt: str, system_prompt: str = None) -> str:
    """LLM 호출 - Ollama API

    Args:
        user_prompt: 사용자 프롬프트
        system_prompt: 시스템 프롬프트 (None이면 기본 SYSTEM_PROMPT 사용)
    """
    sp = system_prompt if system_prompt is not None else SYSTEM_PROMPT
    payload = {
        "model": LLM_MODEL,
        "prompt": f"{sp}\n\n{user_prompt}",
        "stream": False
    }
    # 7b 모델은 3b보다 느리므로 충분한 타임아웃 필요
    effective_timeout = TIMEOUT
    try:
        response = requests.post(
            f"{LLM_HOST}/api/generate",
            json=payload,
            timeout=effective_timeout
        )
        return response.json()["response"]
    except requests.exceptions.Timeout:
        raise Exception(f"LLM 응답 시간 초과 ({effective_timeout}초)")
    except Exception as e:
        raise Exception(f"LLM 호출 실패: {e}")


def call_llm_clarify(conversation: list) -> str:
    """대화형 되물음 - 자연어 분석 및 빈칸 식별"""
    clarify_prompt = """
    사용자의 RPA 업무 요청을 분석하세요.

    반드시 확인할 항목:
    - 실행 시간 (없으면 질문)
    - 대상 URL (없으면 질문)
    - 각 단계별 구체적 액션
    - 완료 조건

    모든 항목이 확인되면 "분석완료" 라고 응답하세요.
    부족한 항목이 있으면 질문만 하세요 (한 번에 1~2개만).
    """
    messages = "\n".join([f"{m['role']}: {m['content']}" for m in conversation])
    return call_llm(f"{clarify_prompt}\n\n대화 내용:\n{messages}")
