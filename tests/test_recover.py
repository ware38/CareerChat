import unittest
from copy import deepcopy

from ingestion.recover import MARK, recover
from ingestion.sections import sections


def example(raw, title="구매담당 모집"):
    return dict(title=title, company="회사", raw_text=raw,
                position=dict(role="구매관리", employment_type=None, location=None))


class RecoverTest(unittest.TestCase):
    def test_contact_header_ends_section(self):
        blocks = list(sections("우대사항\n엑셀 경험\n문의처\n담당자 : 채용팀"))
        self.assertEqual(blocks[0][2].strip(), "엑셀 경험")

    def test_redaction_keeps_source_and_evidence(self):
        draft = example("자격요건\n경력무관\n문의처\n담당자 : 테스트\n010-0000-0000\nuser\n@example.org")
        original = deepcopy(draft)
        data, changes = recover(draft)
        self.assertEqual(original, draft)
        self.assertEqual(changes, ["redacted"])
        self.assertEqual(data["raw_text"], "자격요건\n경력무관\n문의처\n" + "\n".join([MARK]*3))

    def test_no_inference_from_intern_experience_or_conflict(self):
        for raw in ["유관업무 경험자(인턴·알바)", "고용형태 : 계약직\n정규직 전환 가능",
                    "고용형태 : 정규직\n계약직 모집", "채용형 인턴 모집"]:
            self.assertIsNone(recover(example(raw))[0]["position"]["employment_type"])

    def test_explicit_fields_only(self):
        data, _ = recover(example("근무지 : 광주광역시 북구 첨단로 1\n근무형태 : 정규직(수습 3개월)"))
        self.assertEqual(data["position"]["location"], "광주 북구")
        self.assertEqual(data["position"]["employment_type"], "정규직")
        self.assertIsNone(recover(example("근무지역\n세종시 및 서울"))[0])
        self.assertIsNone(recover(example("본사 : 서울 강남구"))[0]["position"]["location"])
        self.assertIsNone(recover(example("담당자: 경력 3년 필수"))[0])
