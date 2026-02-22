import streamlit as st
import sys
import os

# 프로젝트 루트를 path에 추가
sys.path.insert(0, os.path.dirname(__file__))

from ui import tab_account, tab_rpa, tab_history, tab_master
from core.scheduler import get_scheduler, list_scheduled_jobs
from streamlit_option_menu import option_menu

# --- 페이지 설정 ---
st.set_page_config(
    page_title="RPA Agent",
    page_icon="🤖",
    layout="wide"
)

# --- 사이드바: 메뉴 + 상태 ---
with st.sidebar:
    st.title("RPA Agent")
    st.caption("자연어 기반 웹 자동화")

    menu = option_menu(
        menu_title=None,
        options=["RPA 등록", "RPA 마스터", "배치 관리", "계정 관리", "실행 이력"],
        icons=["pencil-square", "play-circle", "layers", "key", "clock-history"],
        default_index=0,
        styles={
            "container": {"padding": "0"},
            "icon": {"font-size": "15px"},
            "nav-link": {
                "font-size": "14px",
                "text-align": "left",
                "margin": "2px 0",
                "padding": "8px 12px",
                "--hover-color": "#333",
            },
            "nav-link-selected": {
                "background-color": "#262730",
                "font-weight": "600",
            },
        }
    )

    st.divider()

    # LLM 상태
    st.write("**LLM 상태**")
    try:
        import requests
        resp = requests.get("http://localhost:11434/api/tags", timeout=3)
        models = [m["name"] for m in resp.json().get("models", [])]
        st.success("Ollama 연결됨")
        st.caption(f"모델: {', '.join(models)}")
    except Exception:
        st.error("Ollama 미연결")
        st.caption("ollama serve 실행 필요")

    st.divider()

    # 스케줄러 상태
    st.write("**스케줄러**")
    scheduler = get_scheduler()
    scheduled = list_scheduled_jobs()
    if scheduled:
        st.success(f"실행 중 ({len(scheduled)}개)")
        for sj in scheduled:
            st.caption(f"{sj['id']}: {sj['next_run'] or '완료'}")
    else:
        st.info("등록된 스케줄 없음")

# --- 메인 컨텐츠 ---
if menu == "RPA 등록":
    tab_rpa.render()
elif menu == "RPA 마스터":
    tab_master.render_master()
elif menu == "배치 관리":
    tab_master.render_batch()
elif menu == "계정 관리":
    tab_account.render()
elif menu == "실행 이력":
    tab_history.render()
