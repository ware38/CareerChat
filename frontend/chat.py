"""C 담당. 공통 채팅 화면. 추천 → 선택 → 분석 → 로드맵을 한 대화에서 잇는다."""
import sys
from copy import deepcopy
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.roadmap import build_roadmap  # noqa: E402
from frontend.dialog import Dialog  # noqa: E402
from frontend.roadmap import show_certificates, show_checks  # noqa: E402

EXAMPLES = ["서울에서 일할 신입 공고를 추천해줘", "두 번째 공고에서 내가 충족하는 조건은 뭐야?",
            "그럼 뭘 먼저 준비해야 해? 자격증 일정도 알려줘"]


def load_backend():
    """B의 chat과 analyze_skills가 둘 다 있으면 실제 기능, 없으면 가상 예제를 쓴다."""
    try:
        from agent.analysis import analyze_skills
        from agent.chat import chat
        return chat, analyze_skills, True
    except ModuleNotFoundError as error:
        if error.name not in ("agent.analysis", "agent.chat"):
            raise  # 설치가 빠진 경우를 예제로 덮어 숨기지 않는다
    from frontend.sample_backend import analyze_skills, chat
    return chat, analyze_skills, False


def split(text):
    return [v.strip() for v in text.replace("\n", ",").split(",") if v.strip()]


def profile_form(dialog):
    p, version = dialog.profile, st.session_state.form_version
    with st.sidebar.form(f"profile{version}"):
        st.subheader("내 프로필")
        major = st.text_input("전공", p["major"] or "", key=f"major-{version}")
        career = st.selectbox("구분", ["선택 안 함", "신입", "경력"],
                              key=f"career-{version}", index=["선택 안 함", "신입", "경력"].index(p["career"] or "선택 안 함"))
        years = st.number_input(
            "경력 연수", 0.0, 100.0, float(p["experience_years"] or 0),
            step=0.5, key=f"years-{version}", help="경력일 때만 써요.",
        )
        skills = st.text_input("기술", ", ".join(p["skills"]), key=f"skills-{version}", placeholder="SQL, Python")
        certificates = st.text_input("자격증", ", ".join(p["certificates"]), key=f"certs-{version}", placeholder="SQLD")
        projects = st.text_area("프로젝트", "\n".join(p["projects"]), key=f"projects-{version}", placeholder="한 줄에 하나씩")
        if st.form_submit_button("저장", width="stretch"):
            career = None if career == "선택 안 함" else career
            dialog.profile = dict(p, major=major.strip() or None, career=career,
                                  experience_years={"신입": 0, "경력": years}.get(career),
                                  skills=split(skills), certificates=split(certificates),
                                  projects=[v.strip() for v in projects.splitlines() if v.strip()])
            st.toast("프로필을 저장했어요. 다음 질문부터 반영돼요.")
    st.sidebar.caption("이 대화에서만 쓰고 저장하지 않아요. 연락처는 입력하지 마세요.")


def show_jobs(rows, dialog, latest):
    for i, row in enumerate(rows, 1):
        with st.container(border=True):
            st.markdown(f"**{i}. {row['company']} · {row['role']}**")
            details = [row["location"], row["career"], row["employment_type"]]
            st.caption(" · ".join(v or "미기재" for v in details))
            st.text(row["excerpt"])
            if row["source_url"]:
                st.link_button("공고 원문", row["source_url"])
            if latest and st.button("이 공고 조건 확인", key=f"pick{len(dialog.turns)}-{i}"):
                st.session_state.pending = f"{i}번째 공고에서 내가 충족하는 조건은 뭐야?"
                st.rerun()


def show_turn(turn, dialog, latest):
    st.chat_message("user").text(turn["message"])
    reply, plan = turn["reply"], turn["plan"]
    with st.chat_message("assistant"):
        {"error": st.error, "no_data": st.info}.get(reply["status"], st.markdown)(reply["answer"])
        if reply["status"] != "ok":
            return
        if plan:
            job = turn["analysis"]["sources"][0]
            st.caption(f"{job['company']} · {job['role']} 기준")
            if plan["certificates"]:
                show_certificates(plan["certificates"])
        elif reply["checks"]:
            show_checks(reply["checks"])
        else:
            show_jobs(reply["sources"], dialog, latest)
        if reply["stats"]:
            s = reply["stats"]
            st.caption(f"{s['skill']} 언급: 모집 직무 {s['total']}개 중 {s['matched']}개")


def main():
    if "common_dialog" not in st.session_state:
        chat, analyze, real = load_backend()
        st.session_state.common_dialog = Dialog(chat, analyze, build_roadmap)
        st.session_state.real_backend, st.session_state.form_version = real, 0
    dialog = st.session_state.common_dialog

    title, button = st.columns([4, 1], vertical_alignment="center")
    title.title("CareerChat")
    if button.button("새 대화", width="stretch"):
        dialog.reset()
        st.session_state.pop("pending", None)
        st.session_state.form_version += 1
        st.rerun()
    profile_form(dialog)
    if not st.session_state.real_backend:
        st.warning("가상 예제로 실행 중이에요. A·B의 기능이 합쳐지면 실제 공고로 바뀌어요.")

    if not dialog.turns:
        st.write("경험이나 희망 조건을 말해 주세요. 이렇게 이어서 물어볼 수 있어요.")
        for text in EXAMPLES:
            st.markdown(f"- {text}")
    for i, turn in enumerate(dialog.turns, 1):
        show_turn(turn, dialog, i == len(dialog.turns))

    message = st.chat_input("질문을 입력해 주세요", max_chars=1600) or st.session_state.pop("pending", None)
    if message:
        with st.spinner("답변을 준비하고 있어요."):
            fields = ("major", "career", "experience_years", "skills", "certificates", "projects")
            before = deepcopy({k: dialog.profile.get(k) for k in fields})
            dialog.ask(message)
            if any(dialog.profile.get(k) != v for k, v in before.items()):
                st.session_state.form_version += 1
        st.rerun()


if __name__ == "__main__":
    main()
