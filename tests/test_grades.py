import unittest
from unittest.mock import patch

from ingestion.grades import documents, extract
from rag.skill_evidence import search_skill_evidence


def draft(raw):
    return {"position": {"role": "회계"}, "raw_text": raw}


class GradeTests(unittest.TestCase):
    def test_partial_metadata_and_exact_quotes(self):
        raw = "자격요건\nㆍPython 활용 가능\n우대사항\nㆍ전산회계 자격증 보유\n복리후생\n영어 지원 가능"
        items = extract(draft(raw))
        self.assertEqual([e["kind"] for e in items], ["required", "preferred"])
        self.assertTrue(all(e["evidence"] in raw for e in items))

    def test_ambiguous_and_contact(self):
        for raw in ("영어 가능자", "지원자격\n영어 가능자\n지원자격\n회계 경험",
                    "우대사항\n영어 가능자 010-1234-5678\n회계 경험자 test@example.com",
                    "지원자격\n영어 가능자 우대", "우대사항\n영어 면접 가능자"):
            self.assertFalse(extract(draft(raw)))

    def test_model_specific_cache(self):
        row = dict(role="회계", excerpts=extract(draft("우대사항\n회계 경력 보유")))
        self.assertNotEqual(next(documents([row], "a"))[0], next(documents([row], "b"))[0])

    @patch("rag.skill_evidence.query_vector", return_value=("test", [1, 0]))
    @patch("rag.skill_evidence.read", return_value={"rows": []})
    @patch("rag.skill_evidence.cached")
    def test_closed_excluded(self, cache, *_):
        cache.return_value = [({"deadline": "2000-01-01"}, [1, 0]), ({"grade": "B"}, [1, 1])]
        result = search_skill_evidence("영어", local=True)
        self.assertEqual([r["grade"] for r in result], ["B"])
