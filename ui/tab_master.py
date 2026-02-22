import streamlit as st
from core.master_manager import (
    list_master_tasks, get_master_task, update_master_task,
    delete_master_task, run_master_task_now,
    create_batch_group, list_batch_groups, get_batch_group,
    delete_batch_group, add_batch_item, get_batch_items,
    remove_batch_item, update_batch_item_trigger
)
from core.scheduler import schedule_batch, cancel_batch


def render_master():
    """RPA 마스터 - 등록된 태스크 목록 + 즉시 실행"""
    st.header("RPA 마스터")

    tasks = list_master_tasks(active_only=True)

    if not tasks:
        st.info("등록된 마스터 태스크가 없습니다.\nRPA 등록이나 실행 이력에서 성공한 코드를 저장하세요.")
        return

    st.caption(f"총 {len(tasks)}개")

    for task in tasks:
        run_count = task.get("run_count", 0)
        last_run = task.get("last_run_at")
        last_str = last_run[:16] if last_run else "미실행"

        with st.expander(
            f"#{task['id']}  {task['name'][:50]}  |  {run_count}회  |  {last_str}"
        ):
            st.caption(f"URL: {task.get('url') or '-'}")
            st.caption(f"목표: {task.get('goal') or '-'}")

            if st.checkbox("코드 보기", key=f"mt_code_{task['id']}"):
                st.code(task.get("code", ""), language="python")

            c1, c2 = st.columns(2)
            with c1:
                if st.button("즉시 실행", key=f"mt_run_{task['id']}",
                             type="primary", use_container_width=True):
                    result = run_master_task_now(task["id"])
                    st.success(result)
            with c2:
                if st.button("삭제", key=f"mt_del_{task['id']}",
                             use_container_width=True):
                    delete_master_task(task["id"])
                    st.rerun()


def render_batch():
    """배치 관리 - 마스터 태스크를 묶어서 순차 실행"""
    st.header("배치 관리")

    tasks = list_master_tasks(active_only=True)

    # ━━━ 새 배치 생성 ━━━
    with st.form("new_batch_form", clear_on_submit=True):
        st.subheader("새 배치 생성")
        fc1, fc2 = st.columns([2, 1])
        with fc1:
            batch_name = st.text_input("배치 이름", placeholder="예: 출근 루틴")
        with fc2:
            batch_schedule = st.text_input("스케줄 (선택)", placeholder="09:00")

        # 마스터 태스크 멀티셀렉트
        if tasks:
            task_options = {f"#{t['id']} {t['name'][:40]}": t["id"] for t in tasks}
            selected_tasks = st.multiselect(
                "태스크 선택 (선택 순서 = 실행 순서)",
                options=list(task_options.keys())
            )
        else:
            selected_tasks = []
            st.warning("마스터 태스크가 없습니다. 먼저 RPA 마스터에 태스크를 등록하세요.")

        if st.form_submit_button("배치 생성", use_container_width=True, type="primary"):
            if not batch_name:
                st.error("배치 이름을 입력하세요")
            elif not selected_tasks:
                st.error("태스크를 1개 이상 선택하세요")
            else:
                bid = create_batch_group(batch_name, batch_schedule or None)
                for idx, label in enumerate(selected_tasks, 1):
                    tid = task_options[label]
                    add_batch_item(bid, tid, idx)
                st.success(f"배치 '{batch_name}' 생성 완료! ({len(selected_tasks)}개 태스크)")
                st.rerun()

    st.divider()

    # ━━━ 배치 목록 ━━━
    batches = list_batch_groups(active_only=True)
    if not batches:
        st.info("등록된 배치가 없습니다. 위에서 생성하세요.")
        return

    for batch in batches:
        items = get_batch_items(batch["id"])
        item_count = len(items)
        sched = batch.get("schedule") or "미설정"

        with st.expander(
            f"#{batch['id']}  {batch['name']}  |  {item_count}개 태스크  |  스케줄: {sched}"
        ):
            # 태스크 순서 표시
            if items:
                for item in items:
                    trigger_icon = "🔗" if item["trigger_on_success"] else "➡️"
                    ic1, ic2, ic3 = st.columns([6, 2, 1])
                    with ic1:
                        st.write(
                            f"{item['order_num']}. {trigger_icon} "
                            f"**{item.get('task_name', '?')}**"
                        )
                    with ic2:
                        cur = bool(item["trigger_on_success"])
                        new_val = st.checkbox(
                            "성공 시만", value=cur,
                            key=f"bi_t_{item['id']}"
                        )
                        if new_val != cur:
                            update_batch_item_trigger(item["id"], new_val)
                            st.rerun()
                    with ic3:
                        if st.button("X", key=f"bi_d_{item['id']}"):
                            remove_batch_item(item["id"])
                            st.rerun()

                # 태스크 추가
                if tasks:
                    ac1, ac2 = st.columns([3, 1])
                    with ac1:
                        add_options = {f"#{t['id']} {t['name'][:30]}": t["id"] for t in tasks}
                        add_sel = st.selectbox(
                            "추가할 태스크", options=list(add_options.keys()),
                            key=f"ba_sel_{batch['id']}", label_visibility="collapsed"
                        )
                    with ac2:
                        if st.button("추가", key=f"ba_add_{batch['id']}",
                                     use_container_width=True):
                            order = len(items) + 1
                            add_batch_item(batch["id"], add_options[add_sel], order)
                            st.rerun()
            else:
                st.info("태스크가 없습니다")

            st.divider()

            # 실행 버튼
            bc1, bc2, bc3 = st.columns(3)
            with bc1:
                if st.button("지금 실행", key=f"br_{batch['id']}",
                             type="primary", use_container_width=True):
                    if not items:
                        st.error("태스크가 없습니다")
                    else:
                        result = schedule_batch(batch["id"], "now")
                        st.success(result)
            with bc2:
                sc_input = st.text_input(
                    "스케줄", value=sched if sched != "미설정" else "",
                    placeholder="09:00",
                    key=f"bs_i_{batch['id']}", label_visibility="collapsed"
                )
                if sc_input and st.button(
                    "스케줄 등록", key=f"bs_b_{batch['id']}",
                    use_container_width=True
                ):
                    result = schedule_batch(batch["id"], sc_input)
                    st.success(result)
            with bc3:
                if st.button("배치 삭제", key=f"bd_{batch['id']}",
                             use_container_width=True):
                    cancel_batch(batch["id"])
                    delete_batch_group(batch["id"])
                    st.rerun()
