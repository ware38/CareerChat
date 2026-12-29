"""공고와 학습 자료의 임베딩 생성·검증 및 공고별 캐시 관리."""
import hashlib
import json
import math

from rag.models import client, setting

JOB_DIMENSIONS = 1536


def model_name():
    return setting("EMBEDDING_MODEL", "text-embedding-3-small")


def validate_vector(vector, *, dimensions=JOB_DIMENSIONS):
    if len(vector) != dimensions or not any(vector) or not all(map(math.isfinite, vector)):
        raise ValueError("임베딩 값 또는 차원 오류")
    return vector


def embed(texts, model, api, *, dimensions=JOB_DIMENSIONS):
    """공고는 DB 규격을, 학습 자료는 모델의 기본 차원(dimensions=None)을 사용한다."""
    if not texts or any(not text.strip() for text in texts):
        raise ValueError("임베딩할 문장이 없습니다.")
    options = {} if dimensions is None else {"dimensions": dimensions}
    result = api.embeddings.create(input=texts, model=model, **options)
    items = sorted(result.data, key=lambda item: item.index)
    if [item.index for item in items] != list(range(len(texts))):
        raise ValueError("임베딩 응답 개수 또는 순서 오류")
    if dimensions is None:
        dimensions = len(items[0].embedding)
    return [validate_vector(item.embedding, dimensions=dimensions) for item in items]


def embed_batches(texts, model, api, size=96):
    """키별 텍스트를 묶어서 요청하고 결과를 키와 함께 순서대로 반환한다."""
    keys = list(texts)
    for i in range(0, len(keys), size):
        batch = keys[i:i + size]
        vectors = embed([texts[k] for k in batch], model, api)
        yield from zip(batch, vectors, strict=True)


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


def query_vector(query):
    model = model_name()
    with client() as api:
        return model, embed([query], model, api)[0]


def bundle(data, query, model, cache, *, precomputed=None):
    digest = hashlib.sha256(json.dumps([data, query, model], sort_keys=True).encode()).hexdigest()
    if cache.is_file():
        obj = json.loads(cache.read_text(encoding="utf-8"))
        if obj["digest"] != digest:
            raise ValueError("입력, 질문 또는 모델이 변경됐습니다. 새 파일명으로 실행하세요.")
    else:
        texts = evidence_texts(data)
        if precomputed is None:
            with client() as api:
                inputs = [*texts.values(), query]
                precomputed = dict(embed_batches({t: t for t in inputs}, model, api))
        vectors = {ev: precomputed[t] for ev, t in texts.items()}
        q = precomputed[query]
        obj = dict(digest=digest, vectors=vectors, query_vector=q)
        with cache.open("x", encoding="utf-8") as f:
            json.dump(obj, f, allow_nan=False)
    for v in [*obj["vectors"].values(), obj["query_vector"]]:
        validate_vector(v)
    return obj["vectors"], obj["query_vector"]


def cache_positions(pending, query, model):
    """신규 포지션 10건씩 처리하고 검증 검색어 벡터는 재사용한다."""
    missing = [(path, data) for path, data in pending if not path.exists()]
    if not missing:
        return
    with client() as api:
        check = None
        for start in range(0, len(missing), 10):
            group = missing[start:start + 10]
            inputs = {t: t for _, data in group for t in evidence_texts(data).values()}
            if check is None:
                inputs[query] = query
            vectors = dict(embed_batches(inputs, model, api))
            if check is None:
                check = vectors[query]
            vectors[query] = check
            for path, data in group:
                bundle(data, query, model, path, precomputed=vectors)
            print("임베딩 캐시", start + len(group), "/", len(missing), flush=True)
