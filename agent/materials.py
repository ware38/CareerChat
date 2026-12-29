"""C 담당. 학습 자료 RAG의 검색 부분.

자료를 미리 임베딩해 파일로 저장하고, 부족한 역량과 의미가 가까운 자료를 찾는다.
  자료를 바꾼 뒤 한 번:  python -m agent.materials build
  검색 결과 확인:        python -m agent.materials "SQL" "콘텐츠 기획 경험"
"""
import hashlib
import json
import math
import re
from pathlib import Path

from rag.skill_match import requirement
from rag.vectors import embed as embed_texts, model_name, validate_vector

HERE = Path(__file__).parent
MATERIALS = json.loads((HERE / "materials.json").read_text(encoding="utf-8"))
VECTOR_FILE = HERE / "materials_vectors.json"
# 개발 업무 요건에는 사무·마케팅 자료를 뜻이 비슷하다는 이유로 권하지 않는다
IT_WORK = re.compile(r"프로그래밍|프로그래머|코딩|개발|소프트웨어|알고리즘|서버|시스템|인프라|데이터|네트워크|(?<![A-Za-z])(?:SW|IT|API|DB|AI)(?![A-Za-z])", re.I)
# 기술명이 없을 때는 요건과 자료에 같은 분야의 단서가 있어야 의미 검색을 허용한다.
SUBJECTS = (
    re.compile(r"서버|운영체제|터미널|명령줄|리눅스"),
    re.compile(r"프로그래밍|코딩|소프트웨어|알고리즘|(?:웹|시스템|백엔드|프론트엔드)\s*개발"),
    re.compile(r"데이터\s*(?:분석|가공|추출|전처리|시각화)|통계|집계|조인|쿼리"),
    re.compile(r"마케팅|광고|브랜딩|홍보|캠페인"),
)
MIN_SCORE = 0.31  # 역량 20개로 비교해 정한 값. 이보다 낮으면 추천하지 않는다


def _text(item):
    return f"{item['title']}\n주제: {', '.join(item['topics'])}\n{item['summary']}"


def _fingerprint():
    """자료나 모델이 바뀌었는데 옛 벡터를 쓰는 일을 막는다."""
    source = json.dumps([model_name(), [_text(m) for m in MATERIALS]], ensure_ascii=False)
    return hashlib.sha256(source.encode()).hexdigest()


def embed(client, texts):
    return embed_texts(texts, model_name(), client, dimensions=None)


def build(client, path=VECTOR_FILE):
    vectors = [[round(v, 6) for v in row] for row in embed(client, [_text(m) for m in MATERIALS])]
    path.write_text(json.dumps(dict(fingerprint=_fingerprint(), vectors=vectors)), encoding="utf-8")


def _load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        vectors = data["vectors"]
        if data["fingerprint"] != _fingerprint() or not vectors or len(vectors) != len(MATERIALS):
            return None
        size = len(vectors[0])
        for vector in vectors:
            validate_vector(vector, dimensions=size)
        return vectors
    except (OSError, KeyError, TypeError, ValueError):
        return None


def _cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True)) / (math.hypot(*a) * math.hypot(*b))


def _mentions(item, name):
    """주제어나 별칭이 이름에 그대로 나오는지. SQL이 MySQL에, Java가 JavaScript에 걸리지 않게 한다."""
    for term in item["topics"] + item.get("aliases", []):
        # 일반 협업은 Git 요구가 아니다. 이력서 작성 안내도 실무 요건에 일괄 연결하지 않는다.
        if term == "협업":
            continue
        if (term.endswith(" 경험") and name.strip() != term
                and not re.search(r"이력서|자기소개서|자소서|경력기술서|포트폴리오", name)):
            continue
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", name, re.I):
            return True
    return False


def _rank(item, name, score=None):
    """이 요건에 권할 만한 자료면 순위(주제어 2, 별칭 1, 의미 0), 아니면 None."""
    if _mentions(dict(topics=item["topics"]), name):
        return 2
    # 특정 기술을 요구하면 그 기술을 다루는 자료만 쓴다. C++ 요건에 파이썬을, 프로그래밍 요건에 엑셀을 권하지 않는다.
    need = requirement(name.casefold()).skills - {"collaboration", "communication"}
    text = " / ".join([_text(item), *item.get("aliases", [])])
    if need and not need & requirement(text.casefold()).skills:
        return None
    if _mentions(item, name):
        return 1
    if score is None or score < MIN_SCORE or item.get("exact_only"):
        return None
    if not need and not any(topic.search(name) and topic.search(text) for topic in SUBJECTS):
        return None
    return 0 if item.get("it") or not IT_WORK.search(name) else None


def search(names, client=None, top_k=1, path=VECTOR_FILE):
    """역량 이름마다 [(점수, 자료)]. 벡터를 쓸 수 없으면 주제어가 일치하는 자료만 돌려준다."""
    vectors = _load(path) if client and names else None
    queries = None
    if vectors:
        try:
            queries = embed(client, [f"{name} 배우기" for name in names])
        except Exception as error:  # 검색이 실패해도 로드맵은 보여준다
            print(f"[자료 검색 실패] {type(error).__name__}")
    if not queries or len(queries[0]) != len(vectors[0]):
        queries = [None] * len(names)

    found = {}
    for name, query in zip(names, queries, strict=True):
        rows = [(None if query is None else _cosine(query, v), m)
                for v, m in zip(vectors if query is not None else MATERIALS, MATERIALS, strict=True)]
        ranked = [(_rank(m, name, score), score, m) for score, m in rows]
        # 이름이 정확히 나온 자료를 먼저, 그다음 의미가 가까운 순서로 고른다.
        ranked = sorted((r for r in ranked if r[0] is not None), key=lambda r: (r[0], r[1] or 0), reverse=True)
        found[name] = [(score, m) for _, score, m in ranked][:top_k]
    return found


if __name__ == "__main__":
    import sys
    from rag.models import client
    args = sys.argv[1:]
    if not args:
        sys.exit('사용법: python -m agent.materials build  또는  python -m agent.materials "SQL"')
    with client() as api:
        if args == ["build"]:
            build(api)
            print(f"자료 {len(MATERIALS)}개를 임베딩해 저장했어요: {VECTOR_FILE.name}")
        else:
            if _load(VECTOR_FILE) is None:
                print("※ 임베딩 파일이 없거나 오래됐어요. 먼저 build를 실행하세요. 지금은 주제어로만 찾아요.")
            for name, rows in search(args, api, top_k=3).items():
                print(f"\n[{name}]" + ("" if rows else " 맞는 자료 없음"))
                for score, item in rows:
                    print(f"  {'주제어' if score is None else format(score, '.3f')}  {item['title']}")
