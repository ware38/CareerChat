"""A의 단일 포지션 JSON을 B의 파서로 분석해 검수용 JSON을 만든다."""
import argparse
import json
import os
import re
from pathlib import Path

from openai import APIError

from agent.parser import parse_posting
from rag.models import client as open_client, setting
from ingestion.jobkorea import to_posting


def reconcile(data):
    """요건 이름을 줄이면서 빠지기 쉬운 범위와 대안 조건을 원문대로 남긴다."""
    job, = data["jobs"]
    reqs = job["requirements"]
    raw = data["raw_text"]
    bounds = job.get("experienced_min_years"), job.get("experienced_max_years")
    ranges = list(re.finditer(r"경력\s*[:：]?\s*(\d+)년\s*이상\s*[~～-]\s*(\d+)년\s*이하", raw))
    if len(ranges) == 1 and job.get("career") in ("경력", "신입·경력"):
        match = ranges[0]
        years = tuple(map(int, match.groups()))
        if (bounds == years and "[우대사항]" not in raw[:match.start()]
                and not any(re.search(r"\d+\s*년", r["evidence"]) for r in reqs)):
            reqs.append(dict(kind="required", applies_to="경력", name=f"경력 {years[0]}~{years[1]}년",
                             evidence=match[0], keywords=[]))
    for req in reqs:
        evidence = req["evidence"]
        if any(word in evidence for word in (" 등 ", " 또는 ", " 및 ")):
            req["name"] = evidence
    return data


def analyze(draft, client):
    def parse(raw):
        return parse_posting(raw, client=client)

    data = to_posting(draft, parse)
    job = data["jobs"][0]
    if job["source_position_id"] != data["selected_source_position_id"]:
        raise ValueError("선택한 포지션 ID가 일치하지 않습니다.")
    return reconcile(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("draft", type=Path)
    args = parser.parse_args()
    draft = json.loads(args.draft.read_text(encoding="utf-8-sig"))
    if not draft.get("position") or not draft.get("raw_text"):
        parser.error("ingestion.jobkorea가 저장한 단일 포지션 파일이 필요합니다.")
    dest = Path("data/processed") / args.draft.name
    if dest.exists():
        parser.error(f"이미 분석한 파일입니다. 재호출 전 기존 결과를 확인하세요. {dest}")
    os.environ["LLM_MODEL"] = setting("LLM_MODEL", "gpt-4o-mini")
    with open_client() as client:
        result = analyze(draft, client)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("검수용 파일", dest)
    for req in result["jobs"][0]["requirements"]:
        print(req["kind"], req["applies_to"], req["name"], req["evidence"])


if __name__ == "__main__":
    try:
        main()
    except APIError as exc:
        raise SystemExit(f"OpenAI 오류 {type(exc).__name__} ({exc.code})") from None
