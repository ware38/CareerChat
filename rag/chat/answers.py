"""B등급 공고 원문에서 직무별 역량과 자격증 참고 자료를 고른다."""
import re

from rag.chat.intent import role_key
from rag.occupations import role_match
from rag.profile import CERTIFICATE, TECH, skill_key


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
