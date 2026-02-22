"""
L1: 대화 에이전트 (Orchestrator) - DOCX v1.0 설계 반영
- 의도(Intent) 분류 체계
- 슬롯(Slot) 추출 + 규칙 기반 되묻기
- 빠진 파라미터 자동 감지
"""

import json
import re
from core.llm_client import call_llm


# ─── 알려진 사이트 매핑 ──────────────────────────────────────
KNOWN_SITES = {
    "네이트": "https://www.nate.com",
    "네이버": "https://www.naver.com",
    "구글": "https://www.google.com",
    "다음": "https://www.daum.net",
    "쿠팡": "https://www.coupang.com",
    "11번가": "https://www.11st.co.kr",
}

# 도메인 직접 입력 패턴 (http 없이)
DOMAIN_PATTERN = re.compile(
    r'\b([a-zA-Z0-9][-a-zA-Z0-9]*\.(?:com|net|co\.kr|or\.kr|kr|org|io))\b'
)


# ─── 의도 분류 체계 (DOCX 3.1.1) ────────────────────────────
INTENT_PATTERNS = {
    "send_mail": ["메일 보내", "메일 전송", "메일 작성", "메일좀 보내", "send mail", "send email"],
    "check_mail": ["메일 확인", "메일 읽", "받은편지", "메일함", "check mail"],
    "search": ["검색", "search", "찾아줘", "조회"],
    "download": ["다운로드", "download", "받아줘", "엑셀 받", "파일 받"],
    "login_only": ["로그인해줘", "로그인 해줘", "접속해줘"],
    "post_write": ["글 작성", "글 올려", "게시", "글 써", "post"],
    "navigate": ["접속", "이동", "열어", "가줘"],
}

# ─── 슬롯별 되묻기 질문 (DOCX 3.1.3) ────────────────────────
SLOT_QUESTIONS = {
    "to_email": "받는 사람의 이메일 주소를 알려주세요.",
    "to_name": "받는 사람 이름을 알려주세요.",
    "subject": "메일 제목을 정해주세요.",
    "body": "메일 본문을 입력해주세요.",
    "search_query": "검색할 키워드를 알려주세요.",
    "url": "대상 사이트 URL을 알려주세요.",
    "credentials": "로그인이 필요한 작업입니다. 아이디와 비밀번호를 알려주세요. (예: 아이디는 xxx 패스워드는 yyy)",
}

# 의도별 필수 슬롯
REQUIRED_SLOTS = {
    "send_mail": ["url", "to_email", "subject", "body"],
    "check_mail": ["url"],
    "search": ["url", "search_query"],
    "download": ["url"],
    "login_only": ["url"],
    "post_write": ["url", "subject", "body"],
    "navigate": ["url"],
}


class ConversationManager:
    """
    L1: 자연어 RPA 요청을 분석하여 의도 + 슬롯 추출.
    빠진 슬롯은 규칙 기반으로 되묻기.
    """

    def __init__(self):
        self.history = []
        self.task_spec = {
            "goal": None,
            "url": None,
            "schedule": None,
            "intent": None,
            "slots": {},
            "complete": False,
        }

    def add_user_message(self, message: str):
        self.history.append({"role": "user", "content": message})

    def add_agent_message(self, message: str):
        self.history.append({"role": "agent", "content": message})

    def _classify_intent(self, text: str) -> str:
        """의도 분류 (규칙 기반)"""
        text_lower = text.lower()
        for intent, keywords in INTENT_PATTERNS.items():
            if any(kw in text_lower for kw in keywords):
                return intent
        # 로그인 키워드 + 후속 작업이 있으면 후속 작업의 의도
        if "로그인" in text_lower:
            # "로그인해서 메일 보내줘" → send_mail
            for intent, keywords in INTENT_PATTERNS.items():
                if intent == "login_only":
                    continue
                if any(kw in text_lower for kw in keywords):
                    return intent
            return "login_only"
        return "navigate"  # 기본값

    def _extract_slots(self, text: str) -> dict:
        """슬롯 추출 (정규식 기반)"""
        slots = {}

        # URL 추출
        url_match = re.search(r'(https?://[A-Za-z0-9._~:/?#\[\]@!$&\'()*+,;=%-]+)', text)
        if url_match:
            slots["url"] = url_match.group(1).rstrip("/.,;:!?)")
        else:
            # 도메인 직접 입력 (예: naver.com)
            domain_match = DOMAIN_PATTERN.search(text)
            if domain_match:
                slots["url"] = f"https://{domain_match.group(1)}"
            else:
                for name, url in KNOWN_SITES.items():
                    if name in text:
                        slots["url"] = url
                        break

        # 이메일 주소 추출 (받는 사람)
        email_match = re.search(r'[\w.+-]+@[\w-]+\.[\w.]+', text)
        if email_match:
            slots["to_email"] = email_match.group()

        # 받는 사람 이름
        to_match = re.search(r'(\S+?)(?:한테|에게|님에게|님한테)', text)
        if to_match:
            name = to_match.group(1)
            if '@' not in name:  # 이메일이 아닌 경우만
                slots["to_name"] = name

        # 제목 추출
        subject_match = re.search(
            r"제목[은는이\s:]+['\"]?(.+?)['\"]?(?:\s*내용|,|\s*본문|$)", text)
        if subject_match:
            slots["subject"] = subject_match.group(1).strip().strip("'\"")

        # 본문/내용 추출
        body_match = re.search(
            r"(?:내용|본문)[은는이\s:]+['\"]?(.+?)['\"]?$", text)
        if body_match:
            slots["body"] = body_match.group(1).strip().strip("'\"")

        # 검색어 추출
        search_match = re.search(
            r"(?:검색|찾아)[^\s]*\s+(.+?)(?:\s|$)", text)
        if search_match:
            slots["search_query"] = search_match.group(1).strip()

        # 아이디 추출
        id_match = re.search(r'아이디[는은\s:]+\s*(\S+?)(?:이고|이야|이며|이랑|하고|,|\s|$)', text)
        if id_match:
            slots["user_id"] = id_match.group(1)

        # 비밀번호 추출
        pw_match = re.search(r'(?:패스워드|비밀번호|비번)[는은\s:]+\s*(\S+?)(?:이고|이야|이며|이랑|하고|,|\s|$)', text)
        if pw_match:
            slots["user_pw"] = pw_match.group(1)

        # 스케줄 추출
        schedule_patterns = [
            (r'(\d+)분\s*마다', lambda m: f"{m.group(1)}분마다"),
            (r'매일\s*(\d{1,2})[시:](\d{0,2})', lambda m: f"매일 {m.group(1)}:{m.group(2) or '00'}"),
            (r'(\d{1,2})[시:](\d{0,2})\s*에', lambda m: f"매일 {m.group(1)}:{m.group(2) or '00'}"),
        ]
        for pattern, formatter in schedule_patterns:
            s_match = re.search(pattern, text)
            if s_match:
                slots["schedule"] = formatter(s_match)
                break

        return slots

    def _check_missing_slots(self, intent: str, slots: dict) -> list:
        """빠진 필수 슬롯 확인"""
        required = REQUIRED_SLOTS.get(intent, ["url"])
        missing = []
        for slot_name in required:
            if slot_name not in slots:
                # credentials는 별도 체크 (로그인 필요한 의도만)
                if slot_name == "credentials":
                    if not slots.get("user_id") or not slots.get("user_pw"):
                        missing.append(slot_name)
                else:
                    missing.append(slot_name)
        return missing

    def analyze(self) -> dict:
        """
        대화 분석 → 의도 분류 + 슬롯 추출 + 빠진 것 되묻기
        모든 필수 슬롯이 채워지면 ready
        """
        all_text = " ".join([m["content"] for m in self.history if m["role"] == "user"])

        # 의도 분류
        intent = self._classify_intent(all_text)

        # 슬롯 추출
        slots = self._extract_slots(all_text)

        # 필수 슬롯 체크
        missing = self._check_missing_slots(intent, slots)

        # URL이 있고 기본 작업은 할 수 있으면 → ready
        # (메일 등은 제목/본문 없어도 DOM에서 입력 가능)
        has_url = bool(slots.get("url"))
        has_goal = intent != "navigate" or has_url

        if has_url and has_goal:
            # 빌드 task_spec
            task_spec = {
                "goal": all_text.strip(),
                "url": slots["url"],
                "schedule": slots.get("schedule", "즉시"),
                "intent": intent,
                "slots": slots,
            }

            # 계정 정보
            if slots.get("user_id") and slots.get("user_pw"):
                task_spec["credentials"] = {
                    "id": slots["user_id"],
                    "pw": slots["user_pw"]
                }

            self.task_spec = task_spec
            self.task_spec["complete"] = True

            # 누락된 선택적 슬롯 알림 (메일 제목/본문 등)
            optional_missing = [s for s in missing if s not in ("url",)]
            info_msg = ""
            if optional_missing:
                hints = [SLOT_QUESTIONS.get(s, s) for s in optional_missing[:2]]
                info_msg = f" (참고: {' / '.join(hints)})"

            return {
                "type": "ready",
                "message": f"분석완료! 의도: {intent}{info_msg}",
                "task_spec": task_spec,
                "intent": intent,
                "missing_optional": optional_missing,
            }

        # 필수 정보 부족 → 되묻기
        questions = []
        for slot_name in missing[:2]:  # 한 번에 최대 2개만
            q = SLOT_QUESTIONS.get(slot_name, f"{slot_name}을(를) 알려주세요.")
            questions.append(q)

        if not questions:
            questions.append("어떤 작업을 수행할지 알려주세요.")

        return {
            "type": "question",
            "message": " ".join(questions),
            "intent": intent,
        }

    def get_task_spec(self) -> dict:
        return self.task_spec

    def is_complete(self) -> bool:
        return self.task_spec.get("complete", False)

    def reset(self):
        self.history = []
        self.task_spec = {
            "goal": None,
            "url": None,
            "schedule": None,
            "intent": None,
            "slots": {},
            "complete": False,
        }
