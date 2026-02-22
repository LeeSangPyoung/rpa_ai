import streamlit as st
import asyncio
import json
import nest_asyncio
from core.conversation_manager import ConversationManager
from core.code_generator import generate_code, decompose_steps
from core.code_validator import validate_code, CodeValidationError
from core.job_history import create_job
from core.account_manager import list_accounts, get_account, save_account
from core.scheduler import schedule_job
from core.master_manager import create_master_task
from core.human_loop import get_pending_intervention, resolve_intervention
from core.experience_db import list_experiences

nest_asyncio.apply()


def render():
    """탭1: RPA 등록/실행 (DOCX 아키텍처 v1.0 반영)"""
    st.header("RPA 작업 등록")

    # 세션 상태 초기화
    if "conv_manager" not in st.session_state:
        st.session_state.conv_manager = ConversationManager()
    if "chat_messages" not in st.session_state:
        st.session_state.chat_messages = []
    if "generated_code" not in st.session_state:
        st.session_state.generated_code = None
    if "task_spec" not in st.session_state:
        st.session_state.task_spec = None
    if "decomposed_steps" not in st.session_state:
        st.session_state.decomposed_steps = None

    cm = st.session_state.conv_manager

    # --- Human-in-the-loop 알림 (L4) ---
    intervention = get_pending_intervention()
    if intervention:
        st.warning(f"사용자 개입 필요: {intervention['reason']}")
        if intervention.get("screenshot"):
            try:
                st.image(intervention["screenshot"], caption="현재 화면")
            except Exception:
                pass
        col_h1, col_h2 = st.columns(2)
        with col_h1:
            if st.button("완료 (계속 진행)", type="primary"):
                resolve_intervention("completed")
                st.rerun()
        with col_h2:
            if st.button("취소"):
                resolve_intervention("cancelled")
                st.rerun()

    # --- 경험 DB 현황 (L2) ---
    experiences = list_experiences()
    if experiences:
        with st.expander(f"경험 DB ({len(experiences)}개 패턴 저장됨)"):
            for exp in experiences:
                rate = exp.get("success_rate", 0)
                emoji = "+" if rate >= 0.8 else "~"
                st.caption(
                    f"[{emoji}] {exp['domain']}:{exp['goal_type']} "
                    f"성공률 {rate:.0%} ({exp['total_runs']}회)"
                )

    # --- 대화 영역 ---
    st.subheader("업무 요청")

    # 등록된 계정 표시
    accounts = list_accounts()
    if accounts:
        account_names = [a["site_name"] for a in accounts]
        st.caption(f"등록된 계정: {', '.join(account_names)}")

    # 대화 이력 표시
    for msg in st.session_state.chat_messages:
        if msg["role"] == "user":
            st.chat_message("user").write(msg["content"])
        else:
            st.chat_message("assistant").write(msg["content"])

    # 사용자 입력
    user_input = st.chat_input("업무를 자연어로 입력하세요 (예: 네이버 로그인해서 메일 보내줘)")

    if user_input:
        st.session_state.chat_messages.append({"role": "user", "content": user_input})
        st.chat_message("user").write(user_input)

        cm.add_user_message(user_input)

        with st.spinner("분석 중..."):
            result = cm.analyze()

        if result["type"] == "question":
            agent_msg = result["message"]
            st.session_state.chat_messages.append({"role": "agent", "content": agent_msg})
            st.chat_message("assistant").write(agent_msg)

        elif result["type"] == "ready":
            task_spec = result.get("task_spec", {})
            st.session_state.task_spec = task_spec

            # 대화에서 아이디/비밀번호가 추출되었으면 자동 계정 등록
            creds = task_spec.get("credentials")
            spec_url = task_spec.get("url", "")
            if creds and creds.get("id") and creds.get("pw") and spec_url:
                domain = spec_url.split("//")[-1].split("/")[0].replace("www.", "")
                site_name = domain.split(".")[0]
                try:
                    save_account(site_name, spec_url, creds["id"], creds["pw"])
                except Exception:
                    pass

            # LLM으로 단계 분리 (자동)
            with st.spinner("LLM이 단계를 분리하는 중..."):
                steps = decompose_steps(task_spec.get("goal", ""))
                st.session_state.decomposed_steps = steps

            # 의도 정보 포함 메시지
            intent = result.get("intent", "")
            agent_msg = f"분석 완료! 의도: {intent}. 아래 실행 단계를 확인하고 코드를 생성하세요."
            if result.get("missing_optional"):
                agent_msg += f"\n(참고: 누락된 선택 정보가 있지만 DOM에서 처리 가능합니다)"
            st.session_state.chat_messages.append({"role": "agent", "content": agent_msg})
            st.chat_message("assistant").write(agent_msg)

        st.rerun()

    # --- 작업 명세 확인 ---
    if st.session_state.task_spec:
        spec = st.session_state.task_spec

        st.subheader("작업 명세 (수정 가능)")
        col1, col2 = st.columns(2)
        with col1:
            edited_goal = st.text_input("목표", value=spec.get('goal', ''), key="edit_goal")
            edited_url = st.text_input("URL", value=spec.get('url', ''), key="edit_url")
        with col2:
            edited_schedule = st.text_input("스케줄", value=spec.get('schedule', '즉시'), key="edit_schedule")
            intent = spec.get("intent", "")
            st.write(f"**의도:** {intent}")
            creds = spec.get("credentials")
            if creds and creds.get("id"):
                st.write(f"**계정:** {creds['id']} (자동 등록됨)")
            else:
                st.write(f"**계정:** {spec.get('account', '없음')}")
            # 슬롯 정보 표시
            slots = spec.get("slots", {})
            if slots.get("to_email"):
                st.write(f"**받는사람:** {slots['to_email']}")
            if slots.get("subject"):
                st.write(f"**제목:** {slots['subject']}")

        spec["goal"] = edited_goal
        spec["url"] = edited_url
        spec["schedule"] = edited_schedule

        # --- 실행 단계 표시 ---
        st.subheader("실행 단계 (LLM 분리)")

        if st.session_state.decomposed_steps:
            step_types = {
                "login": "LOGIN",
                "click": "CLICK",
                "wait": "WAIT",
                "fill": "FILL",
                "navigate": "NAVIGATE",
            }

            for step in st.session_state.decomposed_steps:
                step_num = step.get("step", "?")
                step_type = step.get("type", "?")
                step_desc = step.get("description", "")
                target = step.get("target", "")
                wait_val = step.get("value", "")

                type_label = step_types.get(step_type, step_type.upper())

                info = f"**{step_num}.** `[{type_label}]` {step_desc}"
                if target:
                    info += f"  ->  **{target}**"
                if step_type == "wait" and wait_val:
                    info += f"  ({int(wait_val)/1000}초)"

                st.markdown(info)
        else:
            st.warning("단계 분리 결과가 없습니다.")

        # --- 버튼 영역 ---
        col1, col2, col3 = st.columns(3)

        with col1:
            if st.button("단계 재분리", use_container_width=True):
                with st.spinner("LLM이 단계를 재분리하는 중..."):
                    steps = decompose_steps(edited_goal)
                    st.session_state.decomposed_steps = steps
                st.rerun()

        with col2:
            if st.button("코드 생성 (DOM+LLM)", use_container_width=True, type="primary"):
                # 중복 실행 방지
                if st.session_state.get("_generating"):
                    st.warning("코드 생성이 이미 진행 중입니다.")
                else:
                    url = edited_url
                    goal = edited_goal

                    if not url:
                        st.error("URL이 필요합니다.")
                    else:
                        st.session_state._generating = True
                        progress_placeholder = st.empty()
                        status_placeholder = st.empty()

                        def on_progress(step, total, msg):
                            if total > 0:
                                progress_placeholder.progress(
                                    min(step / total, 1.0),
                                    text=f"단계 {step}/{total}"
                                )
                            status_placeholder.info(f"[{step}/{total}] {msg}")

                        try:
                            loop = asyncio.get_event_loop()

                            # credentials 조회
                            creds = spec.get("credentials")
                            if not creds:
                                domain = url.split("//")[-1].split("/")[0].replace("www.", "")
                                site_name = domain.split(".")[0]
                                acc = get_account(site_name)
                                if acc:
                                    creds = {"id": acc["username"], "pw": acc["password"]}

                            code = loop.run_until_complete(
                                generate_code(
                                    goal, url,
                                    credentials=creds,
                                    progress_callback=on_progress
                                )
                            )
                            st.session_state.generated_code = code
                            progress_placeholder.empty()
                            status_placeholder.empty()
                        except Exception as e:
                            progress_placeholder.empty()
                            status_placeholder.empty()
                            st.error(f"코드 생성 실패: {e}")
                        finally:
                            st.session_state._generating = False
                            st.rerun()

        with col3:
            if st.button("초기화", use_container_width=True):
                st.session_state.conv_manager = ConversationManager()
                st.session_state.chat_messages = []
                st.session_state.generated_code = None
                st.session_state.task_spec = None
                st.session_state.decomposed_steps = None
                st.rerun()

    # --- 생성된 코드 표시 ---
    if st.session_state.generated_code:
        st.subheader("생성된 코드")

        try:
            validate_code(st.session_state.generated_code)
            st.success("보안 검증 통과")
        except CodeValidationError as e:
            st.warning(f"보안 검증 경고: {e}")

        st.code(st.session_state.generated_code, language="python")

        # 실행 방식 선택
        st.subheader("실행")
        col1, col2 = st.columns(2)

        with col1:
            if st.button("즉시 실행", use_container_width=True, type="primary"):
                spec = st.session_state.task_spec or {}
                job_url = spec.get("url", "")
                has_account = False
                for acc in accounts:
                    if acc["url"] and job_url and acc["url"].split("//")[-1].split("/")[0] in job_url:
                        has_account = True
                        break

                if "os.getenv" in (st.session_state.generated_code or "") and not has_account:
                    st.error("이 작업에는 로그인 계정이 필요합니다. '계정 관리' 탭에서 먼저 계정을 등록하세요.")
                else:
                    job_id = create_job(
                        task_name=spec.get("goal", "unnamed")[:100],
                        url=spec.get("url", ""),
                        goal=spec.get("goal", ""),
                        schedule="즉시",
                        code=st.session_state.generated_code
                    )
                    result_msg = schedule_job(job_id, "now")
                    st.success(f"작업 등록 완료! (ID: {job_id}) - {result_msg}")
                    st.info("실행 이력 탭에서 결과를 확인하세요.")

        with col2:
            schedule_str = (st.session_state.task_spec or {}).get("schedule", "")
            if schedule_str and schedule_str not in ("즉시", "즉시 실행", "now"):
                if st.button(f"스케줄 등록 ({schedule_str})", use_container_width=True):
                    spec = st.session_state.task_spec or {}
                    job_id = create_job(
                        task_name=spec.get("goal", "unnamed")[:100],
                        url=spec.get("url", ""),
                        goal=spec.get("goal", ""),
                        schedule=schedule_str,
                        code=st.session_state.generated_code
                    )
                    result_msg = schedule_job(job_id, schedule_str)
                    st.success(f"스케줄 등록 완료! (ID: {job_id}) - {result_msg}")

        # 마스터에 저장
        st.divider()
        st.subheader("마스터에 저장")
        spec = st.session_state.task_spec or {}
        master_name = st.text_input(
            "태스크 이름",
            value=spec.get("goal", "")[:60],
            key="master_save_name"
        )
        if st.button("마스터에 저장", use_container_width=True):
            if master_name:
                task_id = create_master_task(
                    name=master_name,
                    url=spec.get("url", ""),
                    goal=spec.get("goal", ""),
                    code=st.session_state.generated_code
                )
                st.success(f"마스터에 저장 완료! (ID: {task_id}) - 마스터 메뉴에서 확인하세요.")
            else:
                st.error("태스크 이름을 입력하세요")
