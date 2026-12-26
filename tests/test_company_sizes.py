import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from database.connection import init_demo
from ingestion.company_sizes import apply_sizes, collect, preview, verified


class SizeTests(TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        init_demo(db)
        db.executemany("INSERT INTO companies (company_id,name,company_size) VALUES (?,?,?)",
                       [(1, "예제", None), (2, "기존", "중견기업"), (3, "타사", None)])
        for i in range(1, 4):
            db.execute("""INSERT INTO postings (posting_id, company_id, source_site, source_posting_id,
                       title, source_url, is_closed) VALUES (?,?,'jobkorea',?,'공고','url',0)""", (i,i,str(i)))
            db.execute("""INSERT INTO posting_jobs (posting_id,source_position_id,position_title,role)
                          VALUES (?,'a','개발','개발')""", (i,))
        db.execute("""INSERT INTO posting_jobs (posting_id,source_position_id,position_title,role)
                      VALUES (1,'b','기획','기획')""")
        db.commit()
        self.items = {("1","a"): "예제", ("1","b"): "예제", ("2","a"): "기존"}
        self.sizes = dict.fromkeys(self.items, "중소기업")

    def test_preserve_and_rerun(self):
        self.assertEqual(apply_sizes(self.db, self.items, self.sizes), (1,3,1))
        self.assertEqual(apply_sizes(self.db, self.items, self.sizes), (0,3,1))
        self.assertEqual([r[0] for r in self.db.execute("SELECT company_size FROM companies ORDER BY company_id")],
                         ["중소기업", "중견기업", None])

    def test_reject_missing_conflicting_or_wrong_company(self):
        for items, sizes in [(self.items, {**self.sizes, ("1","b"): "대기업"}),
                             ({**self.items, ("2","a"): "다른 회사"}, self.sizes),
                             (self.items, {**self.sizes, ("9","a"): "중견기업"})]:
            with self.assertRaises(ValueError), self.db:
                apply_sizes(self.db, items, sizes)
            self.assertIsNone(self.db.execute("SELECT company_size FROM companies WHERE company_id=1").fetchone()[0])

    @patch("ingestion.company_sizes.JobKorea")
    def test_cache_by_posting_and_identity(self, client):
        stream = json.dumps(dict(jobId=1, postingCompanyName="예제", companyTypeName="중견기업"),
                            ensure_ascii=False, separators=(",",":"))
        client.return_value.fetch.return_value = "<script>self.__next_f.push(" + json.dumps([1,stream]) + ")</script>"
        items = {("1","a"): "예제", ("1","b"): "예제"}
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            collect(items, folder)
            collect(items, folder)
            client.return_value.fetch.assert_called_once()
            self.assertEqual(preview(items,folder), dict.fromkeys(items,"중견기업"))
            record = json.loads((folder/"1.json").read_text(encoding="utf8"))
            self.assertEqual(verified(record,"1","예제 "), "중견기업")
            self.assertIsNone(verified(record, "1", "다른 회사"))
            self.assertIsNone(verified({**record, "ids": ["1","2"]}, "1", "예제"))
