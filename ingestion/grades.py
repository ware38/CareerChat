"""추천용 검수본과 분리된 직무 역량 참고 자료를 생성한다."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from ingestion.remaining import CONTACT, OTHER, active_issue, checkpoint, read, unreviewed
from ingestion.recover import LABEL, PHONE
from ingestion.sections import TECH, sections
from ingestion.structured import evidence_lines
from rag.vectors import client, embed, model_name

FOLDER = Path("data/private/skill_index")
DOMAIN = re.compile(
    r"자격증|기사\b|산업기사|면허|전산회계|세무|회계|결산|재무|인사관리|노무|물류|무역|통관|"
    r"영어|일본어|중국어|외국어|토익|엑셀|포토샵|일러스트|캐드|도면|설계|품질관리|생산관리|"
    r"마케팅|광고\s*운영|데이터\s*분석|영상\s*편집|디자인|영업|구매관리|재고관리|"
    r"(?<![a-z])(?:ERP|SAP|OA|CAD|AutoCAD|Figma|TOEIC|OPIc|CRM|GA4|GMP|PLC|SQLD)(?![a-z])", re.I)
SKIP = re.compile(
    r"@|https?://|www\.|\d{6}|\d{3,4}[-. ]\d{4}|담당자|문의|연락|전화|이메일|카카오톡|"
    r"급여|지원방법|복지|수당|제공|전형|제출|접수|채용절차|모집부문|근무시간|채용조건|"
    r"인터뷰|면접|진행됩니다|근무지|근무조건|모집인원|지원금|학자금|지원서|연봉|휴가|퇴직금|"
    r"자격요건|우대사항|담당업무|채용공고|(?:또는|및|,|:|：)$", re.I)


def unsafe(value):
    return any(p.search(value) for p in (CONTACT, PHONE, LABEL, OTHER, SKIP))


def extract(draft):
    raw = draft["raw_text"]
    role = draft["position"]["role"]
    if not role or len(role) > 100 or unsafe(role):
        return []
    groups = list(sections(raw))
    if len({g[0] for g in groups}) != len(groups):
        return []
    found = {}
    for kind, header, body in groups:
        try:
            lines = list(evidence_lines(body))
        except ValueError:
            continue
        for line in lines:
            if not 5 <= len(line) <= 180 or line not in raw or unsafe(line):
                continue
            if not (TECH.search(line) or DOMAIN.search(line)):
                continue
            if not re.search(r"경험|경력|보유|활용|가능|자격증|능숙|숙련|면허|역량|전공|이해|능력|"
                             r"지식|우대|필수|이상|하신|있는|있으|갖춘|해본|분$|사용|자격사|자격 보유|취득|능통|숙지", line):
                continue
            if (kind == "required" and "우대" in line) or (kind == "preferred" and "필수" in line):
                continue
            if line in found and found[line]["kind"] != kind:
                return []
            found[line] = dict(kind=kind, header=header, evidence=line)
    return list(found.values())[:6]


def classify(root):
    unique, conflicts = unreviewed(root)
    a = set()
    for path in (root / "processed").glob("*.reviewed.json"):
        d = read(path)
        if not active_issue(d):
            a.update((d["source_site"], d["source_posting_id"], j["source_position_id"]) for j in d["jobs"])
    rows, held = [], {}
    for name, d in unique.items():
        items = [] if name in conflicts else extract(d)
        if not items:
            held[name] = "conflict" if name in conflicts else "review"
            continue
        rows.append(dict(grade="B", source_site=d["source_site"], source_posting_id=d["source_posting_id"],
                         source_position_id=d["selected_source_position_id"], role=d["position"]["role"],
                         source_url=d["source_url"], deadline=d.get("deadline"), excerpts=items))
    print("접수 중 포지션 A", len(a), "B", len(rows), "C", len(held), "근거", sum(len(r["excerpts"]) for r in rows))
    return dict(approved=sorted(a), rows=rows, held=held)


def documents(rows, model):
    for row in rows:
        text = row["role"] + "\n" + "\n".join(e["header"] + " " + e["evidence"] for e in row["excerpts"])
        key = sha256((model + "\n" + text).encode()).hexdigest()
        yield key, text


def index(rows, folder, model):
    missing = {k: t for k, t in documents(rows, model) if not (folder / (k + ".json")).exists()}
    keys = list(missing)
    if not keys:
        return
    with client() as api:
        for offset in range(0, len(keys), 64):
            batch = keys[offset:offset+64]
            vectors = embed([missing[k] for k in batch], model, api)
            for key, vector in zip(batch, vectors, strict=True):
                checkpoint(folder / (key + ".json"), vector)
            print("신규 임베딩", offset + len(batch), "/", len(keys), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--embed", action="store_true")
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    FOLDER.mkdir(parents=True, exist_ok=True)
    report = classify(Path("data"))
    checkpoint(FOLDER / "grades.json", report)
    if args.embed:
        index(report["rows"], FOLDER, model_name())
    if args.save:
        from rag.skill_evidence import publish
        publish(report["rows"])
