"""직무 키워드로 제한하지 않고 기존 수집 큐에서 미가공 포지션을 검수한다."""
import argparse
from collections import Counter
from pathlib import Path
import re

from ingestion.jobkorea import _location
from ingestion.core.common import active_issue, checkpoint, read
from ingestion.core.structured import structured
from ingestion.pipeline import audit, batch_rules


CONTACT = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?<!\d)0(?:1[016789]|2|[3-6]\d)[- .]?\d{3,4}[- .]?\d{4}(?!\d)")
OTHER = re.compile(r"문의처|담당자\s*[:：]|연락처|전화번호|복리후생|성장할 수 있는 경험|입사 후 혜택|제공되는 혜택")


PHONE = re.compile(r"(?<!\d)(?:\+?82[-. ]?\(?0?\)?[-. ]?|0)(?:1[016789]|2|[3-6]\d|70)[). -]*\d{3,4}[. -]?\d{4}(?!\d)")
LABEL = re.compile(r"^[\sㆍ•※▶*-]*(?:채용\s*)?(?:담당자(?:명)?|담당자\s*연락처|전화번호|이메일|연락처|문의처|e-?mail|tel)\s*[:：]", re.I)
TYPES = re.compile(r"정규직|계약직|인턴(?!십)|파견직|프리랜서|아르바이트|위촉직|기간제|일용직")
EMP = re.compile(r"(?m)^[ \tㆍ•※▶*\[-]*(?:고용|근무|채용)[ \t]*형태\]?[ \t]*[:：]?[ \t]*(?:\r?\n[ \tㆍ•-]*)?(정규직|계약직|인턴)(?:[ \t]*\((?:수습|근무기간)[^()\n]{0,24}\))?[ \t]*$")
PLACE = re.compile(r"(?m)^[ \tㆍ•※▶*(\[-]*근무[ \t]*(?:지역|지|장소)(?=[\s:：\]])\]?[ \t]*[:：]?[ \t]*(?:\r?\n[ \tㆍ•-]*)?([^\n]+)$")
SPLIT_EMAIL = re.compile(r"[\w.+-]+[ \t]*(?:\r?\n[ \t]*)?@[ \t]*(?:\r?\n[ \t]*)?[\w.-]+\.[A-Za-z]{2,}", re.ASCII)
REGION = re.compile(r"서울|경기|인천|부산|울산|대전|대구|광주|강원|충남|충북|경남|경북|전남|전북|제주|세종|전라[남북]도|경상[남북]도|충청[남북]도")
MARK = "[연락처 삭제]"


def recover(draft):
    pos = draft["position"].copy()
    raw = draft["raw_text"]
    changed = []
    clean = []
    for line in SPLIT_EMAIL.sub(MARK, raw).splitlines(keepends=True):
        if LABEL.search(line) or re.fullmatch(r"[ \tㆍ•-]*(?:채용\s*)?담당자[ \t]*[:：]?[ \t]*[가-힣]{2,4}[ \t]*", line.strip()):
            if re.search("필수|자격|우대|경력|신입", line):
                return None, ["mixed_contact"]
            line = MARK + line[len(line.rstrip("\r\n")):]
        else:
            line = PHONE.sub(MARK, CONTACT.sub(MARK, line))
        clean.append(line)
    text = "".join(clean)
    if text != raw:
        changed.append("redacted")
    if not pos.get("employment_type"):
        title = draft["title"]
        found = set(EMP.findall(text))
        found.update(re.findall(r"(?<!비)(정규직|계약직|인턴)\s*(?:사원\s*)?(?:채용|모집)", title))
        if (len(found) == 1 and set(TYPES.findall(title + "\n" + text)) == found
                and not re.search("전환|연계형|채용형|파견|비정규직|협의 후|선택 가능", title + "\n" + text)):
            pos["employment_type"] = found.pop()
            changed.append("employment")
    if not pos.get("location"):
        addresses = PLACE.findall(text)
        if len(addresses) == 1:
            address = addresses[0].strip().rstrip(")]").strip()
            if (not re.search(r"[,/·&]|또는|협의|전국|외\s*\d|및|복수|예정|인근|근무지", address)
                    and len(REGION.findall(address)) == 1
                    and re.fullmatch(r"[가-힣]{2,9}(?:\s+[가-힣]+[시군구]){0,2}(?:\s+[^,]+)?", address)):
                area = _location({"locationAttributes": [{"address": address}]})
                if area and area != "광주" and (area.count(" ") or len(address.split()) == 1):
                    pos["location"] = area
                    changed.append("location")
    data = dict(draft, position=pos, raw_text=text)
    for address in PLACE.findall(text):
        regions = set(REGION.findall(address))
        if len(regions) > 1:
            return None, ["multiple_locations"]
    for value in (text, draft["title"], draft["company"], pos["role"], pos.get("position_title")):
        if value and (CONTACT.search(value) or PHONE.search(value) or "@" in value):
            return None, ["contact_left"]
    return data, changed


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
