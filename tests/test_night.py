import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ingestion import night
from ingestion.business import stage
from ingestion.scale import checkpoint, read, shortlist


class NightTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "raw/night01"
        self.folder.mkdir(parents=True)
        self.enterContext(patch.object(night, "ROOT", self.root))
        self.enterContext(patch.object(night, "FOLDER", self.folder))

    def make(self, n, role, closed=False):
        file = f"1_{n}.json"
        data = dict(source_site="jobkorea", source_posting_id="1", is_closed=closed,
                    selected_source_position_id=n, raw_text="자격요건\n경력 무관",
                    position=dict(role=role, location="서울", employment_type="정규직", source_position_id=n))
        checkpoint(self.folder / file, data)
        return file

    def test_position_count_and_split(self):
        files = [self.make("a","회계"), self.make("b","DBA"), self.make("c","ERP",True)]
        checkpoint(self.folder / "queue.json", [dict(number="1",status="done",files=files),
                      dict(number="2",status="review",files=files)])
        (self.root / "processed").mkdir()
        checkpoint(self.root / "processed/1_a.reviewed.json", dict(source_site="jobkorea",
                   source_posting_id="1", is_closed=False, jobs=[dict(source_position_id="a")]))
        shortlist(self.root)
        self.assertEqual(stage(self.root), {"회계":1})
        self.assertEqual(len(night.inventory(self.root)), 2)
        self.assertEqual(read(self.root/"raw/it_priority/queue.json")[0]["files"], ["1_b.json"])

    @patch("ingestion.night.process")
    @patch("ingestion.night.ScaleClient")
    def test_extend_exhausted_keywords(self, client, process):
        previous = self.root / "raw/old"
        previous.mkdir()
        checkpoint(previous / "searches.json", {"무역관리": []})
        checkpoint(self.folder / "searches.json", {"재무팀": []})
        with patch.object(night, "KEYWORDS", ()), patch.object(night, "ROLES", ()):
            words = list(night.keywords())
        self.assertNotIn("무역관리", words)
        self.assertEqual(words[0], "재무팀")
        client.return_value.search.return_value = '<a href="/Recruit/GI_Read/1">A</a>'
        def collect(client, folder, items, limit):
            self.assertEqual(len(items), 1)
            items[0].update(status="done", files=[self.make("a", "경영기획")])
            checkpoint(folder / "queue.json", items)
        process.side_effect = collect
        with patch.object(night, "keywords", return_value=words[:2]):
            night.run(1)
        client.return_value.search.assert_called_once_with("경영기획팀")
        self.assertEqual(len(night.inventory(self.root)), 1)

    @patch("ingestion.night.process")
    def test_stop_on_target_and_resume(self, process):
        path = self.folder / "queue.json"
        checkpoint(path, [dict(status="pending",number=str(i),requested=[]) for i in (1,2)])
        def collect(client, folder, items, limit):
            self.assertEqual(limit, 1)
            items[0].update(status="done",files=[self.make("a","마케팅")])
            checkpoint(path,items)
        process.side_effect = collect
        night.run(1)
        night.run(1)
        process.assert_called_once()
        self.assertEqual(read(path)[1]["status"],"pending")
