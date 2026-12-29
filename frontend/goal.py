"""C 담당. 목표 적합도와 활동을 고르면 Before / After를 바로 보여준다."""
import streamlit as st

from agent.conditions import DURATION
from agent.simulate import LONG, after, assessor, make_plan
from frontend import history


def _activity(activity, key, checked):
    title = activity["title"] + (" (다음 기수)" if activity["kind"] in LONG and not activity["open"] else "")
    # 계획의 gain은 앞선 활동까지 마친 경우의 증가분이다. 화면은 실제 선택 조합만 평가한다.
    picked = st.checkbox(f"**{activity['kind']}** · {title}", checked, key=key)
    link = f" · [자세히 보기]({activity['url']})" if activity["url"] else ""
    st.caption(activity["info"] + link)
    return picked


def _compare(rows):
    """역량별 Before / After. 공고 문장이 길어도 잘리지 않고 줄이 바뀐다."""
    with st.container(border=True):
        for column, title in zip(st.columns([3, 1, 1]), ("필수 역량", "지금", "활동 후")):
            column.markdown(f"**{title}**")
        for name, before, done in rows:
            text, left, right = st.columns([3, 1, 1])
            text.text(name)
            left.progress(before / 100, f"{before:g}%")
            right.progress(done / 100, f"{done:g}%" + (" ↑" if done > before else ""))


def show_goal(turn, dialog, key):
    checks, profile = turn["analysis"]["checks"], turn["profile"]
    st.subheader("목표까지 가는 길")
    goal = st.slider("목표 직무 적합도 (%)", 50, 100, dialog.goal, 5, key=f"{key}goal")
    if goal != dialog.goal:  # 새로고침하거나 대화를 다시 열어도 바꾼 목표가 남게 바로 저장한다
        dialog.goal = goal
        history.snapshot(st.session_state.book, dialog)
        history.persist()
        st.rerun()
    job = turn["analysis"]["sources"][0]
    plan = make_plan(checks, profile, goal, job=job)
    periods = [c["evidence"] for c in checks if c["kind"] == "required"
               and c["result"] != "met" and DURATION.search(c["evidence"])]
    if periods:
        st.info("교육과 프로젝트를 마쳐도 경력 기간은 그대로예요. 다음 조건은 실제 이력으로 확인해 주세요.\n\n"
                + "\n\n".join(periods))
    if plan is None:
        st.info("이 공고에는 점수로 평가할 필수 역량이 없어요. 다른 공고를 골라 보세요.")
        return

    picked = []
    if plan["steps"]:
        st.markdown(f"**목표 {goal}%를 위한 추천 활동 {len(plan['steps'])}개** (위에서부터 순서대로)")
        st.caption("활동을 선택하거나 해제하면 아래 예상 적합도가 바뀌어요. 겹치는 역량은 한 번만 반영해요.")
        picked += [a for i, a in enumerate(plan["steps"]) if _activity(a, f"{key}{goal}s{i}", True)]
    if plan["others"]:
        with st.expander("다른 활동으로 바꿔 보기"):
            st.caption("추천 활동을 대체하려면 위에서 해당 활동을 해제한 뒤 여기서 골라 주세요.")
            picked += [a for i, a in enumerate(plan["others"]) if _activity(a, f"{key}{goal}o{i}", False)]

    items, reached = after(checks, profile, picked, assessor(job))
    left, middle, right = st.columns(3)
    left.metric("현재 적합도", f"{plan['before']:g}%")
    middle.metric(f"예상 적합도 · 선택 {len(picked)}개", f"{reached:g}%",
                  f"{reached - plan['before']:g}%p" if reached != plan["before"] else None)
    right.metric("목표", f"{goal}%")
    _compare([(name, b, a) for (name, b), (_, a) in zip(plan["items"], items)])
    if plan["before"] >= goal:
        st.success("이미 목표를 채웠어요. 목표를 더 높여 보세요.")
    elif reached >= goal:
        st.success(f"목표 {goal}%를 채울 수 있어요!")
    else:
        rest = [name for name, points in items if points < 100 and not DURATION.search(name)][:3]
        note = " 다음 역량을 더 확인해 보세요.\n\n" + " / ".join(rest) if rest else ""
        st.info(f"목표까지 {goal - reached:g}%p 남았어요.{note}")
    if picked:
        with st.expander("활동을 마친 뒤 '내 이력'에 적는 방법"):
            st.caption("예상 점수 계산에 사용한 예시예요. 실제로 마친 활동과 직접 수행한 내용만 이력에 적어 주세요.")
            st.table([{"종류": r["type"], "이름": r["name"], "배우거나 쓴 기술": ", ".join(r["skills"]) or "비워 두기",
                       "개월": f"{r['months']:g}" if r["months"] else "비워 두기", "결과물": "체크" if r["output"] else "비워 두기"}
                      for a in picked for r in a["rows"]])
    st.caption("예상 적합도는 선택한 활동을 모두 마쳤을 때 공고의 필수 역량을 얼마나 증명할 수 있는지 보여줘요. 합격 가능성은 예측하지 않아요.")
