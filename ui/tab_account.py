import streamlit as st
from core.account_manager import save_account, list_accounts, delete_account


def render():
    """탭2: 계정 관리"""
    st.header("계정 관리")

    # --- 계정 등록 폼 ---
    st.subheader("계정 등록")
    with st.form("add_account_form"):
        col1, col2 = st.columns(2)
        with col1:
            site_name = st.text_input("사이트명", placeholder="예: 네이버, ERP")
            url = st.text_input("URL", placeholder="https://...")
        with col2:
            username = st.text_input("아이디", placeholder="로그인 ID")
            password = st.text_input("비밀번호", type="password")

        submitted = st.form_submit_button("등록", use_container_width=True)

        if submitted:
            if not all([site_name, url, username, password]):
                st.error("모든 항목을 입력해주세요.")
            else:
                save_account(site_name, url, username, password)
                st.success(f"'{site_name}' 계정이 등록되었습니다.")
                st.rerun()

    # --- 등록된 계정 목록 ---
    st.subheader("등록된 계정")
    accounts = list_accounts()

    if not accounts:
        st.info("등록된 계정이 없습니다.")
    else:
        for acc in accounts:
            col1, col2, col3 = st.columns([3, 4, 1])
            with col1:
                st.text(acc["site_name"])
            with col2:
                st.text(f"{acc['username']} @ {acc['url'][:40]}")
            with col3:
                if st.button("삭제", key=f"del_{acc['site_name']}"):
                    delete_account(acc["site_name"])
                    st.success(f"'{acc['site_name']}' 삭제 완료")
                    st.rerun()
