import unittest

from agent import watcher


class WatcherTest(unittest.TestCase):
    def test_diff_reports_new_changed_and_flags(self):
        before = ({"a": {"label": "A", "value": 1}}, {})
        after = ({"a": {"label": "A", "value": 2}, "b": {"label": "B", "value": 3}}, {"f": {"title": "New flag"}})
        d = watcher.diff(before, after)
        self.assertEqual(d["facts_new"], ["b"])
        self.assertEqual(d["facts_changed"][0]["after"], 2)
        self.assertEqual(d["flags_new"], [{"key": "f", "title": "New flag"}])

    def test_this_week_folder_is_found(self):
        self.assertTrue(watcher.week_dir().is_dir())
        self.assertTrue(watcher.snapshot_files())


if __name__ == "__main__":
    unittest.main()
