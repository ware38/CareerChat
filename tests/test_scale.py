import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ingestion.scale import Busy, checkpoint, collect_more, exclusive, priority_role, read, shortlist, stage_existing


class ScaleTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "raw" / "it06"
        self.folder.mkdir(parents=True)

    def test_lock(self):
        with exclusive(self.folder):
            with self.assertRaises(Busy), exclusive(self.folder):
                pass
        with exclusive(self.folder):
            pass

    @patch("ingestion.scale.ScaleClient")
    @patch("ingestion.scale.process")
    def test_continue_and_stop(self, process, client):
        def finish(client, folder, items, limit, **kwargs):
            pending = [i for i in items if i["status"] == "pending"]
            for item in pending[:limit]:
                item.update(status="done")
            checkpoint(folder / "queue.json", items)
        process.side_effect = finish
        client.return_value.search.return_value = '<a href="/Recruit/GI_Read/100">A</a><a href="/Recruit/GI_Read/101">B</a>'
        collect_more(self.folder, 1, ["IT"])
        collect_more(self.folder, 2, ["IT"])
        client.return_value.search.assert_called_once()
        path = self.folder / "queue.json"
        self.assertEqual([i["status"] for i in read(path)], ["done","done"])
        checkpoint(path, [dict(number="101",requested=[],status="failed",reason="IncompleteRead")])
        collect_more(self.folder, 2, ["IT"])
        self.assertEqual(read(self.folder / "retried.json"), ["101"])
        self.assertEqual(read(path)[0]["status"], "done")
        checkpoint(path, [dict(number="101",status="failed",reason="HTTP 429")])
        with self.assertRaises(SystemExit):
            collect_more(self.folder, 3, ["IT"])

    def test_reuse_excludes_cached_and_unrelated(self):
        old = self.folder.parent / "old"
        old.mkdir()
        cache = self.root / "private" / "old"
        cache.mkdir(parents=True)
        items = []
        for i, title in enumerate(["전산 개발", "마케팅 인턴", "데이터 분석", "DBA"], 1):
            name = f"{i}_X.json"
            data = dict(source_posting_id=str(i), selected_source_position_id="X", is_closed=i==4,
                        position=dict(source_position_id="X", role=title, employment_type="정규직"),
                        raw_text="자격요건\nSQL 활용 가능")
            checkpoint(old / name, data)
            items.append(dict(number=str(i), status="done", files=[name]))
        checkpoint(old / "queue.json", items)
        checkpoint(cache / "3_X.json.error", "review")
        stage_existing(self.root)
        shortlist(self.root)
        self.assertEqual(len(read(old.parent / "reuse01" / "queue.json")), 2)
        self.assertEqual(read(old.parent / "it_priority" / "queue.json"), items[:1])
        self.assertFalse(priority_role("IT 영업"))
        self.assertTrue(priority_role("MySQL 운영 DBA"))
        for title in ("DBMS 운영", "Oracle GoldenGate 엔지니어", "개인정보보호 컨설팅",
                      "시니어 JavaSpring", "데브옵스 엔지니어", "Robot Embedded Engineer"):
            self.assertTrue(priority_role(title), title)
        for title in ("DBMS 영업", "의료기기 연구개발", "중국 OEM협력사 개발품질관리"):
            self.assertFalse(priority_role(title), title)
