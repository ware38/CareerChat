"""CareerChat 통합 상담 화면. python -m streamlit run frontend/app.py"""
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from frontend import chat, resume  # noqa: E402

st.set_page_config(page_title="CareerChat", page_icon="💬")
st.html("""
<style>
[data-testid="stAppDeployButton"], [data-testid="stMainMenu"], #MainMenu,
[data-testid="stSidebar"] [data-testid="stForm"] [data-testid="InputInstructions"] {
    display: none !important;
}
</style>
""")
st.navigation([
    st.Page(chat.main, title="상담", icon=":material/chat:", url_path="chat", default=True),
    st.Page(resume.main, title="내 이력", icon=":material/badge:", url_path="resume"),
], position="top").run()
