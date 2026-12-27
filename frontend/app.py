"""공통 앱. 상담 채팅이 첫 화면이다.  실행: python -m streamlit run frontend/app.py"""
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
pages = [st.Page(HERE / "chat.py", title="상담", icon=":material/chat:", default=True)]
if (HERE / "recommendation.py").exists():  # A의 추천 화면이 합쳐지면 함께 보여준다
    pages.append(st.Page(HERE / "recommendation.py", title="공고 추천", icon=":material/search:"))
pages.append(st.Page(HERE / "roadmap.py", title="로드맵 예시", icon=":material/route:"))
st.navigation(pages, position="top").run()
