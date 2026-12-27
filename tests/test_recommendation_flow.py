import unittest
from unittest.mock import patch

from rag.conversation import Conversation
from rag.recommend import recommend


def req(text, *keywords, kind="required", scope="공통"):
    return dict(evidence=text, keywords=list(keywords), kind=kind, applies_to=scope)


def job(i, title, *requirements, area="서울", career="신입·경력"):
    return dict(posting_job_id=i, role=title, company="회사", location=area, career=career,
                employment_type="정규직", source_url="", requirements=list(requirements))


class RecommendationFlow(unittest.TestCase):
    @patch("rag.conversation.candidates")
    def test_security_engineer_is_not_guard_or_sales(self, read):
        read.return_value = [job(1, "건물보안원", req("신입")),
                             job(2, "보안솔루션 엔지니어", req("Linux 운영", "Linux")),
                             job(3, "보안 기술영업", req("정보보안기사"))]
        chat = Conversation("supabase")
        reply = chat.ask("정보보안기사 있어. 신입 보안 엔지니어 추천", online=False)
        self.assertEqual([s["id"] for s in reply["sources"]], [2])
        self.assertEqual(chat.profile["certificates"], ["정보보안기사"])

    @patch("rag.conversation.candidates")
    def test_specialty_fallback_requires_title_and_evidence(self, read):
        read.return_value = [job(1, "데이터 분석가", req("AWS 사용", "AWS")),
                             job(2, "DevOps 엔지니어", req("AWS 경험", "AWS")),
                             job(3, "클라우드 SA", req("신입"))]
        chat = Conversation("supabase")
        reply = chat.ask("AWS 보유 중이야. 클라우드 엔지니어 경력 3년 추천", online=False)
        self.assertEqual([s["id"] for s in reply["sources"]], [2])
        self.assertIn("related_kind", reply["sources"][0])
        self.assertEqual(chat.profile["skills"], ["AWS"])
        self.assertFalse(chat.ask("클라우드 엔지니어만 추천", online=False)["sources"])

    @patch("rag.conversation.candidates")
    def test_overseas_sales_preserves_profile(self, read):
        read.return_value = [job(1, "영업소 행정사원", req("해외 거래처")),
                             job(2, "무역 사무", req("해외 거래처 응대")),
                             job(3, "국내영업", req("신입"))]
        chat = Conversation("supabase")
        reply = chat.ask("무역영어 1급 있어. 해외영업 신입 추천", online=False)
        self.assertEqual([s["id"] for s in reply["sources"]], [2])
        self.assertNotIn("영업", chat.skills)
        self.assertFalse(chat.ask("해외영업만 추천", online=False)["sources"])

    def test_major_and_missing_evidence(self):
        profile = dict(skills=["SQL"], certificates=["SQLD"], major="소프트웨어", career="신입")
        ranked = recommend([
            job(1, "개발", req("소프트웨어 전공 무관")),
            job(2, "개발", req("소프트웨어 관련 전공", kind="preferred")),
            job(3, "개발", req("소프트웨어 전공자"), req("Python 또는 SQL", "Python", "SQL"),
                req("Linux 운영", "Linux"), req("AWS 사용", "AWS", kind="preferred"))
        ], profile)
        self.assertEqual([r["posting_job_id"] for r in ranked], [3, 2, 1])
        self.assertEqual(ranked[0]["check"], "Linux 운영")
        self.assertFalse(ranked[-1]["reasons"])

    def test_bounds_and_scope(self):
        row = job(1, "개발", req("공통"), req("경력 2~4년", scope="경력"))
        row.update(experienced_min_years=2, experienced_max_years=4)
        def run(track, years):
            return recommend([row], dict(skills=[], certificates=[], career=track, experience_years=years))
        self.assertEqual(len(run("신입", 0)[0]["requirements"]), 1)
        self.assertEqual([bool(run("경력", y)) for y in (1, 2, 4, 5)], [False, True, True, False])

    @patch("rag.conversation.candidates")
    def test_multiple_roles_and_resets(self, read):
        read.return_value = [
            job(1, "DBA", req("Linux 필수", "Linux")),
            job(2, "Data Engineer", req("ETL 운영"), area="부산"),
            job(3, "회계", req("SQL 활용", "SQL")),
            job(4, "DBA", req("경력직"), career="경력")]
        chat = Conversation("supabase")
        def ids(q):
            return [r["id"] for r in chat.ask(q, online=False)["sources"]]
        self.assertEqual(ids("신입 DBA나 데이터 엔지니어 추천"), [1, 2])
        self.assertEqual(ids("서울 정규직만 보여줘"), [1])
        self.assertIn("Linux 필수", chat.ask("1번 부족한 점은?", online=False)["answer"])
        self.assertEqual(ids("지역 제한 풀어줘"), [1, 2])
        self.assertEqual(chat.filters["employment"], "정규직")
        self.assertEqual(ids("데이터 엔지니어 말고 DBA만 추천"), [1])
        self.assertEqual(ids("직무 제한 해제"), [1, 2, 3])

    @patch("rag.conversation.candidates")
    def test_no_weak_business_fallback(self, read):
        read.return_value = [job(1, "회계", req("SQL", "SQL")),
                             job(2, "백엔드", req("PostgreSQL 튜닝", "PostgreSQL"))]
        reply = Conversation("supabase").ask("DBA나 데이터 엔지니어 추천", online=False)
        self.assertEqual([s["id"] for s in reply["sources"]], [2])
        self.assertIn("관련 요건", reply["sources"][0]["reasons"][0])
