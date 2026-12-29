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

    def test_group_is_one_v3_item_and_reports_only_missing_branch(self):
        proof = "SQL 및 (Java 또는 Python)"
        self.job["requirements"] = [requirement(proof), requirement("Excel", "preferred")]
        profile = {"skills": ["SQL", "Excel"]}
        reply = analyze_skills(101, profile)
        self.assertEqual([c["result"] for c in reply["checks"]], ["unknown", "met"])
        self.assertIn("필수 · 추가 확인: Java 사용 가능 여부 또는 Python 사용 가능 여부", reply["answer"])
        self.assertEqual(required_match_rate(reply["checks"]), 0)
        profile["skills"].append("python")
        reply = analyze_skills(101, profile)
        self.assertEqual(required_match_rate(reply["checks"]), 1)
        self.assertEqual(len(reply["checks"]), 2)
        self.assertEqual(reply["checks"][0]["evidence"], proof + " 필수")
        self.assertNotIn("필수 · 추가 확인", reply["answer"])

    def test_operators_and_incomplete_profile(self):
        for text, skills, expected in [
            ("SQL 및 Excel", ["SQL"], "unknown"),
            ("SQL 및 Excel", ["SQL", "Excel"], "met"),
            ("SQL 및 Excel 등 데이터 활용 가능자", ["SQL", "엑셀"], "met"),
            ("Python 또는 Java", ["Java"], "met"),
            ("Java OR SQL", ["JavaScript", "SQLD"], "unknown"),
            ("(Java OR Python) AND (SQL OR R)", ["Python", "R"], "met"),
            ("Java 또는 Python 및 SQL", ["Java"], "unknown"),
            ("SQL, R, Python 중 1개 이상", ["R"], "met"),
            ("SQL, R, Python 중 2개 이상", ["SQL"], "unknown"),
            ("Java 및 (SQL 또는 Python)", ["SQL", "Python"], "unknown"),
            ("SQL 및 (Python 또는 Java", ["SQL", "Python"], "unknown"),
        ]:
            with self.subTest(text=text, skills=skills):
                self.job["requirements"] = [requirement(text)]
                reply = analyze_skills(101, {"skills": skills})
                self.assertEqual(reply["checks"][0]["result"], expected)

    def test_project_needs_the_right_technology_and_work(self):
        self.job["requirements"] = [requirement("Python 또는 Java를 활용한 개발 경험")]
        for project, expected in [
            ("JavaScript로 결제 API 개발", "unknown"),
            ("Java 수강 후 Python 공부 예정", "unknown"),
            ("Java 개발 경험이 없음", "unknown"),
            ("Java를 공부했고 다른 도구로 웹 서비스 개발", "unknown"),
            ("Python으로 주문 시스템 개발", "met"),
            ("Java 결제 모듈 구현", "met"),
        ]:
            with self.subTest(project=project):
                reply = analyze_skills(101, {"skills": ["Python"], "projects": [project]})
                self.assertEqual(reply["checks"][0]["result"], expected)

    def test_named_example_in_it_certificate_requirement(self):
        self.job["requirements"] = [requirement("정보처리기사 등 IT 관련 자격증 보유자", "preferred")]
        for certificates, expected in [(["정보처리기사"], "met"), (["산업안전기사"], "unknown")]:
            with self.subTest(certificates=certificates):
                reply = analyze_skills(101, {"certificates": certificates})
                self.assertEqual(reply["checks"][0]["result"], expected)

    def test_training_and_other_technology_do_not_prove_python_development(self):
        self.job["requirements"] = [requirement("Python 개발 경험"), requirement("Java 개발 경험")]
        for project, expected in [
            ("Python은 학습만 했고 Java로 서비스 개발", ["unknown", "met"]),
            ("Python은 학습만 했고, Java로 서비스 개발", ["unknown", "met"]),
            ("Python 개발자 양성 과정 이수", ["unknown", "unknown"]),
            ("Python 개발 교육 이수 후 Java로 서비스 개발", ["unknown", "met"]),
            ("Python은 학습만, Java로 서비스 개발", ["unknown", "met"]),
            ("Python 개발 입문 부트캠프 수료", ["unknown", "unknown"]),
            ("Python 개발 강의 수강 후 Python으로 결제 API 구현", ["met", "unknown"]),
            ("Python 부트캠프에서 직접 웹 서비스 개발", ["met", "unknown"]),
        ]:
            with self.subTest(project=project):
                reply = analyze_skills(101, {"skills": ["Python"], "projects": [project]})
                self.assertEqual([c["result"] for c in reply["checks"]], expected)

    def test_sw_certificate_and_alternative_development_experience(self):
        self.job["requirements"] = [
            requirement("정보처리기사 등 SW 개발 관련 자격증 보유자", "preferred"),
            requirement("Python 또는 Java를 활용한 개발 경험이 있는 분"),
        ]
        for project, expected in [
            ("Python 개발자 양성 과정 이수", "unknown"),
            ("Python은 학습만 했고, Java로 서비스 개발", "met"),
            ("Python 개발 교육 이수 후 Java로 서비스 개발", "met"),
        ]:
            with self.subTest(project=project):
                reply = analyze_skills(101, {"certificates": ["정보처리기사"], "projects": [project]})
                self.assertEqual([c["result"] for c in reply["checks"]], ["met", expected])

    def test_training_and_work_use_the_same_evidence_for_checks_and_fit(self):
        self.job["requirements"] = [requirement("Python 개발 경험"), requirement("Java 개발 경험")]
        absent, studied, built = ("unknown", 0), ("unknown", 50), ("met", 100)
        for project, expected in [
            ("Java로 개발하고 싶어요", [absent, absent]),
            ("Java로 서버를 개발하려 합니다", [absent, absent]),
            ("Java로 서비스 개발을 못 했습니다", [absent, absent]),
            ("Python 강의 수강 후 Java로 개발하고 싶어요", [studied, absent]),
            ("Python 강의 수강 후 Python으로 결제 API 구현하고 싶어요", [studied, absent]),
            ("Python 강의 수강 후 Java로 서버 개발을 해 보고 싶습니다", [studied, absent]),
            ("Python 개발 교육 이수 후 Java로 개발하지 않았어요", [studied, absent]),
            ("Python 개발 교육 수료 후 Java로 서비스 개발", [studied, built]),
            ("Python 개발 강의 수강 후 Python으로 결제 API 구현", [built, absent]),
            ("Python 개발 학습만, Java로 서비스 개발", [studied, built]),
            ("Python 개발 공부 후 Java로 서비스 개발", [studied, built]),
            ("Python 개발만 공부하고, Java로 개발은 못했음", [studied, absent]),
            ("Python으로 직접 웹 개발 프로젝트를 마치고 부트캠프 수료", [built, absent]),
            ("Python 부트캠프에서 직접 웹 서비스 개발", [built, absent]),
        ]:
            with self.subTest(project=project):
                reply = analyze_skills(101, {"projects": [project]}, include_fit=True)
                self.assertEqual([(check["result"], unit["score"])
                                  for check, unit in zip(reply["checks"], reply["fit"]["items"], strict=True)],
                                 expected)

    def test_major_and_certificate_options_do_not_share_fields(self):
        reqs = ["전공 : 전기공학과, 전기전자공학과", "정보처리기사·SQLD 등 관련 자격증 보유자",
                "SQLD 및 정보처리기사 자격증 보유", "자격증 : CCNA, CCNP, CCIE",
                "자격증 : 정보처리기사 및 업무 관련 자격증"]
        self.job["requirements"] = [requirement(s, "preferred") for s in reqs]
        profile = {"major": "전기공학", "certificates": ["sqld", "CCNA"], "skills": ["정보처리기사"]}
        first = analyze_skills(101, profile)
        self.assertEqual([c["result"] for c in first["checks"]], ["met", "met", "unknown", "unknown", "unknown"])
        self.assertIn("우대 · 추가 확인", first["answer"])
        self.assertIsNone(required_match_rate(first["checks"]))
        profile.update(major="전기", certificates=["SQLD", "정보처리 기사"])
        later = analyze_skills(101, profile)
        self.assertEqual([c["result"] for c in later["checks"]], ["unknown", "met", "met", "unknown", "unknown"])

    def test_major_or_certificate_and_major_plus_certificate(self):
        self.job["requirements"] = [
            requirement("전공: 물류학과 또는 물류관리사 자격증 보유자"),
            requirement("전공: 물류학과 및 물류관리사 자격증 보유자", "preferred"),
        ]
        for major, certs, expected in [
            ("물류학과", [], ["met", "unknown"]),
            ("경영학과", ["물류관리사"], ["met", "unknown"]),
            ("물류학과", ["물류관리사"], ["met", "met"]),
            ("경영학과", [], ["unknown", "unknown"]),
        ]:
            with self.subTest(major=major, certs=certs):
                reply = analyze_skills(101, {"major": major, "certificates": certs})
                self.assertEqual([c["result"] for c in reply["checks"]], expected)

    def test_year_evidence_and_position_range_must_agree(self):
        self.job.update(experienced_min_years=2, experienced_max_years=5)
        self.job["requirements"] = [requirement("경력 : 2년 이상 5년 이하"),
                                    requirement("DB 운영 경력 2년 이상", "preferred")]
        for years, expected in [(1, "unmet"), (2, "met"), (5, "met"), (5.5, "unmet"), (None, "unknown")]:
            with self.subTest(years=years):
                reply = analyze_skills(101, {"career": "경력", "experience_years": years})
                self.assertEqual([c["result"] for c in reply["checks"]], [expected, "unknown"])
                self.assertIn("총경력과 구분", reply["answer"])
        self.job["experienced_min_years"] = 3
        reply = analyze_skills(101, {"career": "경력", "experience_years": 4})
        self.assertEqual(reply["checks"][0]["result"], "unknown")
        self.assertIn("원문", reply["answer"])

    def test_year_bound_and_technology_are_one_requirement(self):
        self.job.update(career="경력", experienced_min_years=3)
        self.job["requirements"] = [requirement("경력 3년 이상 및 (Java 또는 Python)")]
        for years, skills, expected in [
            (2, [], "unmet"), (3, [], "unknown"), (4, ["Java"], "met"),
            (4, ["Python"], "met"), (4, ["JavaScript"], "unknown"),
        ]:
            with self.subTest(years=years, skills=skills):
                reply = analyze_skills(101, {"career": "경력", "experience_years": years, "skills": skills})
                self.assertEqual([c["result"] for c in reply["checks"]], [expected])

    def test_confirmation_stays_with_same_job_track_and_original_text(self):
        req = requirement("SQL 및 Excel")
        self.job["requirements"] = [req]
        profile = {"skills": ["SQL"], "career": "경력"}
        reply = analyze_skills(101, profile)
        answer = dict(reply["checks"][0], result="unmet")
        profile["_learning"] = {"job_id": 101, "career": "경력", "answers": [answer]}
        confirmed = analyze_skills(101, profile)
        self.assertEqual(confirmed["checks"][0]["result"], "unmet")
        self.assertNotIn("추가 확인", confirmed["answer"])
        for job_id, career in ((102, "경력"), (101, "신입")):
            other = analyze_skills(job_id, dict(profile, career=career))
            self.assertEqual(other["checks"][0]["result"], "unknown")
        req["evidence"] = "SQL 및 Python 필수"
        self.assertEqual(analyze_skills(101, profile)["checks"][0]["result"], "unknown")

    def test_invalid_input(self):
        for job_id, profile in [(True, {}), ("101", {}), (101, None), (101, {"skills": "SQL"})]:
            self.assertEqual(analyze_skills(job_id, profile)["status"], "error")
        self.lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
