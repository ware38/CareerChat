"""C 담당. 취업 준비 로드맵 화면.  실행: python -m streamlit run frontend/roadmap.py"""
import json
import sys
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

from agent.roadmap import build_roadmap  # noqa: E402

RESULT = {"met": "충족", "unmet": "미충족", "unknown": "확인 필요"}


def load_input():
    """추천 화면에서 고른 포지션이 있으면 B의 분석을 쓰고, 없으면 예시를 쓴다."""
    job_id, profile = st.session_state.get("posting_job_id"), st.session_state.get("profile")
    if job_id is not None and profile:
        try:
            from agent.analysis import analyze_skills
        except ModuleNotFoundError:
            st.warning("B의 분석 기능이 아직 연결되지 않아 예시를 보여드려요.")
        else:
            with st.spinner("선택한 공고의 지원 조건을 확인하고 있어요."):
                return analyze_skills(job_id, profile), profile, False
    example = json.loads((HERE / "roadmap_example.json").read_text(encoding="utf-8"))
    return example["analysis"], example["profile"], True


def show_checks(checks):
    st.table([{"구분": "필수" if c["kind"] == "required" else "우대", "조건": " ".join(c["name"].split()),
               "결과": RESULT[c["result"]], "공고 근거": " ".join(c["evidence"].split())} for c in checks])


def show_certificates(rows):
    st.subheader("자격증 일정")
    known = [r for r in rows if r["exam_date"]]
    if known:
        st.table([{"자격증": r["name"], "접수 시작": r["registration_start"] or "미확인",
                   "접수 마감": r["registration_end"] or "미확인", "필기시험 시작": r["exam_date"], "출처": f"[공식 자료]({r['source_url']})"} for r in known])
        st.caption("공단 조회 결과와 고용노동부 공고에서 확인한 필기시험 일정이에요. 시험일은 기간의 첫날이니, 접수 전에 공식 사이트에서 다시 확인하세요.")
    for r in rows:
        if not r["exam_date"]:
            st.markdown(f"**{r['name']}** 일정 미확인 · [공식 사이트에서 확인]({r['source_url']})")


def show_roadmap(analysis, profile):
    # 포지션이나 프로필이 달라지면 새로 만든다
    key = json.dumps([analysis, profile], ensure_ascii=False, sort_keys=True)
    if st.session_state.get("roadmap_key") != key:
        with st.spinner("준비 순서와 시험 일정을 찾고 있어요."):
            st.session_state.roadmap = build_roadmap(analysis, profile)
        st.session_state.roadmap_key = key
    plan = st.session_state.roadmap
    if plan["status"] == "error":
        st.error(plan["answer"])
        return
    if plan["status"] == "no_data":
        st.info(plan["answer"])
        return

    job = analysis["sources"][0]
    st.subheader(f"{job['company']} · {job['role']}")
    show_checks(analysis["checks"])
    st.subheader("준비 순서")
    st.markdown(plan["answer"])
    if plan["certificates"]:
        show_certificates(plan["certificates"])


def main():
    st.title("취업 준비 로드맵")
    analysis, profile, example = load_input()
    if example:
        st.info("예시 데이터예요. 추천 화면에서 공고를 하나 고르면 그 공고로 바뀌어요.")
    show_roadmap(analysis, profile)


if __name__ == "__main__":
    main()
