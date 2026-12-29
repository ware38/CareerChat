"""CareerChat 통합 상담 화면. python -m streamlit run frontend/app.py"""
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from frontend.chat import main

st.set_page_config(page_title="CareerChat", page_icon="💬")
st.html("""
<style>
[data-testid="stAppDeployButton"], [data-testid="stMainMenu"], #MainMenu,
[data-testid="stSidebar"] [data-testid="stForm"] [data-testid="InputInstructions"] {
    display: none !important;
}
</style>
""")
main()
