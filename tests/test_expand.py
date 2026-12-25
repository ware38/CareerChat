import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ingestion.expand import checkpoint, expand, overnight, prepare, read


def item(number, status="pending"):
    return dict(number=str(number), status=status, requested=[])


class ExpandTests(unittest.TestCase):
    @patch("ingestion.expand.expand")
    @patch("ingestion.expand.time.sleep")
    def test_overnight_waits_for_handoff(self, sleep, run):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            path = folder / "queue.json"
            checkpoint(path, [item(1), item(2)])
            def advance(seconds):
                run.assert_not_called()
                if seconds == 30:
                    checkpoint(path, [item(1, "review"), item(2)])
            sleep.side_effect = advance
            overnight(folder, 2, after=1)
            run.assert_called_once_with(folder, 2, ocr=False)
            self.assertEqual(read(path)[1], item(2))

    @patch("ingestion.expand.expand")
    @patch("ingestion.expand.time.sleep")
    def test_overnight_stops_on_rate_limit(self, sleep, run):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            checkpoint(folder / "queue.json", [dict(item(1, "failed"), reason="HTTP 429")])
            with self.assertRaises(SystemExit):
                overnight(folder, 2, after=1)
            run.assert_not_called()

    def test_preserve_done_and_exclude_previous(self):
        with TemporaryDirectory() as temp:
            old = Path(temp) / "old"
            new = Path(temp) / "new"
            old.mkdir()
            checkpoint(old / "queue.json", [item(1), item(2), item(1, "done"), item(3, "review")])
            self.assertEqual(prepare(new), [item(2)])
            result = prepare(new, [[item(1), item(4)], [item(5), item(3)]])
            self.assertEqual(result, [item(2), item(5), item(4)])
            result[0].update(status="done", files=["2_x.json"])
            checkpoint(new / "queue.json", result)
            self.assertEqual(prepare(new), result)

    @patch("ingestion.expand.KEYWORDS", ("A", "B"))
    @patch("ingestion.expand.JobKorea")
    @patch("ingestion.expand.process")
    def test_search_resume(self, process, api):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "new"
            api.return_value.search.side_effect = [
                '<a href="/Recruit/GI_Read/11">job</a>', OSError("interrupted"),
                '<a href="/Recruit/GI_Read/22">job</a>']
            with self.assertRaises(OSError):
                expand(folder, 2)
            process.assert_not_called()
            expand(folder, 2)
            self.assertEqual(api.return_value.search.call_count, 3)
            self.assertEqual(read(folder / "queue.json"), [item(11), item(22)])
            checkpoint(folder / "queue.json", [item(11, "done"), item(22)])
            expand(folder, 2)
            self.assertEqual(process.call_args.args[3], 1)
