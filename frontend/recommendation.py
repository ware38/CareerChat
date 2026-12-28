"""CareerChat Streamlit 대화 화면."""
from html import escape
from pathlib import Path
import sys
from urllib.parse import urlsplit

import streamlit as st

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.connection import DEMO_DB
from rag.conversation import Conversation
from rag.models import setting


ICON = """<svg viewBox="0 0 48 48" aria-hidden="true" fill="none">
<rect x="2" y="2" width="44" height="44" rx="15" fill="#04664f"/>
<path d="M13 18a5 5 0 0 1 5-5h12a5 5 0 0 1 5 5v9a5 5 0 0 1-5 5h-7l-8 5v-6a5 5 0 0 1-2-4z" fill="#fff"/>
<path d="M18 25l4-4 4 3 5-6m-5 0h5v5" stroke="#06745a" stroke-linejoin="round" stroke-linecap="round" stroke-width="2.2"/></svg>"""
CSS = Path(__file__).with_suffix(".css").read_text(encoding="utf-8")

PROMPTS = [
    ("신입인데 서울에서 지원할 곳을 찾아줘", ":material/travel_explore:"),
    ("정보처리기사가 있으면 어디에 유리해?", ":material/workspace_premium:"),
    ("클라우드 SE 신입 필수 조건이 뭐야?", ":material/cloud_queue:"),
    ("경력 3년이야. 정규직을 추천해 줘", ":material/business_center:"),
    ("직무별 SQL 요구 비율은?", ":material/bar_chart:"),
    ("기업 규모별 요구 역량 통계 보여줘", ":material/analytics:"),
]


def response(reply):
    st.markdown('<div class="bot">'+ICON+'CareerChat</div>', unsafe_allow_html=True)
    st.markdown(reply["answer"])
    sources = reply["sources"]
    if sources:
        links = []
        for i, item in enumerate(sources,1):
            link = item["url"] or ""
            title = escape(item["title"])
            if urlsplit(link).scheme in ("https","http"):
                title = f'<a target="_blank" rel="noopener noreferrer" href="{escape(link)}">{title} ↗</a>'
            if item.get("grade") == "B":
                st.markdown(f'<div class="ref">{title}<br><small>{escape(item["header"])}</small><br>'
                            f'{escape(item["evidence"])}</div>', unsafe_allow_html=True)
            elif not reply["detail"]:
                label = {"required":"관련 직무 · 필수 · ", "preferred":"관련 직무 · 우대 · "}.get(item.get("related_kind"), "")
                overlap = "　".join(f'{name} 키워드 일치 · {escape(", ".join(item[key]))}'
                                   for name, key in (("필수", "matched_required"), ("우대", "matched_preferred"))
                                   if item.get(key))
                notes = [escape(s) for s in item.get("reasons", [])]
                if overlap:
                    notes.append(overlap)
                reason = "<small>" + "　".join(notes) + "</small><br>" if notes else ""
                check = item.get("check")
                extra = ("<br><small>내 프로필에서 확인할 필수 요건 · " + escape(check) + "</small>"
                         if check and check != item["evidence"] else "")
                if check == item["evidence"] and not label:
                    label = "확인할 필수 요건 · "
                st.markdown(f'<div class="ref"><b>{i}.</b>{title}　<small>{escape(item["company"])} · '
                            f'{escape(item["employment"] or "고용형태 미기재")}</small><br>'
                            f'{reason}{label}{escape(item["evidence"])}{extra}</div>',unsafe_allow_html=True)
            else:
                links.append(title)
        if links:
            st.markdown('<div class="ref"><small>공고 원문　</small>'+"　".join(links)+"</div>",unsafe_allow_html=True)
    if reply["mode"] != "OpenAI · 공고 검색":
        st.caption(reply["mode"])


def render():
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)
    brand, reset, options = st.columns([5,1.5,1.3],vertical_alignment="center")
    brand.markdown('<div class="brand">'+ICON+'CareerChat</div>', unsafe_allow_html=True)
    clear = reset.button("새 대화",icon=":material/edit_square:",width="stretch")
    with options.popover("설정",width="stretch"):
        sources = ["로컬 시연", "Supabase"] if DEMO_DB.exists() else ["Supabase"]
        source = "local" if st.radio("공고 데이터",sources)=="로컬 시연" else "supabase"
        online = st.toggle("AI 답변",value=bool(setting("OPENAI_API_KEY")),disabled=not setting("OPENAI_API_KEY"))
        st.caption("AI 답변을 켜면 최근 대화와 검색한 공고 요건을 OpenAI에 전송합니다. 끄면 기본 검색만 사용합니다. 설정을 바꾸면 새 대화를 시작합니다.")
    if clear or "dialog" not in st.session_state or st.session_state.dialog.source != source or st.session_state.get("online") != online:
        st.session_state.online = online
        st.session_state.dialog = Conversation(source)
        st.session_state.turns = []
        st.session_state.pop("pending",None)
        st.session_state.pop("posting_job_id",None)
    dialog, turns = st.session_state.dialog, st.session_state.turns
    st.session_state.profile = dialog.profile
    if dialog.profile:
        from rag.profile import describe
        with st.expander("내 프로필 · 현재 대화"):
            st.text(describe(dialog.profile))
            st.caption("대화에서 입력한 정보예요. ‘학점은 3.8로 정정’, ‘SQLD는 빼줘’처럼 수정할 수 있어요. 새 대화를 시작하면 초기화돼요.")
    scope = "진인프라 채용공고 1건 · 7개 포지션 · 수집 시점 기준" if source=="local" else "Supabase · 접수 중인 공고 기준"
    starter = None
    if not turns and "pending" not in st.session_state:
        st.markdown('<div class="hero">'+ICON+'<h1>어떤 일을 찾고 있어요?</h1>'
                    '<p>쌓아 온 경험이나 원하는 근무 조건을 편하게 말해 주세요.<br>'
                    '공고를 찾아보고, 어떤 점이 유리한지 함께 살펴볼게요.</p></div>',unsafe_allow_html=True)
        prompts = list(PROMPTS)
        if source == "supabase":
            prompts[3] = ("전산세무 2급이 있어. 회계 신입 공고 추천해줘", ":material/calculate:")
            if online:
                prompts.extend([("회계 직무에 필요한 자격증은?", ":material/school:"),
                                ("백엔드 직무에 필요한 역량은?", ":material/code:")])
        for i,(msg,icon) in enumerate(prompts):
            if i%2==0:
                cols=st.columns(2)
            if cols[i%2].button(msg, icon=icon, width="stretch",key=f"starter{i}"):
                starter=msg
        st.markdown(f'<div class="scope">{scope}<br>AI 답변은 OpenAI를 사용합니다. 연락처나 민감한 정보는 입력하지 마세요.</div>',unsafe_allow_html=True)
    else:
        st.caption(scope)
    for text,reply in turns:
        st.markdown(f'<div class="mymsg">{escape(text)}</div>',unsafe_allow_html=True)
        response(reply)
    message = st.chat_input("경험이나 희망 조건을 말해 주세요" if not turns else "이어서 물어보세요. 두 번째 공고의 우대사항은?",max_chars=1600,disabled="pending" in st.session_state)
    if (starter or message) and "pending" not in st.session_state:
        st.session_state.pending = starter or message
        st.rerun()
    if "pending" in st.session_state:
        text = st.session_state.pop("pending")
        st.markdown(f'<div class="mymsg">{escape(text)}</div>', unsafe_allow_html=True)
        status = st.empty()
        status.caption("질문에서 희망 조건을 확인하고 있어요…")
        try:
            reply = dialog.ask(text,online=online,progress=status.caption)
        except Exception:
            reply = dict(answer="공고를 불러오지 못했어요. 설정에서 데이터 연결을 확인하고 다시 질문해 주세요.",sources=[],mode="연결 오류")
        status.empty()
        turns.append((text,reply))
        st.session_state.profile = dialog.profile
        st.session_state.pop("posting_job_id",None)
        if source=="supabase" and len(dialog.selected)==1:
            st.session_state["posting_job_id"]=dialog.selected[0]
        st.rerun()


if __name__ == "__main__":
    st.set_page_config(page_title="CareerChat · 취업 상담",layout="centered",initial_sidebar_state="collapsed")
    render()
