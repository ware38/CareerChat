"""공고 분석과 대화에서 공통으로 쓰는 OpenAI 설정."""
from rag.models import client as get_client, setting


def model_name():
    return setting("LLM_MODEL") or setting("OPENAI_MODEL", "gpt-4o-mini")


MODEL = model_name()
