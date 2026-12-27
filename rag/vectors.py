"""1536차원 임베딩 생성. 서로 다른 모델의 벡터는 섞지 않는다."""
import math

from rag.models import client, setting


def model_name():
    return setting("EMBEDDING_MODEL", "text-embedding-3-small")


def embed(texts, model, api):
    if not texts or any(not text.strip() for text in texts):
        raise ValueError("임베딩할 문장이 없습니다.")
    result = api.embeddings.create(input=texts, model=model, dimensions=1536)
    items = sorted(result.data, key=lambda item: item.index)
    if [item.index for item in items] != list(range(len(texts))):
        raise ValueError("임베딩 응답 개수 또는 순서 오류")
    vectors = [item.embedding for item in items]
    if any(len(v) != 1536 or not any(v) or not all(map(math.isfinite, v)) for v in vectors):
        raise ValueError("임베딩 값 또는 차원 오류")
    return vectors


def evidence_texts(data):
    grouped = {}
    for job in data["jobs"]:
        for req in job["requirements"]:
            evidence = req["evidence"].strip()
            if not evidence or evidence not in data["raw_text"]:
                raise ValueError("원문에 없는 근거입니다.")
            label = "필수" if req["kind"] == "required" else "우대"
            context = f"{job['role']} / {req['applies_to']} / {label} / {req['name']}"
            grouped.setdefault(evidence, set()).add(context)
    return {e: "\n".join(sorted(labels) + [e]) for e, labels in grouped.items()}


def prepare_vectors(data, api, model):
    texts = evidence_texts(data)
    return dict(zip(texts, embed(list(texts.values()), model, api), strict=True))


def query_vector(query):
    model = model_name()
    with client() as api:
        return model, embed([query], model, api)[0]
