"""공고 URL별로 한 번만 읽고 포지션별 파서 입력을 만든다. DB 및 LLM 호출 없음."""
import argparse
import json
import re
from pathlib import Path
from time import sleep

from ingestion.jobkorea import ROOT, fetch, identify, inspect_page, prepare


def combined(page, catalog):
    positions = dict(page["positions"])
    if not catalog:
        return positions
    if (catalog.get("source_site") != "jobkorea" or catalog.get("source_posting_id") != page["number"]
            or not page.get("company") or catalog.get("company") != page["company"]):
        raise ValueError("다른 기업 또는 공고의 보조 목록입니다.")
    codes = {"정규직": "PERMANENT", "계약직": "CONTRACT", "인턴": "INTERN"}
    for job in catalog["jobs"]:
        pid, name = job["source_position_id"], job["position_title"]
        if identify(job["source_url"]) != (page["number"], pid):
            raise ValueError("보조 목록 URL과 ID 불일치")
        if pid in positions:
            if positions[pid]["positionTitle"] != name:
                raise ValueError("기존 포지션 이름 변경 감지")
            continue
        if page["titles"].count(name) != 1 or any(p["positionTitle"] == name for p in positions.values()):
            raise ValueError("보조 목록의 직무명을 공고에서 고유하게 확인할 수 없습니다.")
        positions[pid] = dict(positionTitle=name, overview={"employmentTypes": [codes.get(job.get("employment_type"))]})
    if len(positions) > page["count"]:
        raise ValueError("공고의 포지션 수보다 ID가 많습니다.")
    return positions


def collect(page, folder, catalog=None):
    positions = combined(page, catalog)
    page = dict(page, positions=positions)
    folder.mkdir(parents=True, exist_ok=True)
    result = []
    for pid, pos in positions.items():
        source = "jobHubId" if page.get("legacy") else "html" if "positionId" in pos else "catalog"
        if pos.get("section"):
            source = "jobHubId+role"
        record = dict(id=pid, title=pos["positionTitle"], source=source)
        result.append(record)
        if not re.fullmatch("[A-Za-z0-9_-]+", pid):
            record["status"] = "invalid-id"
            continue
        try:
            draft = prepare(dict(page, selected=pid))
        except ValueError as exc:
            record.update(status="review", reason=str(exc))
            continue
        path = folder / f"{page['number']}_{pid}.json"
        if path.exists():
            same = json.loads(path.read_text(encoding="utf-8-sig")) == draft
            record["status"] = "unchanged" if same else "changed-review"
        else:
            with path.open("x", encoding="utf-8") as f:
                json.dump(draft, f, ensure_ascii=False, indent=2)
            record["status"] = "created"
    report = dict(number=page["number"], total=page["count"], missing_ids=page["count"]-len(positions),
                  positions=result)
    (folder / (page["number"] + ".manifest.json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    p = argparse.ArgumentParser()
    p.add_argument("urls", nargs="+")
    p.add_argument("--html", type=Path, help="저장된 단일 공고 HTML")
    p.add_argument("--catalog", type=Path, help="같은 공고의 검수한 포지션 ID 목록")
    args = p.parse_args()
    numbers = list(dict.fromkeys(identify(url)[0] for url in args.urls))
    if len(numbers) > 1 and (args.html or args.catalog):
        p.error("보조 파일은 공고 한 건에만 사용할 수 있습니다.")
    catalog = json.loads(args.catalog.read_text(encoding="utf-8-sig")) if args.catalog else None
    failed = False
    for i, number in enumerate(numbers):
        if i:
            sleep(3)
        url = ROOT + "/Recruit/GI_Read/" + number
        try:
            html = args.html.read_text(encoding="utf-8") if args.html else fetch(url)
            report = collect(inspect_page(html, url), Path("data/raw"), catalog)
        except (ValueError, KeyError, OSError, TypeError) as exc:
            print(number, "확인 필요", type(exc).__name__, str(exc)[:120])
            failed = True
            continue
        print(number, "총", report["total"], "ID 미확인", report["missing_ids"])
        for row in report["positions"]:
            print(row["source"], row["status"], row["title"])
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
