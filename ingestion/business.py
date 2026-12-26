"""비IT 신규 공고와 기존 원본을 직무별로 교차 배치한다. 수집과 선별은 API 비용이 없다."""
import argparse
import re
from collections import Counter, defaultdict
from itertools import zip_longest
from pathlib import Path

from ingestion.scale import collect_more, exclusive, checkpoint, read
from ingestion.publish_backend import active_issue
from ingestion.sections import sections
from rag.occupations import business_role

KEYWORDS = ("회계 신입", "마케팅 인턴", "인사 신입", "물류 신입", "영업관리 신입", "경영기획 신입",
            "재무 인턴", "품질관리 신입", "구매 신입", "무역 신입", "인사 인턴", "경영지원 신입",
            "생산관리 신입", "디자인 인턴", "해외영업 신입", "세무회계 신입", "퍼포먼스 마케터",
            "경영지원 인턴", "물류관리 신입", "인사총무", "영업지원 신입", "재무회계 신입")


def stage(root):
    raw = root / "raw"
    target = raw / "business_priority"
    target.mkdir(parents=True, exist_ok=True)
    excluded = {n for i in read(raw / "it_priority/queue.json") for n in i["files"]}
    groups = defaultdict(list)
    found = {}
    for name in ("business01", "it06", "reuse01", "night01"):
        folder = raw / name
        if not (folder / "queue.json").exists():
            continue
        for item in read(folder / "queue.json"):
            if item["status"] != "done":
                continue
            for file in item.get("files", []):
                if file in excluded or not re.fullmatch(r"\d+_[A-Za-z0-9_-]+\.json", file):
                    continue
                data = read(folder / file)
                number = item["number"]
                pos = data["position"]
                role = business_role(pos["role"])
                if (not role or active_issue(data) or not pos.get("employment_type") or not pos.get("location")
                        or file != f"{number}_{pos['source_position_id']}.json"
                        or number != data["source_posting_id"]
                        or pos["source_position_id"] != data["selected_source_position_id"]
                        or not any(k == "required" and t.strip() for k, _, t in sections(data["raw_text"]))):
                    continue
                path = target / file
                if path.exists() and read(path) != data:
                    raise ValueError(f"기존 원본과 다름 {file}")
                if not path.exists():
                    checkpoint(path, data)
                excluded.add(file)
                groups[role].append((number, file))
    for row in zip_longest(*groups.values()):
        for pair in row:
            if pair:
                number, file = pair
                found.setdefault(number, dict(number=number, status="done", files=[]))["files"].append(file)
    checkpoint(target / "queue.json", list(found.values()))
    return {role: len(entries) for role, entries in groups.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=0, help="누적 수집 상한. 생략하면 로컬 선별만 실행")
    args = parser.parse_args()
    folder = Path("data/raw/business01")
    folder.mkdir(parents=True, exist_ok=True)
    if args.target:
        with exclusive(folder):
            collect_more(folder, args.target, KEYWORDS)
    print("수집 현황", dict(Counter(r["status"] for r in read(folder/"queue.json"))) if (folder/"queue.json").exists() else {})
    result = stage(Path("data"))
    print("비IT 분석 후보", sum(result.values()), result)
