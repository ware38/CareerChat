"""Streamlit A 화면. 공통 UI에서는 render()를 호출한다."""
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
import sys

import streamlit as st

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ingestion.prototype import DB
from rag.recommend import candidates, presets, recommend, tokens


def safe(value):
    return escape(str(value or ""))


STYLE = """
<style>
.stMainBlockContainer{max-width:1220px;padding-top:3.4rem;padding-bottom:3rem}
[data-testid="stSidebar"]{background:#f4f7f6;border-right:1px solid #e2ebe8}
[data-testid="stSidebarUserContent"]{padding-top:1.6rem}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]{gap:.8rem}
[data-testid="stVerticalBlockBorderWrapper"]{border-color:#dce6e3!important}
.brand{font-size:23px;font-weight:850;letter-spacing:-1px;margin-bottom:10px}
.brand b{display:inline-block;background:#096855;color:white;padding:3px 10px;border-radius:10px;margin-right:9px}
.overline{font-size:11px;letter-spacing:1.8px;font-weight:800;color:#08705b;margin:2px 0 6px}
.headline{font-size:clamp(26px,3vw,36px);font-weight:800;letter-spacing:-1.5px;line-height:1.3}
.sub{font-size:14px;color:#546973;margin:7px 0 8px;line-height:1.6}
.num{font-size:13px;color:#08715c;font-weight:750;letter-spacing:1px}
.job{font-weight:800;font-size:22px;letter-spacing:-.7px;margin:3px 0}
.meta{font-size:14px;color:#536971;line-height:1.65}
.pill{display:inline-block;background:#e2f4eb;color:#106249;font-size:12px;padding:4px 9px;
border-radius:6px;font-weight:650;margin:2px 5px 2px 0}
.proof{border-left:3px solid #50b999;padding:10px 14px;margin:12px 0 3px;
background:#f3f9f7;font-size:14px;line-height:1.7;border-radius:0 7px 7px 0}
.proof b{display:block;color:#126553;font-size:12px;margin-bottom:2px}
.rule{font-size:14px;padding:9px 0;border-bottom:1px solid #e8eeec;line-height:1.6}
.rule span{color:#657781;margin-right:9px;font-size:12px}
</style>"""


def html(body):
    st.markdown(body, unsafe_allow_html=True)


@st.cache_data(show_spinner=False)
def read_presets(timestamp):
    return presets()


def render():
    st.session_state.pop("posting_job_id", None)
    st.session_state.pop("selected_job", None)
    html(STYLE)
    with st.sidebar:
        html('<div class="brand"><b>C</b>CareerChat</div>')
        source = st.radio("데이터", ["로컬 시연", "Supabase"], horizontal=True, index=0 if DB.exists() else 1)
        st.subheader("내 프로필")
        track = st.radio("지원 전형", ["신입", "경력"], horizontal=True)
        years = st.number_input("경력 연수", 0, 60, 3) if track == "경력" else 0
        skills = st.text_input("기술 · 쉼표로 구분", "네트워크, VPN, 클라우드")
        certs = st.text_input("보유 자격증", "정보처리기사")
        with st.expander("역량 분석용 추가 정보"):
            major = st.text_input("전공", "소프트웨어")
            gpa = st.number_input("학점 · 4.5 만점", 0., 4.5, 3.7, .1)
            projects = st.text_area("프로젝트 경험", placeholder="한 줄에 하나씩 입력하세요")
            st.caption("전공·학점·프로젝트는 B의 분석에 전달하며 추천 순위에는 반영하지 않아요.")
        st.subheader("근무 조건")
        region = st.selectbox("선호 지역", ["전국","서울","부산","광주","전남","대구","울산","경기"], index=1)
        strict = st.checkbox("선호 지역만 보기", disabled=region=="전국")
        employment = st.selectbox("고용형태", ["전체","정규직","계약직","인턴","채용연계형 인턴"])
        priority = st.radio("가장 중요한 기준", ["직무","보유 역량","근무지"], horizontal=True)
    profile = dict(major=major, gpa=gpa, gpa_scale=4.5, career=track, experience_years=years,
                   skills=tokens(skills), certificates=tokens(certs), projects=projects.splitlines(),
                   preferences={"location": [region]} if region != "전국" else {})
    st.session_state["profile"] = profile
    local = source == "로컬 시연"
    html('<div class="overline">CAREERCHAT &nbsp; / &nbsp; 01 &nbsp; RECOMMEND</div>'
         '<div class="headline">내 조건에 맞는 포지션 찾기</div>'
         '<div class="sub">관심 업무와 가까운 공고를 찾고, 추천 근거를 원문에서 확인하세요.</div>')
    if local and not DB.exists():
        st.info("로컬 시연 자료가 없습니다. 왼쪽에서 Supabase를 선택하세요.")
        return
    file = DB.parent / "vectors.json"
    qs = read_presets(file.stat().st_mtime_ns if file.exists() else 0)
    left,right = st.columns([1.35,1])
    interest = left.selectbox("관심 업무 · 의미 검색", [*qs,"키워드만 검색","직접 질문 입력"])
    keyword = right.text_input("공고 안에서 찾기", placeholder="예: 클라우드, VPN, CCNA")
    vector = qs.get(interest)
    if interest == "직접 질문 입력":
        text = st.text_input("찾고 싶은 업무나 경험", placeholder="예: 고객사 네트워크를 운영하는 일")
        if st.button("질문 임베딩 생성", disabled=not text.strip(), help="입력한 질문만 OpenAI에 전송하며 비용이 발생합니다."):
            from rag.vectors import query_vector
            try:
                st.session_state["custom_vector"] = (text, query_vector(text))
            except Exception:
                st.error("질문 임베딩을 만들지 못했어요. API 키와 네트워크를 확인하세요.")
        last, vector = st.session_state.get("custom_vector",(None,None))
        if text != last:
            vector = None
            st.caption("질문 입력 후 버튼을 누르세요. 현재는 키워드만 적용됩니다.")
    st.caption("진인프라 1개 공고 · 7개 포지션 · 수집 시점 기준 · 외부 API 없이 기본 질문 검색 가능"
               if local else "Supabase · 접수 중으로 확인된 공고만 표시")
    try:
        rows = candidates(track, "local" if local else "supabase", vector)
    except Exception:
        st.error("데이터를 불러올 수 없어요. DB 연결을 확인하거나 로컬 시연으로 전환하세요.")
        return
    hits = recommend(rows, profile, region=region, employment=employment, priority=priority,
                     keyword=keyword, strict=strict, top_k=10)
    if not hits:
        st.info("이 조건에 맞는 포지션이 없어요. 검색어를 지우거나 지역·고용형태 조건을 넓혀 보세요.")
        return
    st.subheader(f"추천 포지션 {len(hits)}개")
    with st.expander("추천 순위 계산 기준"):
        st.write("지원 전형과 경력 연수, 고용형태를 먼저 적용합니다. 지역은 ‘선호 지역만 보기’를 켰을 때만 필수입니다.")
        weights = {"직무":"70 / 20 / 10", "보유 역량":"30 / 60 / 10", "근무지":"30 / 15 / 55"}
        st.write(f"원문 유사도 / 보유 키워드 일치 / 선호 지역 순으로 가중치 {weights[priority]}을 적용합니다. 키워드는 최대 4개까지 반영합니다.")
        st.caption("유사도는 질문과 원문 간 코사인 유사도입니다. 합격 가능성이나 지원 자격 충족 여부를 의미하지 않습니다.")
    for idx, hit in enumerate(hits,1):
        with st.container(border=True):
            a,b = st.columns([3,1])
            with a:
                html(f'<div class="num">{idx:02d} &nbsp; {safe(hit["company"])}</div>'
                     f'<div class="job">{safe(hit["role"])}</div>'
                     f'<div class="meta">{safe(hit["location"] or "지역 미기재")} &nbsp; · &nbsp; {safe(hit["employment_type"] or "고용형태 미기재")} &nbsp; · &nbsp; {safe(hit["career"])}</div>')
            with b:
                if urlsplit(hit["source_url"] or "").scheme in ("http","https"):
                    st.link_button("공고 원문 ↗",hit["source_url"],width="stretch")
                if "similarity" in hit["best"]:
                    st.caption(f'원문 유사도 {hit["best"]["similarity"]:.3f}')
            tags = (["선호 지역"] if hit["local"] else []) + [f"{t} 언급" for t in hit["matched"]]
            best = hit["best"]
            label = "필수" if best["kind"]=="required" else "우대"
            html("".join(f'<span class="pill">{safe(t)}</span>' for t in tags) +
                 f'<div class="proof"><b>추천 근거 · {label}</b>{safe(best["evidence"])}</div>')
            reqs = hit["requirements"]
            n = sum(r["kind"]=="required" for r in reqs)
            with st.expander(f"지원 조건 전체 보기　 필수 {n}개 · 우대 {len(reqs)-n}개"):
                for kind, name in [("required","필수 조건"),("preferred","우대 사항")]:
                    st.markdown(f"**{name}**")
                    html("".join(f'<div class="rule"><span>{safe(r["applies_to"])}</span>{safe(r["evidence"])}</div>'
                                 for r in reqs if r["kind"]==kind) or "기재 없음")
            key = (source,hit["posting_job_id"])
            if st.button("포지션 선택" if st.session_state.get("choice")!=key else "✓ 선택한 포지션",
                         key=f"select-{key}", type="primary" if st.session_state.get("choice")==key else "secondary"):
                st.session_state["choice"]=key
                st.rerun()
            if st.session_state.get("choice")==key:
                st.session_state["selected_job"]=hit
                if not local:
                    st.session_state["posting_job_id"]=hit["posting_job_id"]
                st.caption("로컬 시연용 선택 · 서버 분석에는 Supabase에서 다시 선택하세요." if local
                           else f'분석용 포지션 ID {hit["posting_job_id"]} · 프로필과 함께 선택됨')


if __name__ == "__main__":
    st.set_page_config(page_title="CareerChat · 공고 추천", layout="wide", initial_sidebar_state="expanded")
    render()
