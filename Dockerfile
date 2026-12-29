FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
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
EXPOSE 8501
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3).close()"]
CMD ["python", "-m", "streamlit", "run", "frontend/app.py", "--server.address=0.0.0.0", "--server.port=8501"]
