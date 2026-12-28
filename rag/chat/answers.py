"""공고 원문에 근거해 답변과 출처 카드를 만든다."""
import re

from rag.chat.intent import role_key
from rag.occupations import role_match
from rag.profile import CERTIFICATE, TECH, skill_key


def title(r):
    return f"{r['role']} · {r['location'] or '지역 미기재'}"

def reference_reply(text, role, search_skill_evidence):
    cert = "자격증" in text
    terms = {skill_key(t) for t in TECH.findall(text) + CERTIFICATE.findall(text)}
    query = role + " " + ("자격증 자격 보유" if cert else "직무 역량 기술 경험") + " " + " ".join(sorted(terms))
    rows = search_skill_evidence(query, limit=20)
    examples, seen = [], set()
    for row in rows:
        if row["grade"] != "B" or not role_match(role, row["role"], role_key):
            continue
        for item in row["excerpts"]:
            quote = item["evidence"]
            if cert and not (CERTIFICATE.search(quote) or re.search("자격증|자격사", quote)):
                continue
            if "우대" in text and "필수" not in text and item["kind"] != "preferred":
                continue
            if "필수" in text and "우대" not in text and item["kind"] != "required":
                continue
            if terms and not terms.issubset({skill_key(t) for t in TECH.findall(quote) + CERTIFICATE.findall(quote)}):
                continue
            if quote in seen:
                continue
            examples.append(dict(title=row["role"], url=row["source_url"], evidence=quote,
                                 header=item["header"], grade="B"))
            seen.add(quote)
            break
        if len(examples) == 3:
            break
    if examples:
        topic = "자격증" if cert else "역량"
        return dict(answer=f"{role} 공고에서 {topic} 관련 문구를 골랐어요. 각 공고의 일부만 발췌했으니 지원 전에는 원문에서 전체 조건을 확인해 주세요.",
                    sources=examples, detail=True, mode="직무 참고 자료 · B등급")


def evidence_answer(text, rows, detail, skills):
    """같은 기술의 필수·우대 문구가 다를 때 원문으로 구분한다."""
    if not rows or (detail and len(rows) != 1):
        return None
    row = rows[0]
    reqs = row["requirements"]
    def lines(items):
        return "\n".join("- **" + ("필수" if r["kind"] == "required" else "우대")
                         + "** · " + " ".join(r["evidence"].split()) for r in items)
    heading = f"**{row['company']} · {title(row)}**"
    if detail and re.search("부족|보완|더 준비|미확인", text) and not re.search("자격증|우대", text):
        checks = row.get("checks", [])
        if checks:
            return (heading + "\n\n프로필에 아직 언급되지 않은 기술이나 자격증이 포함된 필수 요건이에요. "
                    "실제 보유 여부와 경험을 확인해 주세요.\n\n" + lines(checks))
        return (heading + "\n\n현재 비교할 수 있는 필수 키워드 중 미확인 항목은 없어요. "
                "경험과 학력 등 나머지 필수 조건은 원문을 확인해 주세요.\n\n"
                + lines([r for r in reqs if r["kind"] == "required"]))
    if detail and ("자격증" in text or CERTIFICATE.search(text)):
        named = {s.casefold() for s in CERTIFICATE.findall(text)}
        certs = []
        for req in reqs:
            evidence = req["evidence"]
            found = {s.casefold() for s in CERTIFICATE.findall(evidence)}
            if (named & found) or (not named and (found or "자격증" in evidence)):
                certs.append(req)
        if not certs:
            return heading + "\n\n조회한 지원 요건에는 해당 자격증 언급이 없어 필수 여부를 확인할 수 없어요. 공고 원문도 확인해 주세요."
        if re.search(r"우대(?:\s*사항)?만", text):
            certs = [q for q in certs if q["kind"] == "preferred"]
        elif re.search(r"필수(?:\s*조건)?만", text):
            certs = [q for q in certs if q["kind"] == "required"]
        return heading + "\n\n" + (lines(certs) or "해당 구분에는 언급이 없어요.")
    if not detail and re.search(r"개발\s*경험[이가은는]*\s*(?:전혀\s*)?없", text):
        years = [r for r in reqs if r["kind"] == "required" and
                 re.search(r"개발\s*경험.{0,8}\d+\s*년\s*이상", r["evidence"]) and
                 "이에 준하는" not in r["evidence"]]
        if years:
            return heading + "\n\n말씀하신 경험으로는 다음 필수 조건을 충족하기 어려워요.\n\n" + lines(years)
    tags = set() if detail else {skill_key(s) for s in skills}
    by_kind = {"required": set(), "preferred": set()}
    matches = []
    for req in reqs:
        keywords = {k.casefold() for k in req["keywords"]}
        related = {k for k in keywords if skill_key(k) in tags or
                   re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", text.casefold())}
        if related:
            matches.append(req)
            by_kind[req["kind"]].update(related)
    if detail and matches and re.search("필수|우대", text):
        if "우대만" in text or "우대사항만" in text:
            matches = [r for r in matches if r["kind"] == "preferred"]
        elif "필수만" in text or "필수조건만" in text:
            matches = [r for r in matches if r["kind"] == "required"]
        if not matches:
            return heading + "\n\n해당 구분에는 언급이 없어요."
        return heading + "\n\n" + lines(matches)
    if not detail and by_kind["required"] & by_kind["preferred"]:
        bounds = [r for r in reqs if r["kind"] == "required" and re.search(r"경력\s*\d+\s*년", r["evidence"])]
        return heading + "\n\n말씀하신 기술과 관련된 조건을 구분했어요.\n\n" + lines(
            [r for r in reqs if r in bounds or r in matches]) + "\n\n다른 필수 조건도 확인해 볼까요?"
    return None


def fallback_answer(text, rows, detail):
    if not detail:
        return "조건에 맞는 포지션을 찾았어요. 번호를 말해 주시면 그 공고의 지원 요건을 짚어 드릴게요."
    parts = []
    for r in rows:
        qs = r["requirements"]
        tags = [t for t in ("정보처리기사","정보보안기사","CCNA","CKA","VPN","Docker","Kubernetes")
                if t.lower() in text.lower()]
        if tags:
            qs = [q for q in qs if any(t.lower() in q["evidence"].lower() for t in tags)]
        elif "우대" in text and "필수" not in text:
            qs = [q for q in qs if q["kind"]=="preferred"]
        elif "필수" in text and "우대" not in text:
            qs = [q for q in qs if q["kind"]=="required"]
        lines = ["- **"+("필수" if q["kind"]=="required" else "우대")+"** · "+q["evidence"] for q in qs]
        parts.append("**"+title(r)+"**\n\n"+("\n".join(lines) or "해당 조건이 원문에 명시되지 않았어요."))
    return "\n\n".join(parts)


def source_cards(hits):
    return [dict(id=r["posting_job_id"],title=title(r),company=r["company"],url=r["source_url"],
                    evidence=r["best"]["evidence"],
                    reasons=r["reasons"], check=r["check"],
                    matched_required=r["matched_required"], matched_preferred=r["matched_preferred"],
                    **({"related_kind":r["best"]["kind"]} if r.get("related") else {}),
                    employment=r["employment_type"]) for r in hits]
