"""C 담당. 공통 채팅 화면. 추천 → 선택 → 분석 → 로드맵을 한 대화에서 잇는다."""
import re
import sys
from copy import deepcopy
from functools import partial
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.programs import HEADER  # noqa: E402
from agent.profile import visible_projects  # noqa: E402
from agent.resume import rows_from, spoken  # noqa: E402
from agent.roadmap import build_roadmap  # noqa: E402
from frontend import history
from agent.dialog import Dialog  # noqa: E402
from frontend.goal import show_goal  # noqa: E402
from frontend.roadmap import show_certificates, show_checks  # noqa: E402

EXAMPLES = [
    "나한테 맞는 서울 신입 공고를 추천해줘",
    "수도권 신입 공고 찾아줘",
    "영남권 백엔드 개발자 공고 추천해줘",
    "데이터 분석가에게 필요한 기술은?",
]


def queue(message, action=None):
    st.session_state.pending = (message, action)
    st.rerun()


def load_backend():
    """B의 chat과 analyze_skills가 둘 다 있으면 실제 기능, 없으면 가상 예제를 쓴다."""
    try:
        from agent.analysis import analyze_skills
        from agent.chat import chat
        return partial(chat, delegate_actions=True), partial(analyze_skills, include_fit=True), True
    except ModuleNotFoundError as error:
        if error.name not in ("agent.analysis", "agent.chat"):
            raise  # 설치가 빠진 경우를 예제로 덮어 숨기지 않는다
    from frontend.sample_backend import analyze_skills, chat
    return chat, analyze_skills, False


def split(text):
    return [v.strip() for v in text.replace("\n", ",").split(",") if v.strip()]


def profile_form(dialog):
    p, version = dialog.profile, st.session_state.form_version
    with st.sidebar.expander("내 프로필"), st.form(f"profile{version}", border=False):
        st.caption("저장하면 현재 대화와 새 대화에 적용돼요. 이전 대화는 당시 프로필을 유지해요.")
        major = st.text_input("전공", p["major"] or "", key=f"major-{version}")
        left, right = st.columns(2)
        # 예전 기록에는 정수 학점이 있을 수 있다. 최소·최댓값과 자료형이 다르면 화면이 멈춘다
        saved = float(p["gpa"]) if p.get("gpa") else None
        gpa = left.number_input("학점", 0.0, 5.0, saved, 0.1, key=f"gpa-{version}", placeholder="3.8")
        scales = [4.5, 4.3, 4.0, 5.0]
        scale = right.selectbox("만점", scales, key=f"scale-{version}",
                                index=scales.index(p["gpa_scale"]) if p.get("gpa_scale") in scales else 0)
        career = st.selectbox("구분", ["선택 안 함", "신입", "경력"],
                              key=f"career-{version}", index=["선택 안 함", "신입", "경력"].index(p["career"] or "선택 안 함"))
        years = st.number_input(
            "경력 연수", 0.0, 100.0, float(p["experience_years"] or 0),
            step=0.5, key=f"years-{version}", help="경력일 때만 써요.",
        )
        if st.form_submit_button("저장", width="stretch"):
            if gpa and gpa > scale:
                st.error("학점이 만점보다 커요. 다시 확인해 주세요.")
                return
            career = None if career == "선택 안 함" else career
            dialog.profile = dict(p, major=major.strip() or None, career=career,
                                  experience_years={"신입": 0, "경력": years}.get(career),
                                  gpa=gpa or None, gpa_scale=scale if gpa else None)
            history.snapshot(st.session_state.book, dialog, save_profile=True)
            history.persist()
            st.rerun()


def show_history(dialog):
    """적합도 계산에 쓰는 이력. 고치는 곳은 '내 이력' 화면 한 곳이다."""
    rows, said = rows_from(dialog.profile), visible_projects(spoken(dialog.profile))
    with st.sidebar.expander(f"내 이력 {len(rows) + len(said)}개", expanded=bool(rows or said)):
        for row in rows:
            st.markdown(f"- {row['type']} · {row['name']}")
        for text in said:
            st.markdown(f"- 대화 · {text}")
        if not rows and not said:
            st.write("위쪽 '내 이력'에서 이력서를 넣으면 적합도를 계산할 수 있어요.")


def show_excerpt(excerpt):
    # 상세 조회의 [공통 · 필수]와 검색의 [필수] 등 실제 항목 경계만 유지한다.
    parts = re.split(r"\n(?=\[(?:[^\]\n]+ · )?(?:필수|우대)\])", excerpt)
    lines = [" ".join(part.split()) for part in parts if part.strip()]
    if not lines:
        return
    st.text("\n".join(lines[:3]))
    if len(lines) > 3:
        with st.expander(f"나머지 지원 요건 {len(lines) - 3}개 보기"):
            st.text("\n".join(lines[3:]))


def show_jobs(rows, dialog, latest, related_ids=None, numbers=None):
    for i, row in zip(numbers or range(1, len(rows) + 1), rows):
        with st.container(border=True):
            st.markdown(f"**{i}. {row['company']} · {row['role']}**")
            details = [row["location"], row["career"], row["employment_type"]]
            if related_ids is not None:
                details.insert(0, "관련 직무" if row["posting_job_id"] in related_ids else "희망 직무군")
            st.caption(" · ".join(v or "미기재" for v in details))
            if row.get("similarity") is not None:
                st.caption(f"검색어와 가장 가까운 요건 · 유사도 {row['similarity']:.3f}")
            show_excerpt(row["excerpt"])
            with st.container(horizontal=True):
                if row["source_url"]:
                    st.link_button("공고 원문", row["source_url"])
                if latest and 1 <= i <= len(dialog.jobs) and dialog.jobs[i - 1]["posting_job_id"] == row["posting_job_id"]:
                    key = f"{len(dialog.turns)}-{i}"
                    if st.button("지원 조건 분석", key=f"pick{key}"):
                        queue(f"{i}번째 공고에서 내가 충족하는 조건은 뭐야?", "analyze")
                    if st.button("준비 로드맵", key=f"plan{key}"):
                        queue(f"{i}번째 공고의 준비 로드맵을 알려줘", "roadmap")


def _analysis_body(reply, notes):
    """상담 문구는 그대로 두고, 분석 요약에서 아래 표와 겹치는 항목만 뺀다."""
    role, separator, body = reply["answer"].partition(" 지원 요건을 비교했습니다.\n")
    if not separator or role.split() != reply["sources"][0]["role"].split():
        return None

    # 이전 대화는 공고 원문의 개행이 요약에도 남아 있다. 줄을 거르기 전에 복원한다.
    values = [c[field] for c in reply["checks"] for field in ("evidence", "name")]
    for value in values + (notes or []):
        if value and ("\n" in value or "\r" in value) and value.strip():
            body = body.replace(value, " ".join(value.split()))
    skip = ("필수 요건 중 ", "우대 요건 중 ")
    if notes:
        skip += ("필수 · 확인 필요:", "필수 · 미충족:", "필수 · 추가 확인:", "우대 · 추가 확인:")
    return "\n".join(line for line in body.splitlines() if not line.startswith(skip))


def show_turn(turn, dialog, latest, *, number=None):
    st.chat_message("user").text(turn["message"])
    reply, plan = turn["reply"], turn["plan"]
    goal = plan and reply["status"] == "ok" and turn.get("profile") is not None
    with st.chat_message("assistant"):
        answer = reply["answer"]
        if goal:  # 부트캠프·인턴은 아래에서 오르는 점수와 함께 보여준다
            answer = answer.split(HEADER)[0]
        if reply["checks"] and not plan and reply["sources"]:
            job = reply["sources"][0]
            body = _analysis_body(reply, turn.get("check_notes"))
            if body is not None:
                title = " ".join(f"{job['company']} · {job['role']}".split())
                st.markdown(f"**{title}**")
                answer = body
        if answer:
            {"error": st.error, "no_data": st.info}.get(reply["status"], st.markdown)(answer)
        if reply["status"] != "ok":
            return
        if plan:
            job = turn["analysis"]["sources"][0]
            st.caption(f"{job['company']} · {job['role']} 기준")
            if plan["certificates"]:
                show_certificates(plan["certificates"])
            if goal:
                key = f"goal{number or len(dialog.turns)}-{st.session_state.form_version}-"
                show_goal(turn, dialog, key, latest=latest)
        elif reply["checks"]:
            show_checks(reply["checks"], turn.get("check_notes"))
            if latest and dialog.job_id and st.button("이 공고의 준비 로드맵 보기"):
                queue("이 공고의 준비 로드맵과 자격증 일정을 알려줘", "roadmap")
        elif turn.get("references"):
            for row in turn["references"]:
                with st.container(border=True):
                    st.markdown(f"**{row['title']} · {row['header']}**")
                    st.text(" ".join(row["evidence"].split()))
                    if row["url"]:
                        st.link_button("원문 확인", row["url"])
        else:
            show_jobs(reply["sources"], dialog, latest, reply.get("related_job_ids"), turn.get("job_numbers"))
        if reply["stats"]:
            s = reply["stats"]
            st.caption(f"{s['skill']} 언급: 모집 직무 {s['total']}개 중 {s['matched']}개")


def get_dialog():
    """상담과 내 이력 화면이 같은 대화와 프로필을 쓴다."""
    if "common_dialog" not in st.session_state:
        chat, analyze, real = load_backend()
        st.session_state.common_dialog = Dialog(chat, analyze, build_roadmap)
        st.session_state.real_backend, st.session_state.form_version = real, 0
    return st.session_state.common_dialog


def main():
    dialog = get_dialog()
    new_chat = st.sidebar.empty()
    history.sync(dialog)

    st.title("CareerChat")
    # 저장 응답으로 본문이 다시 실행돼도 클릭이 유실되지 않도록 동기화 전에 전환한다.
    new_chat.button("새 대화", icon=":material/add:", width="stretch", key="new_chat",
                    on_click=history.switch, args=(dialog,))
    profile_form(dialog)
    show_history(dialog)
    history.history_list(dialog)
    if not st.session_state.real_backend:
        st.warning("가상 예제로 실행 중이에요. A·B의 기능이 합쳐지면 실제 공고로 바뀌어요.")

    if not dialog.turns and not rows_from(dialog.profile):
        st.info("먼저 위쪽 **내 이력**에서 이력서를 넣으면, 적합도 순으로 추천받고 목표까지 계획을 세울 수 있어요.")
    if not dialog.turns:
        st.subheader("어떤 일을 찾고 있나요?")
        st.write("희망 지역이나 직무를 알려 주세요. 추천 공고에서 지원 조건을 비교하고 준비 계획까지 이어갈 수 있어요.")
        for text in EXAMPLES:
            if st.button(text, width="stretch"):
                queue(text)
    last = dialog.turns[-1] if dialog.turns else {}
    previous_goal = last.get("goal_view")
    for i, turn in enumerate(dialog.turns, 1):
        show_turn(turn, dialog, i == len(dialog.turns), number=i)

    pending = st.session_state.pop("pending", None)
    message = st.chat_input("희망 조건을 입력하거나 추천 공고에 대해 질문하세요", max_chars=1600,
                            key=f"question-{st.session_state.book['active']}")
    action = None
    if pending:
        message, action = pending
    if message:
        new_chat.button("새 대화", icon=":material/add:", width="stretch", disabled=True, key="new_chat_busy")
        with st.spinner("답변을 준비하고 있어요."):
            fields = history.PROFILE
            before = deepcopy({k: dialog.profile.get(k) for k in fields})
            dialog.ask(message, action=action)
            if any(dialog.profile.get(k) != v for k, v in before.items()):
                st.session_state.form_version += 1
    # 다음 질문을 기다리지 않고 저장한다. 같은 실행에 새 입력도 왔다면 둘을 함께 보낸다.
    if message or previous_goal != last.get("goal_view"):
        history.snapshot(st.session_state.book, dialog)
        history.persist()
        st.rerun()


if __name__ == "__main__":
    main()
