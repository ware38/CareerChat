FROM python:3.12-slim

# 한국 기준으로 자격증 접수일과 마감일을 판정한다. POSIX의 KST-9는 UTC+9다.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=KST-9
WORKDIR /app
COPY requirements-a.txt requirements-c.txt ./
RUN python -m pip install --no-cache-dir -r requirements-a.txt -r requirements-c.txt && python -m pip check

RUN useradd --create-home --uid 10001 careerchat
COPY .streamlit/config.toml .streamlit/
COPY agent/ agent/
COPY database/ database/
COPY frontend/ frontend/
COPY rag/ rag/
COPY schemas/ schemas/
USER careerchat
# 웹 서버가 시작되기 전에 채팅·DB·로드맵의 의존성과 패키지 경로를 검사한다.
RUN python -c "import agent.chat, agent.roadmap, rag.jobs, psycopg; from mcp import Client"
EXPOSE 8501
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3).close()"]
CMD ["python", "-m", "streamlit", "run", "frontend/app.py", "--server.address=0.0.0.0", "--server.port=8501"]
