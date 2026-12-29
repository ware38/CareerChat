"""공유 DB나 API 키 없이 실행하는 v3 역량 분석 테스트."""
import unittest
from unittest.mock import patch

from agent.analysis import analyze_skills, required_match_rate


def requirement(name, kind="required", applies_to="공통"):
    return {
        "name": name,
        "kind": kind,
        "applies_to": applies_to,
        "evidence": name + (" 필수" if kind == "required" else " 우대"),
        "keywords": [name.split()[0]],
    }


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.job = {
            "posting_id": 1, "posting_job_id": 101, "company": "예시기업",
            "company_size": "중견기업", "sector": "민간", "source_url": None,
            "role": "데이터 분석", "location": None, "career": "신입",
            "employment_type": "정규직", "experienced_min_years": None,
            "experienced_max_years": None,
            "requirements": [
                requirement("SQL"),
                requirement("Python 프로젝트 경험", "preferred"),
            ],
        }
        mapping = patch("rag.jobs.certificate_scores", return_value={})
        mapping.start()
        self.addCleanup(mapping.stop)
        lookup = patch("agent.analysis.get_job_detail", return_value=self.job)
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def test_v3_handoff(self):
        reply = analyze_skills(101, {"career": "신입", "skills": [" sql "], "projects": []})
        self.lookup.assert_called_once_with(101)
        self.assertEqual(set(reply), {"status", "answer", "sources", "checks", "stats"})
        self.assertEqual(reply["status"], "ok")
        self.assertIsNone(reply["stats"])
        self.assertEqual(reply["checks"], [
            {"kind": "required", "name": "SQL", "evidence": "SQL 필수", "result": "met"},
            {"kind": "preferred", "name": "Python 프로젝트 경험",
             "evidence": "Python 프로젝트 경험 우대", "result": "unknown"},
        ])
        source, = reply["sources"]
        self.assertEqual(source["posting_job_id"], 101)
        self.assertEqual(source["excerpt"], "SQL 필수 / Python 프로젝트 경험 우대")
        self.assertNotIn("requirements", source)
        self.assertIn("requirements", self.job)
        self.assertIn("필수", reply["answer"])
        self.assertIn("우대", reply["answer"])
        self.assertEqual(required_match_rate(reply["checks"]), 1.0)
        self.assertIn("필수 요건 충족률 100%", reply["answer"])

    def test_required_rate_separates_unknown_and_projects_one_unmet(self):
        self.job.update(career="경력", experienced_min_years=3)
        self.job["requirements"] = [
            requirement("SQL"), requirement("Git", "preferred"),
            requirement("경력 3년 이상"), requirement("Python"), requirement("Docker"),
        ]
        profile = {"career": "경력", "experience_years": 1, "skills": ["SQL", "Git", "Python"]}
        reply = analyze_skills(101, profile)
        checks = reply["checks"]
        self.assertEqual(required_match_rate(checks), 0.5)
        self.assertEqual(required_match_rate(checks, after_one_improvement=True), 0.75)
        self.assertEqual([c["result"] for c in checks], ["met", "met", "unmet", "met", "unknown"])
        self.assertIn("필수 요건 충족률 50%", reply["answer"])
        self.assertIn("미충족 1건", reply["answer"])
        self.assertIn("확인 필요 1건", reply["answer"])
        self.assertIn("예상 필수 요건 충족률 75%", reply["answer"])
        self.assertIsNone(reply["stats"])
        self.lookup.assert_called_once_with(101)

    def test_missing_information_is_not_a_failed_condition(self):
        reply = analyze_skills(101, {})
        self.assertEqual(required_match_rate(reply["checks"]), 0.0)
        self.assertEqual(required_match_rate(reply["checks"], after_one_improvement=True), 0.0)
        self.assertIn("직무적합도 0%", reply["answer"])
        self.assertIn("0점 · 근거 부족", reply["answer"])
        self.assertIn("필수 요건 충족률 0%", reply["answer"])
        self.assertIn("미충족 0건", reply["answer"])
        self.assertIn("확인 필요 1건", reply["answer"])
        self.assertNotIn("예상 직무적합도", reply["answer"])

    def test_preferred_only_is_not_scored(self):
        unrestricted = dict(requirement("경력 무관"), evidence="경력 무관")
        self.job["requirements"] = [unrestricted, requirement("SQL", "preferred")]
        reply = analyze_skills(101, {"skills": ["SQL"]})
        self.assertIsNone(required_match_rate(reply["checks"]))
        self.assertIsNone(required_match_rate(reply["checks"], after_one_improvement=True))
        self.assertNotIn("%", reply["answer"])
        self.assertIn("필수 요건", reply["answer"])
        self.assertIn("우대", reply["answer"])

    def test_projection_is_one_item_and_does_not_round_the_ranking_value(self):
        checks = [
            {"kind": "required", "result": "met"},
            {"kind": "required", "result": "unmet"},
            {"kind": "required", "result": "unmet"},
            {"kind": "preferred", "result": "met"},
        ]
        self.assertEqual(required_match_rate(checks), 1 / 3)
        self.assertEqual(required_match_rate(checks, after_one_improvement=True), 2 / 3)
        self.assertEqual(required_match_rate(checks), 1 / 3)

    def test_skill_alone_does_not_prove_project(self):
        profile = {"skills": ["Python"], "certificates": [], "projects": []}
        checks = analyze_skills(101, profile)["checks"]
        self.assertEqual([c["result"] for c in checks], ["unknown", "unknown"])
        profile["projects"] = ["Python 프로젝트 경험"]
        self.assertEqual(analyze_skills(101, profile)["checks"][1]["result"], "met")

    def test_missing_career_asks_before_checking(self):
        self.job["requirements"].append(requirement("SQLD", applies_to="신입"))
        reply = analyze_skills(101, {})
        self.assertIn("신입", reply["answer"])
        self.assertIn("경력", reply["answer"])
        self.assertEqual(reply["checks"], [])
        self.assertIsNone(required_match_rate(reply["checks"]))
        self.assertNotIn("%", reply["answer"])

    def test_entry_skips_experienced_requirements(self):
        self.job.update(career="신입·경력", experienced_min_years=3)
        self.job["requirements"] = [
            requirement("SQL"),
            requirement("경력 3년 이상", applies_to="경력"),
            requirement("SQLD", applies_to="신입"),
        ]
        profile = {"career": "신입", "experience_years": 0, "certificates": ["sqld"]}
        reply = analyze_skills(101, profile)
        checks = reply["checks"]
        self.assertIn("필수 요건 충족률 50%", reply["answer"])
        self.assertEqual([(c["name"], c["result"]) for c in checks],
                         [("SQL", "unknown"), ("SQLD", "met")])

    def test_certificate_requirement_matches_only_held_credentials(self):
        self.job["requirements"] = [requirement("SQLD 보유")]
        for profile, expected in [({"skills": ["SQLD"]}, "unknown"),
                                  ({"certificates": ["SQLP"]}, "unknown"),
                                  ({"certificates": ["SQLD (SQL 개발자)"]}, "met")]:
            result = analyze_skills(101, profile, include_fit=True)
            self.assertEqual(result["checks"][0]["result"], expected)
            self.assertEqual(result["fit"]["rate"], 1 if expected == "met" else 0)

    def test_saved_posting_bullets_and_certificate_spacing(self):
        self.job.update(career="경력", experienced_min_years=3, experienced_max_years=10)
        evidence = ["* 경력 3년 이상 ~ 10년 이하", "* 정보처리 기사 자격증 보유",
                    "* DB 운영 경력 3년 이상", "* SQL 실무 경험"]
        self.job["requirements"] = [dict(requirement(s), evidence=s) for s in evidence]
        profile = {"career": "경력", "experience_years": 5, "skills": ["SQL", "정보처리기사"]}
        first = analyze_skills(101, profile)
        self.assertEqual(required_match_rate(first["checks"]), 0.25)
        profile["certificates"] = ["정보처리기사"]
        reply = analyze_skills(101, profile)
        self.assertEqual(required_match_rate(reply["checks"]), 0.5)
        self.assertEqual([c["result"] for c in reply["checks"]], ["met", "met", "unknown", "unknown"])
        self.assertEqual([c["evidence"] for c in reply["checks"]], evidence)

    def test_experience_range(self):
        self.job.update(career="경력", experienced_min_years=5, experienced_max_years=10)
        self.job["requirements"] = [requirement("경력 5 ~ 10년", applies_to="경력")]
        for years, expected in [(0, "unmet"), (5, "met"), (10, "met"), (11, "unmet"),
                                (None, "unknown"), (True, "unknown"), (-1, "unknown")]:
            with self.subTest(years=years):
                reply = analyze_skills(101, {"career": "경력", "experience_years": years})
                self.assertEqual(reply["checks"][0]["result"], expected)

    def test_total_experience_does_not_prove_specific_experience(self):
        self.job.update(career="경력", experienced_min_years=3)
        self.job["requirements"] = [
            requirement("경력 3년 이상"),
            requirement("Python 개발 경력 3년 이상"),
            requirement("경력 3년 이상", "preferred"),
        ]
        reply = analyze_skills(101, {"career": "경력", "experience_years": 2})
        self.assertEqual([c["result"] for c in reply["checks"]], ["unmet", "unknown", "unknown"])
        self.assertNotIn("지원 불가", reply["answer"])

    def test_no_requirements(self):
        self.job["requirements"] = []
        reply = analyze_skills(101, {})
        self.assertEqual(reply["checks"], [])
        self.assertIsNone(required_match_rate(reply["checks"]))
        self.assertNotIn("%", reply["answer"])
        self.assertEqual(reply["sources"][0]["excerpt"], "")

    def test_missing_job_and_database_failure(self):
        self.lookup.return_value = None
        self.assertEqual(analyze_skills(999, {})["status"], "no_data")
        self.lookup.side_effect = RuntimeError("DB 내부 정보")
        reply = analyze_skills(101, {})
        self.assertEqual(reply["status"], "error")
        self.assertNotIn("DB 내부 정보", reply["answer"])
        self.assertEqual(reply["sources"], [])
        self.assertEqual(reply["checks"], [])

    def test_invalid_input(self):
        for job_id, profile in [(True, {}), ("101", {}), (101, None), (101, {"skills": "SQL"})]:
            self.assertEqual(analyze_skills(job_id, profile)["status"], "error")
        self.lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
