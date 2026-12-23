"""공통 API 설정. 환경변수를 우선하고 로컬 .env를 보조로 쓴다."""
import os

from dotenv import dotenv_values
from openai import OpenAI

from database.connection import ENV_PATH


def setting(name, default=None):
    return os.environ.get(name) or dotenv_values(ENV_PATH, interpolate=False).get(name) or default


def client():
    key = setting("OPENAI_API_KEY")
    if not key:
        raise SystemExit("OPENAI_API_KEY 환경변수 또는 .env 설정이 필요합니다.")
    return OpenAI(api_key=key, base_url="https://api.openai.com/v1", timeout=60, max_retries=1)
