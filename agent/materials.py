"""C 담당. 학습 자료 RAG의 검색 부분.

자료를 미리 임베딩해 파일로 저장하고, 부족한 역량과 의미가 가까운 자료를 찾는다.
  자료를 바꾼 뒤 한 번:  python -m agent.materials build
  검색 결과 확인:        python -m agent.materials "SQL" "콘텐츠 기획 경험"
"""
import hashlib
import json
import math
import os
import re
from pathlib import Path

HERE = Path(__file__).parent
MATERIALS = json.loads((HERE / "materials.json").read_text(encoding="utf-8"))
VECTOR_FILE = HERE / "materials_vectors.json"
MIN_SCORE = 0.31  # 역량 20개로 비교해 정한 값. 이보다 낮으면 추천하지 않는다


def _model():
    return os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")


def _text(item):
    return f"{item['title']}\n주제: {', '.join(item['topics'])}\n{item['summary']}"


def _fingerprint():
    """자료나 모델이 바뀌었는데 옛 벡터를 쓰는 일을 막는다."""
    source = json.dumps([_model(), [_text(m) for m in MATERIALS]], ensure_ascii=False)
    return hashlib.sha256(source.encode()).hexdigest()


def embed(client, texts):
    rows = client.embeddings.create(model=_model(), input=texts).data
    return [row.embedding for row in sorted(rows, key=lambda r: r.index)]


def build(client, path=VECTOR_FILE):
    vectors = [[round(v, 6) for v in row] for row in embed(client, [_text(m) for m in MATERIALS])]
    path.write_text(json.dumps(dict(fingerprint=_fingerprint(), vectors=vectors)), encoding="utf-8")


def _load(path):
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["vectors"] if data["fingerprint"] == _fingerprint() else None


def _cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))


def _mentions(item, name):
    """주제어나 별칭이 이름에 그대로 나오는지. SQL이 MySQL에, Java가 JavaScript에 걸리지 않게 한다."""
    return any(re.search(rf"(?<![A-Za-z0-9]){re.escape(t)}(?![A-Za-z0-9])", name, re.I) 
               for t in item["topics"] + item.get("aliases", []))


def search(names, client=None, top_k=1, path=VECTOR_FILE):
    """역량 이름마다 [(점수, 자료)]. 벡터를 쓸 수 없으면 주제어가 일치하는 자료만 돌려준다."""
    vectors = _load(path) if client and names else None
    if vectors:
        try:
            queries = embed(client, [f"{name} 배우기" for name in names])
        except Exception as error:  # 검색이 실패해도 로드맵은 보여준다
            print(f"[자료 검색 실패] {type(error).__name__}")
        else:
            found = {}
            for name, query in zip(names, queries):
                scored = [(_cosine(query, v), m) for v, m in zip(vectors, MATERIALS)]
                # 이름이 정확히 나온 자료를 먼저, 그다음 의미가 가까운 순서로 고른다
                scored.sort(key=lambda s: (_mentions(s[1], name), s[0]), reverse=True)
                found[name] = [(score, m) for score, m in scored if _mentions(m, name)
                               or score >= MIN_SCORE and not m.get("exact_only")][:top_k]
            return found
    return {name: [(None, m) for m in MATERIALS if _mentions(m, name)][:top_k] for name in names}


if __name__ == "__main__":
    import sys
    from dotenv import load_dotenv
    from openai import OpenAI
    load_dotenv()
    args = sys.argv[1:]
    if not args:
        sys.exit('사용법: python -m agent.materials build  또는  python -m agent.materials "SQL"')
    openai = OpenAI(timeout=60)
    if args == ["build"]:
        build(openai)
        print(f"자료 {len(MATERIALS)}개를 임베딩해 저장했어요: {VECTOR_FILE.name}")
    else:
        if _load(VECTOR_FILE) is None:
            print("※ 임베딩 파일이 없거나 오래됐어요. 먼저 build를 실행하세요. 지금은 주제어로만 찾아요.")
        for name, rows in search(args, openai, top_k=3).items():
            print(f"\n[{name}]" + ("" if rows else " 맞는 자료 없음"))
            for score, item in rows:
                print(f"  {'주제어' if score is None else format(score, '.3f')}  {item['title']}")
