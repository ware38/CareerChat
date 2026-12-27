"""공통 화면. 추천 채팅과 로드맵을 한 앱에서 연다.  실행: python -m streamlit run frontend/app.py"""
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
pages = [st.Page(HERE / "roadmap.py", title="준비 로드맵", icon=":material/route:")]
if (HERE / "recommendation.py").exists():  # A의 화면이 합쳐지면 첫 화면으로 쓴다
    pages.insert(0, st.Page(HERE / "recommendation.py", title="공고 추천", icon=":material/search:", default=True))
st.navigation(pages, position="top").run()
