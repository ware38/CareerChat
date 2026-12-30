"""C 담당. 이력서를 읽어 표로 채우고, 사용자가 확인한 이력만 프로필에 저장한다."""
import sys
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

from agent import resume  # noqa: E402
from agent.roadmap import _default_client  # noqa: E402
from frontend import history  # noqa: E402
from frontend.chat import get_dialog, split  # noqa: E402

COLUMNS = ["종류", "이름", "배우거나 쓴 기술", "개월", "결과물"]


def to_table(rows):
    return [dict(zip(COLUMNS, (r["type"], r["name"], ", ".join(r["skills"]), r["months"], r["output"]))) for r in rows]


def from_table(table):
    values = [[row.get(c) for c in COLUMNS] for row in table]
    return [dict(type=t, name=n or "", skills=split(s or ""), months=m, output=bool(o)) for t, n, s, m, o in values]


def show_reader(dialog):
    # 저장하거나 대화를 바꾼 뒤에는 이전 사람의 파일과 입력 원문도 비운다.
    version = st.session_state.form_version
    file = st.file_uploader("이력서 파일 (PDF, 워드)", type=["pdf", "docx"], key=f"resume_file-{version}")
    text_key = f"resume_text-{version}"
    if st.button("예시 이력서 넣기", help="가상 인물의 이력서예요."):
        st.session_state[text_key] = (HERE / "resume_example.txt").read_text(encoding="utf-8")
    text = st.text_area("또는 이력서 내용 붙여넣기", key=text_key, height=200)
    st.caption("파일은 저장하지 않고, 찾은 이력만 이 브라우저에 저장해요. 전화번호와 이메일은 지우고 AI(OpenAI)로 보내지만, "
               "이름과 주소처럼 남는 내용이 있을 수 있으니 미리 지우고 넣어 주세요.")
    if not st.button("이력 찾기", type="primary"):
        return
    history.clear_resume_editor()
    try:
        if file and text.strip():
            raise resume.ResumeError("이력서 파일과 입력한 내용 중 사용할 한 가지만 남겨 주세요.")
        if file:
            text = resume.read_file(file.name, file.getvalue())
        if len(text.strip()) < 20:
            raise resume.ResumeError("이력서 파일을 올리거나 내용을 붙여넣어 주세요.")
        client = _default_client()
        if client is None:
            raise resume.ResumeError("OpenAI API 키가 없어 자동으로 읽지 못해요. 아래 표에 직접 입력해 주세요.")
        with st.spinner("이력서에서 자격증, 교육, 프로젝트를 찾고 있어요."):
            found = resume.extract(text, client)
    except resume.ResumeError as error:
        st.error(str(error))
        return
    except UnicodeEncodeError:  # 이력서 글자는 extract에서 정리하므로 남는 원인은 키다
        print("[이력서 읽기 실패] OPENAI_API_KEY에 한글이나 특수문자가 있음")
        st.error("API 키에 한글이나 특수문자가 섞여 있어요. .env의 OPENAI_API_KEY를 확인해 주세요.")
        return
    except Exception as error:  # 이력서 내용이 로그에 남지 않게 종류만 적는다
        print(f"[이력서 읽기 실패] {type(error).__name__}")
        st.error("이력서를 읽는 중 문제가 생겼어요. 다시 시도하거나 아래 표에 직접 입력해 주세요.")
        return
    st.session_state.resume_rows = found["evidence"]
    st.session_state.resume_basic = {k: found[k] for k in ("major", "gpa", "gpa_scale", "career", "experience_years")
                                     if found.get(k) is not None}
    if found["evidence"]:
        st.success(f"이력 {len(found['evidence'])}개를 찾았어요. 아래에서 확인하고 저장해 주세요.")
    else:
        st.info("증명할 수 있는 이력을 찾지 못했어요. 아래 표에 직접 입력해 주세요.")


def main():
    dialog = get_dialog()
    history.sync(dialog)
    st.title("내 이력")
    st.write("자격증, 수료, 프로젝트처럼 **증명할 수 있는 이력**만 역량으로 인정해요.")
    show_reader(dialog)

    st.subheader("이력 확인")
    rows = st.session_state.get("resume_rows")
    table = st.data_editor(
        to_table(resume.rows_from(dialog.profile) if rows is None else rows) or [dict.fromkeys(COLUMNS)],
        key=f"resume_table{st.session_state.get('resume_version', 0)}", num_rows="dynamic", hide_index=True,
        column_config={
            "종류": st.column_config.SelectboxColumn(options=resume.TYPES, required=True, width=100),
            "이름": st.column_config.TextColumn(required=True, width=235),
            "배우거나 쓴 기술": st.column_config.TextColumn(help="쉼표로 나눠 주세요. 예: SQL, Python", width=170),
            "개월": st.column_config.NumberColumn(min_value=0, width=80, help="인턴은 꼭 적어 주세요."),
            "결과물": st.column_config.CheckboxColumn(width=85, help="보여줄 수 있는 결과물이 있으면 체크해 주세요."),
        })
    st.caption("수업·부트캠프·공모전에서 한 것은 '프로젝트', 혼자 취미로 만든 것은 '개인 프로젝트'예요.")
    if rows is not None:
        st.caption("저장하면 이 이력서로 기본 프로필을 교체하고 새 대화를 시작해요. 이전 대화와 당시 이력은 그대로 남아요.")
    if st.button("프로필에 저장", type="primary"):
        entries = from_table(table)
        if rows is not None:
            # 새 문서에는 과거 대화에서만 추가한 경험이나 검색 조건을 합치지 않는다.
            profile = resume.apply(st.session_state.resume_basic, entries)
            if not profile["evidence"] and not st.session_state.resume_basic:
                st.error("새 이력이 비어 있어요. 표에 한 가지 이상 입력한 뒤 저장해 주세요.")
                return
            if profile.get("career") == "신입":
                profile["experience_years"] = 0
            dialog.reset()
            dialog.profile.update(profile)
            st.session_state.book["active"] = None
            st.session_state.pop("pending", None)
        else:
            # 현재 표만 고친 경우에는 선택 공고와 대화에서 추가한 경험을 유지한다.
            dialog.profile = resume.apply(dialog.profile, entries)
        history.snapshot(st.session_state.book, dialog, save_profile=True)
        history.persist()
        st.session_state.form_version += 1
        history.clear_resume_editor()
        st.session_state.resume_saved = len(dialog.profile["evidence"])
        st.rerun()
    saved = st.session_state.get("resume_saved")  # 브라우저 저장이 끝나면 화면이 다시 그려지므로 지우지 않는다
    if saved is not None and st.session_state.get("resume_rows") is None:
        st.success(f"이력 {saved}개를 저장했어요. '상담'으로 돌아가 질문해 보세요.")


if __name__ == "__main__":
    main()
