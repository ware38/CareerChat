import unittest

from ingestion.llm_pilot import audit, candidate, lines_for, review_flags


class PilotTest(unittest.TestCase):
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
        self.draft["raw_text"] = "개발자 모집\n회계직 채용\n핵심역량\n영어\n" + self.draft["raw_text"]
        self.assertEqual(len(review_flags(self.draft)), 2)
