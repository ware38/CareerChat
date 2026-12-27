"""직무 키워드로 제한하지 않고 기존 수집 큐에서 미가공 포지션을 검수한다."""
import argparse
from collections import Counter
from pathlib import Path
import re

from ingestion.pipeline import active_issue, audit, batch_rules, checkpoint, read, structured


CONTACT = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?<!\d)0(?:1[016789]|2|[3-6]\d)[- .]?\d{3,4}[- .]?\d{4}(?!\d)")
OTHER = re.compile(r"문의처|담당자\s*[:：]|연락처|전화번호|복리후생|성장할 수 있는 경험|입사 후 혜택|제공되는 혜택")


def inspect_draft(draft):
    pos = draft["position"]
    if not pos.get("location") or not pos.get("employment_type"):
        return "metadata"
    if CONTACT.search(draft["raw_text"]):
        return "contact"
    for title in (draft["title"], pos["role"]):
        types = re.findall(r"정규직|계약직|인턴(?!십)", title)
        if types and not any(t in pos["employment_type"] for t in types):
            return "employment_conflict"
    try:
        data = structured(draft)
        if audit(draft, data):
            return "audit"
    except (KeyError, ValueError, TypeError):
        return "structure"
    if any(OTHER.search(r["evidence"]) for r in data["jobs"][0]["requirements"]):
        return "boundary"
    return "eligible"


def unreviewed(root):
    reviewed = set()
    for path in (root / "processed").glob("*.reviewed.json"):
        data = read(path)
        for job in data["jobs"]:
            reviewed.add((data["source_site"], data["source_posting_id"], job["source_position_id"]))
    unique, conflicts = {}, set()
    for path in sorted((root / "raw").glob("*/queue.json")):
        if path.parent.name in {"it_priority", "business_priority", "reuse01"}:
            continue
        for row in read(path):
            if row["status"] != "done":
                continue
            for name in row.get("files", []):
                if not re.fullmatch(r"\d+_[A-Za-z0-9_-]+\.json", name):
                    raise ValueError("원본 파일명 확인 필요")
                draft = read(path.parent / name)
                key = draft["source_site"], draft["source_posting_id"], draft["selected_source_position_id"]
                if name != f"{key[1]}_{key[2]}.json" or draft["position"]["source_position_id"] != key[2]:
                    raise ValueError("원본 ID 불일치")
                if key in reviewed or active_issue(draft):
                    continue
                if name in unique and unique[name] != draft:
                    conflicts.add(name)
                unique[name] = draft
    return unique, conflicts


def stage(root, collection, *, recover_fields=False):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,32}_rules", collection):
        raise ValueError("전용 _rules 배치명 필요")
    folder = root / "private" / (collection + "_input")
    queue = folder / "queue.json"
    if queue.exists():
        print("기존 검수 목록 재사용", len(read(queue)))
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    unique, conflicts = unreviewed(root)
    rows, report = [], {}
    for name, draft in unique.items():
        if recover_fields and name not in conflicts:
            from ingestion.recover import MARK, recover
            draft, reasons = recover(draft)
            if draft is None:
                report[name] = reasons[0]
                continue
        status = "conflict" if name in conflicts else inspect_draft(draft)
        if recover_fields and status == "eligible":
            reqs = structured(draft)["jobs"][0]["requirements"]
            if any(MARK in r["evidence"] for r in reqs):
                status = "contact_in_requirement"
        report[name] = status
        if status == "eligible":
            checkpoint(folder / name, draft)
            rows.append(dict(number=draft["source_posting_id"], status="done", files=[name]))
    checkpoint(folder / "selection.json", report)
    checkpoint(queue, rows)
    print("미가공", len(report), dict(Counter(report.values())))
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--collection", default="remaining_rules")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--recover-fields", action="store_true")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("양수 한도 필요")
    source = stage(Path("data"), args.collection, recover_fields=args.recover_fields)
    if args.run:
        batch_rules(source, args.collection, args.limit)
