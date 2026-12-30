"""이 브라우저의 기본 프로필과 대화별 상담 상태를 JSON으로 보관한다."""
import json
from copy import deepcopy
from uuid import uuid4

import streamlit as st

# 로컬 저장소는 문자열만 보관한다. 탭 간 충돌이 나면 기존 기록을 덮어쓰지 않는다.
storage = st.components.v2.component("careerchat_history", js="""
export default function({data, setStateValue}) {
    if (!data) return;
    const key = "careerchat.history.v1";
    const send = result => setStateValue("response", {id: data.id, ...result});
    try {
        const saved = localStorage.getItem(key);
        if (data.op === "read") {
            send({value: saved});
            return;
        }
        const version = saved ? JSON.parse(saved).version : null;
        if (version !== data.id && ![].concat(data.previous).includes(version)) {
            send({error: "conflict"});
            return;
        }
        localStorage.setItem(key, data.value);
        send({ok: true});
    } catch (error) {
        send({error: error.name === "QuotaExceededError" ? "quota" : "unavailable"});
    }
}
""")

FIELDS = ("profile", "turns", "jobs", "job_id", "search_career", "goal")
PROFILE = ("major", "gpa", "gpa_scale", "evidence", "career", "experience_years", "skills", "certificates", "projects")


def empty():
    return dict(version=None, profile={}, active=None, chats={})


def restore(dialog, book):
    dialog.reset()
    record = book["chats"].get(book["active"])
    if record:
        for field in FIELDS:
            if field != "goal" or field in record:  # 목표가 생기기 전에 저장한 대화
                setattr(dialog, field, deepcopy(record[field]))
    else:
        dialog.profile.update(deepcopy(book["profile"]))


def snapshot(book, dialog, *, save_profile=False):
    if save_profile:
        book["profile"] = {k: deepcopy(dialog.profile.get(k)) for k in PROFILE}
    if dialog.turns:
        key = book["active"] or uuid4().hex
        book["active"] = key
        book["chats"].pop(key, None)
        book["chats"][key] = {k: deepcopy(getattr(dialog, k)) for k in FIELDS}


def persist():
    state = st.session_state
    if state.get("storage_error") in ("conflict", "unavailable"):
        return
    book, waiting = state.book, state.get("storage_request")
    # 앞선 저장이 끝나기 전에 또 바뀌면 두 저장본 모두 이 탭이 쓴 것이다
    previous = waiting["previous"] + [waiting["id"]] if waiting and waiting["op"] == "write" else [state.saved_version]
    version = uuid4().hex
    book["version"] = version
    state.storage_request = dict(op="write", id=version, previous=previous,
                                 value=json.dumps(book, ensure_ascii=False, allow_nan=False))


def sync(dialog):
    state = st.session_state
    if "book" not in state:
        state.book = empty()
        state.saved_version = None
        state.storage_request = dict(op="read", id=uuid4().hex)
    request = state.storage_request
    result = storage(key="browser_history", data=request, on_response_change=lambda: None)
    response = result.response
    if request and response and response["id"] == request["id"]:
        state.storage_request = None
        state.storage_error = response.get("error")
        if not state.storage_error and request["op"] == "read":
            try:
                book = json.loads(response["value"]) if response["value"] else empty()
                if not isinstance(book["chats"], dict) or not isinstance(book["profile"], dict):
                    raise ValueError
                restore(dialog, book)
                state.saved_version = book["version"]
                state.book = book
            except (KeyError, TypeError, ValueError, AttributeError):
                state.storage_error = "unavailable"
                dialog.reset()
        elif response.get("ok"):
            state.saved_version = request["id"]
    if state.storage_request and request["op"] == "read":
        st.caption("저장된 대화를 불러오는 중…")
        st.stop()
    if state.get("storage_error"):
        st.sidebar.warning({
            "quota": "브라우저 저장 공간이 부족해요. 이전 대화를 삭제해 주세요.",
            "conflict": "다른 탭에서 기록이 변경돼 저장을 멈췄어요. 새로고침하면 최신 기록을 불러옵니다.",
            "unavailable": "브라우저 저장 공간을 사용할 수 없어 이번 세션에서만 유지돼요.",
        }[state.storage_error])
    elif state.storage_request:
        st.sidebar.caption("이 브라우저에 저장 중…")
    else:
        st.sidebar.caption("이 브라우저에 프로필과 대화가 저장돼요. 공용 PC에서는 사용에 주의하세요.")


def clear_resume_editor():
    """이력서 검토용 임시 표와 기본 정보가 다른 대화로 넘어가지 않게 한다."""
    state = st.session_state
    for field in ("resume_rows", "resume_basic", "resume_saved"):
        state.pop(field, None)
    state.resume_version = state.get("resume_version", 0) + 1


def switch(dialog, key=None):
    """버튼 콜백에서 대화를 전환한다. 콜백 뒤 Streamlit이 화면을 다시 그린다."""
    state = st.session_state
    state.book["active"] = key
    restore(dialog, state.book)
    clear_resume_editor()
    state.pop("pending", None)
    state.form_version += 1
    persist()


def history_list(dialog):
    book = st.session_state.book
    with st.sidebar:
        st.subheader("대화 기록")
        if not book["chats"]:
            st.caption("첫 질문을 보내면 여기에 저장돼요.")
        for key, chat in reversed(book["chats"].items()):
            title = " ".join(chat["turns"][0]["message"].split())
            st.button(title[:30] + ("…" if len(title) > 30 else ""), key=f"open-{key}",
                      type="primary" if key == book["active"] else "secondary",
                      help=title[:120], width="stretch", on_click=switch, args=(dialog, key))
        if book["active"]:
            with st.popover("현재 대화 삭제"):
                st.write("이 대화의 질문과 답변을 모두 삭제할까요?")
                if st.button("삭제하기", type="primary"):
                    del book["chats"][book["active"]]
                    switch(dialog)
                    st.rerun()
