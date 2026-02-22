import streamlit as st
from core.job_history import get_history, get_job, delete_job
from core.report_generator import generate_report
from core.master_manager import create_master_task


def render():
    """탭3: 실행 이력"""
    st.header("실행 이력")

    # 새로고침
    if st.button("새로고침"):
        st.rerun()

    history = get_history(limit=50)

    if not history:
        st.info("실행 이력이 없습니다. RPA 탭에서 작업을 등록해보세요.")
        return

    # 상태별 카운트
    col1, col2, col3, col4 = st.columns(4)
    total = len(history)
    success = sum(1 for h in history if h["status"] == "success")
    failed = sum(1 for h in history if h["status"] == "failed")
    pending = sum(1 for h in history if h["status"] == "pending")

    col1.metric("전체", total)
    col2.metric("성공", success)
    col3.metric("실패", failed)
    col4.metric("대기", pending)

    st.divider()

    # 이력 테이블
    for job in history:
        status_icon = {
            "success": "🟢",
            "failed": "🔴",
            "running": "🟡",
            "pending": "⚪"
        }.get(job["status"], "⚪")

        with st.expander(
            f"{status_icon} [{job['id']}] {job['task_name'][:50]} | {job['created_at'][:16]}"
        ):
            col1, col2 = st.columns(2)
            with col1:
                st.write(f"**URL:** {job.get('url', '-')}")
                st.write(f"**스케줄:** {job.get('schedule') or '즉시'}")
                st.write(f"**상태:** {job['status']}")
            with col2:
                st.write(f"**생성:** {job.get('created_at', '-')}")
                st.write(f"**실행:** {job.get('executed_at') or '-'}")
                st.write(f"**완료:** {job.get('completed_at') or '-'}")

            if job.get("error"):
                st.error(f"에러: {job['error'][:300]}")

            # 상세 보기
            detail = get_job(job["id"])
            if detail and detail.get("code"):
                if st.checkbox("코드 보기", key=f"code_{job['id']}"):
                    st.code(detail["code"], language="python")

            # 보고서 / 삭제 버튼
            btn_col1, btn_col2 = st.columns(2)
            with btn_col1:
                if job["status"] in ("success", "failed"):
                    if st.button("보고서 생성", key=f"report_{job['id']}"):
                        try:
                            path = generate_report(job["id"])
                            with open(path, 'r', encoding='utf-8') as f:
                                html_content = f.read()
                            st.download_button(
                                "보고서 다운로드",
                                data=html_content,
                                file_name=f"report_{job['id']}.html",
                                mime="text/html",
                                key=f"dl_{job['id']}"
                            )
                        except Exception as e:
                            st.error(f"보고서 생성 실패: {e}")
            with btn_col2:
                if st.button("삭제", key=f"del_job_{job['id']}"):
                    delete_job(job["id"])
                    st.success("삭제 완료")
                    st.rerun()

            # 마스터 저장 (성공한 작업 + 코드 있는 경우)
            if job["status"] == "success" and detail and detail.get("code"):
                if st.button("마스터에 저장", key=f"master_save_{job['id']}",
                             use_container_width=True):
                    task_id = create_master_task(
                        name=job["task_name"][:60],
                        url=job.get("url", ""),
                        goal=job.get("goal", ""),
                        code=detail["code"],
                        source_job_id=job["id"]
                    )
                    st.success(f"마스터에 저장 완료! (ID: {task_id})")
