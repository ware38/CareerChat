"""C 담당. 취업 준비 로드맵 화면.  실행: python -m streamlit run frontend/roadmap.py"""
import json
from html import escape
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
                return analyze_skills(job_id, profile, include_fit=True), profile, False
    example = json.loads((HERE / "roadmap_example.json").read_text(encoding="utf-8"))
    return example["analysis"], example["profile"], True


CHECK_STYLE = """
<style>
.cc-checks {font-size:0.95rem; line-height:1.55; color:inherit}
.cc-checks .cc-item {display:flex; align-items:baseline; gap:0.8rem; padding:0.58rem 0}
.cc-checks .cc-item + .cc-item {border-top:1px solid rgba(128,140,150,.22)}
.cc-checks .cc-text {min-width:0; flex:1; word-break:keep-all; overflow-wrap:anywhere}
.cc-checks .cc-note {font-size:0.86rem; margin-top:0.22rem; opacity:0.85}
.cc-checks .cc-tag {white-space:nowrap; flex:none; text-align:center; min-width:4.6rem;
  padding:0.12rem 0.48rem; border-radius:0.45rem; font-size:0.81rem; font-weight:600}
.cc-checks .met {color:#056247; background:#dbf4e9}
.cc-checks .unmet {color:#a32e25; background:#fee8e5}
.cc-checks .unknown {color:#80500b; background:#fff2d4}
.cc-checks details {font-size:0.87rem; margin-top:0.22rem}
.cc-checks summary {cursor:pointer; color:#096855; width:fit-content}
.cc-checks .cc-quote {border-left:2px solid #b5ccc4; margin-top:0.35rem; padding-left:0.7rem}
</style>
"""


def _check_row(check, note=""):
    def clean(value):
        return " ".join(value.split()).lstrip("·•▪◦ ")

    result = check["result"]
    label = RESULT[result]
    evidence = clean(check["evidence"])
    name = clean(check["name"]) or evidence
    detail = ""
    if evidence and evidence != name:
        detail = ('<details><summary>공고 원문 보기</summary>'
                  f'<div class="cc-quote">{escape(evidence)}</div></details>')
    if result == "unknown" and note:
        # 원문을 다시 붙인 안내는 이미 표시된 문장과 중복된다.
        if name == evidence:
            note = note.removesuffix(": " + evidence)
        if clean(note) not in (name, evidence):
            detail = f'<div class="cc-note">확인할 내용 · {escape(note)}</div>' + detail
    return (f'<div class="cc-item"><span class="cc-tag {result}">{label}</span>'
            f'<div class="cc-text">{escape(name)}{detail}</div></div>')


def show_checks(checks, notes=None):
    if any(c["result"] == "unknown" for c in checks):
        st.caption("‘확인 필요’는 현재 프로필만으로 충족 여부를 판단하기 어려운 항목이에요.")
    required = any(c["kind"] == "required" for c in checks)
    for kind, title in (("required", "필수 요건"), ("preferred", "우대 사항")):
        items = [(i, c) for i, c in enumerate(checks) if c["kind"] == kind]
        if not items:
            continue
        counts = {code: sum(c["result"] == code for _, c in items) for code in RESULT}
        summary = " · ".join(f"{RESULT[k]} {n}개" for k, n in counts.items() if n)
        with st.expander(f"**{title}**　{summary}", expanded=kind == "required" or not required):
            rows = "".join(_check_row(item, notes[i] if notes and i < len(notes) else "") for i, item in items)
            st.html(CHECK_STYLE + f'<div class="cc-checks">{rows}</div>')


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
    show_checks(analysis["checks"], (analysis.get("fit") or {}).get("check_notes"))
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
