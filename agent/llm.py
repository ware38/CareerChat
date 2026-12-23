import os

from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()


def get_client():
    return OpenAI()


MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")