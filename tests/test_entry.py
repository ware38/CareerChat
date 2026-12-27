import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ingestion import entry


class EntryTests(unittest.TestCase):
    def test_pages_limited_to_matching_results(self):
        html = '<div data-sentry-component="Pagination">' + "".join(
            f'<a href="{path}?stext={word}&amp;Page_No={page}">{page}</a>'
            for path, word, page in (("", "DBA 신입", 2), ("", "회계", 3),
                                     ("https://other.example/", "DBA 신입", 4), ("", "DBA 신입", 9))) + "</div>"
        self.assertEqual(list(entry.page_numbers(html, "DBA 신입")), [2])

    def test_card_filter(self):
        cards = "".join(f'<div data-sentry-component="CardJob"><a href="/Recruit/GI_Read/{i}">{t}</a></div>'
                        for i, t in enumerate(("신입 지원 불가", "경력 무관", "신입·경력", "경력 3년", "경력자만")))
        self.assertEqual([r["number"] for r in entry.queue(entry.entry_urls(cards))], ["1", "2"])

    def test_resume_and_existing_numbers(self):
        rows = [dict(number=str(i), requested=[]) for i in range(3)]
        items = [dict(rows[0], status="done")]
        entry.extend(items, [rows, rows], {"1"})
        self.assertEqual([(r["number"], r["status"]) for r in items], [("0", "done"), ("2", "pending")])

    @patch("ingestion.entry.process")
    @patch("ingestion.entry.ScaleClient")
    def test_stop_at_target_and_reuse(self, client, process):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "raw/entry03"
            folder.mkdir(parents=True)
            client.return_value.search.return_value = (
                '<div data-sentry-component="CardJob"><a href="/Recruit/GI_Read/15">신입</a></div>')

            def save(_, dest, items, limit):
                self.assertEqual(limit, 1)
                entry.checkpoint(dest / "15_a.json", dict(source_site="jobkorea", source_posting_id="15",
                                                         selected_source_position_id="a", is_closed=False))
                items[0].update(status="done", files=["15_a.json"])
                entry.checkpoint(dest / "queue.json", items)

            process.side_effect = save
            with patch.object(entry, "FOLDER", folder):
                entry.run(1)
                entry.run(1)
            process.assert_called_once()
