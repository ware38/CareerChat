"""A의 단일 포지션 JSON을 B의 파서로 분석해 검수용 JSON을 만든다."""
import argparse
import json
import os
from pathlib import Path

from dotenv import dotenv_values

from agent.parser import parse_posting
from database.connection import ENV_PATH
from ingestion.jobkorea import to_posting


def analyze(draft, client):
    def parse(raw):
        return parse_posting(raw, client=client)

    data = to_posting(draft, parse)
    job = data["jobs"][0]
    if job["source_position_id"] != data["selected_source_position_id"]:
        raise ValueError("선택한 포지션 ID가 일치하지 않습니다.")
    return data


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
    config = dotenv_values(ENV_PATH, interpolate=False)
    key = config.get("OPENAI_API_KEY")
    if not key:
        parser.error("저장소 루트 .env에 OPENAI_API_KEY를 추가하세요. API 호출 없음")
    if config.get("LLM_MODEL"):
        os.environ["LLM_MODEL"] = config["LLM_MODEL"]
    from openai import OpenAI
    with OpenAI(api_key=key, base_url="https://api.openai.com/v1", timeout=60, max_retries=1) as client:
        result = analyze(draft, client)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("검수용 파일", dest)
    for req in result["jobs"][0]["requirements"]:
        print(req["kind"], req["applies_to"], req["name"], req["evidence"])


if __name__ == "__main__":
    main()
