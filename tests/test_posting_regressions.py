"""실제 공고 대조에서 찾은 표현을 짧은 가상 공고로 재현한다. DB·API 호출 없음."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.analysis import analyze_skills
from agent.parser import PostingParseError, parse_posting
from schemas.posting_extraction import Posting


def req(text, name=None, kind="required", applies_to="공통"):
    return dict(kind=kind, name=name or text, evidence=text, applies_to=applies_to, keywords=[])


def parse_sample(text, requirements, **fields):
    job = dict(role="분석", location=None, career="신입·경력", employment_type=None,
               experienced_min_years=None, experienced_max_years=None, requirements=requirements)
    posting = Posting(company=None, jobs=[dict(job, **fields)])
    client = SimpleNamespace(responses=SimpleNamespace(
        parse=lambda **kwargs: SimpleNamespace(output_parsed=posting)))
    return parse_posting(text, client)["jobs"][0]


def checks(job, **profile):
    with patch("agent.analysis.get_job_detail", return_value=job), patch("rag.jobs.certificate_scores", return_value={}):
        reply = analyze_skills(1, profile)
    assert reply["status"] == "ok"
    return reply["checks"]


class PostingRegressionTest(unittest.TestCase):
    def test_exact_quote_recovered_only_for_whitespace(self):
        text = "우대사항\nㆍ운전가능자\nㆍ글쓰기\u00a0 능력"
        job = parse_sample(text, [req("운전 가능자"), req("글쓰기 능력")])
        self.assertEqual([r["evidence"] for r in job["requirements"]], ["운전가능자", "글쓰기\u00a0 능력"])
        with self.assertRaises(PostingParseError):
            parse_sample(text, [req("운전면허 보유")])

    def test_no_restriction_is_not_a_missing_skill(self):
        free = ["학력: 무관", "경력 : 경력무관"]
        conditions = [req(x) for x in free + ["학력 무관, 석사 우대"]]
        job = parse_sample("\n".join(r["evidence"] for r in conditions), conditions)
        self.assertEqual([q["name"] for q in job["requirements"]], ["학력 무관, 석사 우대"])
        job["requirements"] = conditions
        self.assertEqual(len(checks(job)), 1)

    def test_entry_track_has_no_invented_zero_bound(self):
        job = parse_sample("신입 모집", [], career="신입", experienced_min_years=0, experienced_max_years=0)
        self.assertEqual((job["experienced_min_years"], job["experienced_max_years"]), (None, None))

    def test_mixed_track_bullets_and_portfolio(self):
        text = ("자격요건\nㆍ신입 또는 경력 5년 이하\nㆍ신입의 경우 개발에 관심\n"
                "ㆍ경력자의 경우 웹 개발 경험\n우대사항\nㆍ포트폴리오는 필수는 아니나 제출 시 우대")
        job = parse_sample(text, [req("포트폴리오는 필수는 아니나 제출 시 우대")])
        entry = checks(job, career="신입")
        experienced = checks(job, career="경력", experience_years=6)
        self.assertEqual([c["kind"] for c in entry], ["required", "preferred"])
        self.assertIn("신입의 경우", entry[0]["evidence"])
        self.assertEqual([c["result"] for c in experienced], ["unmet", "unknown", "unknown"])
        self.assertIn("경력자의 경우", experienced[1]["evidence"])

    def test_two_roles_do_not_share_a_recovered_year_limit(self):
        job = parse_sample("분석\n경력 3년 이상", [])
        model = Posting(company=None, jobs=[job, dict(job, role="마케팅", requirements=[])])
        client = SimpleNamespace(responses=SimpleNamespace(
            parse=lambda **kwargs: SimpleNamespace(output_parsed=model)))
        rows = parse_posting("분석\n경력 3년 이상\n마케팅", client)["jobs"]
        self.assertEqual(rows[1]["requirements"], [])

    def test_explicit_range_omitted_by_model(self):
        quote = "경력 : 2년 이상 ~ 10년 이하"
        raw = "자격요건\n제안서 작성 필수 " + quote + " [우대사항] 발표 경험"
        job = parse_sample(raw, [req("제안서 작성 필수")], career="경력")
        self.assertEqual(job["requirements"][-1]["evidence"], quote)
        for years, result in [(1, "unmet"), (2, "met"), (10, "met"), (11, "unmet")]:
            self.assertEqual(checks(job, career="경력", experience_years=years)[-1]["result"], result)

    def test_mixed_track_min_and_max_are_only_for_experienced(self):
        for text, low, high, short, long in [
            ("경력 : 신입·경력4년↑", 4, None, "unmet", "met"),
            ("신입 또는 경력 5년 이하", None, 5, "met", "unmet"),
        ]:
            with self.subTest(text=text):
                job = parse_sample(text, [req(text, "경력")])
                self.assertEqual((job["experienced_min_years"], job["experienced_max_years"]), (low, high))
                self.assertEqual(job["requirements"][0]["applies_to"], "경력")
                self.assertFalse(checks(job, career="신입", experience_years=0))
                job["requirements"][0]["applies_to"] = "공통"  # 기존 DB 행
                self.assertFalse(checks(job, career="신입", experience_years=0))
                for years, result in [(1, short), (6, long), (None, "unknown")]:
                    self.assertEqual(checks(job, career="경력", experience_years=years)[0]["result"], result)

    def test_shortened_title_uses_evidence_and_checks_db_consistency(self):
        job = parse_sample("경력 : 경력 3년 이상", [req("경력 3년 이상", "경력")], career="경력")
        self.assertEqual(checks(job, career="경력", experience_years=3)[0]["result"], "met")
        job["experienced_min_years"] = 6
        self.assertEqual(checks(job, career="경력", experience_years=3)[0]["result"], "unknown")

    def test_specific_experience_and_combined_skills(self):
        tech = req("Linux 사용과 스크립트 언어(Shell, Python) 사용 필수", "Python")
        db = req("DB 운영 경험 3년 이상", "DB")
        job = dict(role="DB 운영", requirements=[tech, db], experienced_min_years=3, experienced_max_years=None)
        results = checks(job, career="경력", experience_years=5, skills=["Python", "DB"])
        self.assertEqual([c["result"] for c in results], ["unknown", "unknown"])
        self.assertIn("Linux", results[0]["name"])

    def test_preferred_experience_is_not_a_mandatory_minimum(self):
        job = parse_sample("우대사항\n경력 2년 이상", [req("경력 2년 이상", kind="preferred")])
        self.assertIsNone(job["experienced_min_years"])
        self.assertEqual(checks(job, career="경력", experience_years=1)[0]["result"], "unknown")

    def test_section_check_restores_missing_preference_and_drops_duties(self):
        text = "담당업무\nㆍ앱 제작\n자격요건\nㆍ학력 무관\nㆍSQL\n우대사항\nㆍ포트폴리오 제출은 필수는 아니나 제출 시 우대\n전형절차\nㆍ면접"
        job = parse_sample(text, [req("앱 제작"), req("SQL")])
        qualifications = job["requirements"]
        self.assertEqual([r["kind"] for r in qualifications], ["required", "preferred"])
        self.assertIn("제출 시 우대", qualifications[1]["evidence"])
        self.assertTrue(all(r["evidence"] in text for r in qualifications))

    def test_elective_group_is_not_split_into_mandatory_items(self):
        raw = "자격요건\nㆍ다음 중 하나 이상\nㆍJava\nㆍSQL\n우대사항\nㆍ운전"
        job = parse_sample(raw, [req("다음 중 하나 이상\nㆍJava\nㆍSQL")])
        self.assertEqual(len(job["requirements"]), 1)

    def test_major_and_certificate_require_correct_profile_fields(self):
        degree = "전공 : 수학과, 응용통계학과"
        cert = "SQLD 등 관련 자격증 보유자"
        job = parse_sample(f"자격요건\nㆍSQL\n우대사항\nㆍ{degree}\nㆍ{cert}",
                           [req("SQL"), req("수학과, 응용통계학과", "전공", "preferred")])
        exact = checks(job, major="수학과", certificates=["sqld"])
        self.assertEqual([c["result"] for c in exact], ["unknown", "met", "met"])
        partial = checks(job, major="수학", skills=["SQLD"])
        self.assertEqual([c["result"] for c in partial], ["unknown"] * 3)
