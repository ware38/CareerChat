from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ingestion.remaining import inspect_draft, read, checkpoint, stage, structured, audit


def example():
    return dict(company="회사", title="기획", source_site="jobkorea", source_posting_id="123",
                selected_source_position_id="abc", is_closed=False,
                raw_text="자격요건\nㆍ학력 : 대졸\nㆍ경력 : 경력\n무관\n우대사항\nㆍ엑셀 사용",
                position=dict(role="기획", location="서울", employment_type="정규직",
                              source_position_id="abc"))


class RemainingTest(unittest.TestCase):
    def test_split_career(self):
        draft = example()
        data = structured(draft)
        self.assertEqual(audit(draft, data), [])
        job, = data["jobs"]
        self.assertEqual(job["career"], "무관")
        self.assertEqual(job["requirements"][1]["evidence"], "경력 : 경력\n무관")

    def test_contact_boundary_and_conflict(self):
        for text, reason in [("010-0000-0000", "contact"), ("abc@example.com", "contact"),
                             ("담당자 : 채용팀", "boundary")]:
            d = example()
            d["raw_text"] += "\n" + text
            self.assertEqual(inspect_draft(d), reason)
        self.assertEqual(inspect_draft(dict(example(), title="계약직")), "employment_conflict")

    def test_dedup_and_resume(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = "123_abc.json"
            for b in ("one", "two"):
                f = root / "raw" / b
                f.mkdir(parents=True)
                checkpoint(f / name, example())
                checkpoint(f / "queue.json", [dict(status="done", files=[name])])
            batch = stage(root, "first_rules")
            self.assertEqual(len(read(batch / "queue.json")), 1)
            checkpoint(f / name, dict(example(), title="기획 업무"))
            self.assertEqual(read(stage(root, "second_rules") / "selection.json")[name], "conflict")
            (root / "processed").mkdir()
            checkpoint(root / "processed/123_abc.reviewed.json", structured(example()))
            self.assertFalse(read(stage(root, "third_rules") / "queue.json"))
            self.assertEqual(len(read(stage(root, "first_rules") / "queue.json")), 1)
