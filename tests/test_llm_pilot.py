import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ingestion.llm_pilot import audit, candidate, fresh_sample, lines_for, review_flags, run


class PilotTest(unittest.TestCase):
    def test_fresh_balanced_sample(self):
        rows = []
        for group, title in (("it", "백엔드 개발자"), ("business", "회계")):
            for i in range(40):
                name = f"{len(rows)}_id.json"
                draft = dict(position=dict(role=title, location="서울", employment_type="정규직"),
                             raw_text=f"{title} {i}", reason="경력" if i % 2 else "구역")
                rows.append((group, "", name, draft))
        rows.insert(1, rows[0])
        rows.insert(2, ("it", "", "100_id.json", rows[0][-1]))

        def reject(draft):
            raise ValueError(draft["reason"])

        with TemporaryDirectory() as tmp, patch("ingestion.llm_pilot.ROOT", Path(tmp)), \
                patch("ingestion.llm_pilot.sample", return_value=rows), \
                patch("ingestion.llm_pilot.recover", side_effect=lambda d: (d, [])), \
                patch("ingestion.llm_pilot.structured", side_effect=reject):
            result = list(fresh_sample())
        self.assertEqual(len({d["raw_text"] for _, _, _, d in result}), 50)
        for group in ("it", "business"):
            reasons = [r for b, r, _, _ in result if b == group]
            self.assertEqual((reasons.count("경력"), reasons.count("구역")), (13, 12))

    def test_short_sample_aborts_before_billing(self):
        with TemporaryDirectory() as tmp, patch("ingestion.llm_pilot.ROOT", Path(tmp)), \
                patch("ingestion.llm_pilot.fresh_sample", return_value=[]), \
                patch("ingestion.llm_pilot.client") as client:
            with self.assertRaisesRegex(ValueError, "표본 부족"):
                run(2, True, fresh=True)
            client.assert_not_called()

    def setUp(self):
        self.draft = dict(company="회사", position=dict(role="개발", location="서울", employment_type="정규직"),
                          raw_text="자격요건\nㆍ대졸\nㆍ경력 사항: 경력\n우대사항\nㆍJava\n또는 Python")
        self.result = dict(labels=list("RRPC"), career_line=1, conflict=False)

    def parse(self):
        return candidate(self.draft, lines_for(self.draft["raw_text"]), self.result)

    def test_evidence_and_single_career_correction(self):
        data = self.parse()
        self.assertEqual(audit(self.draft, data), [])
        job, = data["jobs"]
        self.assertEqual(job["career"], "경력")
        self.assertEqual(job["requirements"][-1]["evidence"], "Java\n또는 Python")

    def test_incomplete_or_invalid_labels(self):
        for labels in ["RRP", "RRCC", "RRRC", "RRXC", "CRPC", "RCPC"]:
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                self.result["labels"] = list(labels)
                self.parse()

    def test_review_flags(self):
        self.draft["raw_text"] = "개발자 모집\n지원 자격\n대졸\n채용 절차 및 지원 방법\n상시채용입니다."
        self.assertEqual(review_flags(self.draft), [])
        self.draft["raw_text"] = "개발자 모집\n회계직 채용\n핵심역량\n영어\n" + self.draft["raw_text"]
        self.assertEqual(len(review_flags(self.draft)), 2)

    def test_incomplete_evidence_and_outside_career_need_review(self):
        self.draft["raw_text"] = "시설관리 경력\n자격요건\nㆍ대졸\nㆍ신입\n우대사항\nㆍJava(기초\n또는 Python"
        flags = review_flags(self.draft, self.parse())
        self.assertIn("근거 괄호 불일치", flags)
        self.assertIn("신입 공고의 구역 밖 경력 문구", flags)

    def test_shared_experience_and_education_suffix(self):
        for line, bounds in (("의료기기 또는 헬스케어 해외영업 경력 1년 이상", (1, None)),
                             ("소프트웨어 개발 경력 2~9년, 학력 무관", (2, 9))):
            self.draft["raw_text"] = f"자격요건\nㆍ대졸\nㆍ{line}\n우대사항\nㆍJava\n또는 Python"
            data = self.parse()
            self.assertEqual(audit(self.draft, data), [])
            job, = data["jobs"]
            self.assertEqual((job["experienced_min_years"], job["experienced_max_years"]), bounds)
            self.assertEqual(job["requirements"][1]["evidence"], line)

    def test_alternative_qualification_still_held(self):
        for line in ("석사 또는 헬스케어 해외영업 경력 1년 이상", "영업 경력 1년 이상 또는 관련 자격증",
                     "개발 경력 2~9년, 신입 가능"):
            self.draft["raw_text"] = f"자격요건\nㆍ대졸\nㆍ{line}\n우대사항\nㆍJava\n또는 Python"
            with self.assertRaises(ValueError):
                self.parse()

    def test_probation_is_not_prior_experience(self):
        raw = "자격요건\nㆍ대졸\nㆍ개발 경력 2~9년, 학력 무관\n우대사항\nㆍJava\n또는 Python\n근무조건\n"
        self.draft["raw_text"] = raw + "정규직 1명 (수습 3개월)"
        self.assertEqual(audit(self.draft, self.parse()), [])
        self.draft["raw_text"] = raw + "정규직 1명 (유관 경력 3개월)"
        with self.assertRaises(ValueError):
            self.parse()
