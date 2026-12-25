"""기존 미수집 공고와 신규 IT 검색 결과를 합쳐 공고 번호별로 한 번씩 수집한다."""
import argparse
import json
from itertools import zip_longest
from pathlib import Path

from ingestion.crawl import JobKorea, checkpoint, links, process, queue


KEYWORDS = (
    "데이터 엔지니어", "백엔드 신입", "데이터 분석가", "개발 인턴", "SQL 개발자",
    "DBA", "데이터 사이언티스트", "AI 인턴", "서버 개발자", "풀스택 신입",
    "웹 개발자 신입", "머신러닝 엔지니어", "Spring Boot", "Python 개발자",
    "데이터 분석 신입", "소프트웨어 QA", "DevOps", "클라우드 엔지니어",
    "프론트엔드 개발자", "보안관제 신입", "시스템 엔지니어 신입", "빅데이터 개발자",
    "서비스 기획 인턴", "LLM 개발자", "컴퓨터 비전", "DB 엔지니어",
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def prepare(folder, groups=()):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "queue.json"
    previous = [r for p in sorted(folder.parent.glob("*/queue.json"))
                if p != path for r in read(p)]
    seen = {r["number"] for r in previous if r["status"] in ("done", "review")}
    items = [r for r in (read(path) if path.exists() else [])
             if r["status"] != "pending" or r["number"] not in seen]
    seen.update(r["number"] for r in items)
    backlog = [r for r in previous if r["status"] == "pending"]
    for row in zip_longest(*groups, backlog):
        for r in row:
            if not r or r["number"] in seen:
                continue
            number = r["number"]
            if not number.isascii() or not number.isdigit():
                raise ValueError("공고 번호 오류")
            items.append(dict(number=number, requested=r["requested"], status="pending"))
            seen.add(number)
    checkpoint(path, items)
    return items


def expand(folder, target, offline=False, ocr=False):
    items = prepare(folder)
    print("기존 목록에서 이어받을 공고", sum(r["status"] == "pending" for r in items), flush=True)
    if offline:
        return
    client = JobKorea()
    remaining = target - sum(r["status"] != "pending" for r in items)
    if remaining <= 0:
        print("목표 처리 건수에 도달했습니다.")
        return
    if remaining > sum(r["status"] == "pending" for r in items):
        saved = folder / "searches.json"
        groups = read(saved) if saved.exists() else {}
        for keyword in KEYWORDS:
            if keyword not in groups:
                urls = list(links(client.search(keyword)))
                groups[keyword] = queue(urls) if urls else []
                checkpoint(saved, groups)
                print(keyword, len(groups[keyword]), flush=True)
        items = prepare(folder, groups.values())
    if any(not r["number"].isascii() or not r["number"].isdigit() for r in items):
        raise ValueError("공고 번호 오류")
    process(client, folder, items, remaining, ocr=ocr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=350, help="이미 처리한 건을 포함한 누적 공고 수")
    parser.add_argument("--prepare", action="store_true", help="로컬 목록만 정리")
    parser.add_argument("--ocr", action="store_true")
    args = parser.parse_args()
    if args.target < 1:
        parser.error("target은 1 이상이어야 합니다.")
    try:
        expand(Path("data/raw/it04"), args.target, args.prepare, args.ocr)
    except OSError as exc:
        raise SystemExit(f"수집 중단. 같은 명령으로 재개 가능 ({exc})") from None
