"""C 담당. 목표 적합도와 활동을 고르면 Before / After를 바로 보여준다."""
import streamlit as st

from agent.simulate import after, make_plan


def available():
    try:
        from agent.fit import assess_fit  # noqa: F401
    except ModuleNotFoundError as error:
        if error.name != "agent.fit":
            raise
        return False
    return True


def _activity(activity, key, checked):
    picked = st.checkbox(f"**{activity['kind']}** · {activity['title']} · **+{activity['gain']:g}%p**", checked, key=key)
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
    dialog.goal = goal
    plan = make_plan(checks, profile, goal)
    if plan is None:
        st.info("이 공고에는 점수로 평가할 필수 역량이 없어요. 다른 공고를 골라 보세요.")
        return

    picked = []
    if plan["steps"]:
        st.markdown(f"**목표 {goal}%를 위한 추천 활동 {len(plan['steps'])}개** (위에서부터 순서대로)")
        picked += [a for i, a in enumerate(plan["steps"]) if _activity(a, f"{key}{goal}s{i}", True)]
    if plan["others"]:
        with st.expander("다른 활동으로 바꿔 보기"):
            st.caption("추천 활동 **대신** 골랐을 때 오르는 폭이에요. 같은 역량을 채우는 활동은 함께 골라도 더 오르지 않아요.")
            picked += [a for i, a in enumerate(plan["others"]) if _activity(a, f"{key}{goal}o{i}", False)]

    items, reached = after(checks, profile, picked)
    left, middle, right = st.columns(3)
    left.metric("지금 (Before)", f"{plan['before']:g}%")
    middle.metric(f"고른 활동 {len(picked)}개를 마치면 (After)", f"{reached:g}%",
                  f"{reached - plan['before']:g}%p" if reached != plan["before"] else None)
    right.metric("목표", f"{goal}%")
    _compare([(name, b, a) for (name, b), (_, a) in zip(plan["items"], items)])
    if plan["before"] >= goal:
        st.success("이미 목표를 채웠어요. 목표를 더 높여 보세요.")
    elif picked and len(picked) >= len(plan["steps"]) and plan["after"] < goal:
        rest = plan["left"][:3]
        st.info(f"이 공고는 추천 활동을 모두 마쳐도 {plan['after']:g}%까지 올릴 수 있어요. 활동으로 증명하기 어려운 요건: "
                + " / ".join(rest))
    elif reached >= goal:
        st.success(f"목표 {goal}%를 채울 수 있어요!")
    else:
        rest = [name for name, points in items if points < 100][:3]
        st.info(f"목표까지 {goal - reached:g}%p 남았어요. 더 채울 역량: " + " / ".join(rest))
    st.caption("공고의 필수 역량을 얼마나 증명할 수 있는지 계산한 값이에요. 합격 가능성이 아니고, 활동을 모두 마쳤다고 가정한 결과예요.")
