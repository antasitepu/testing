import unittest
from datetime import datetime, timezone

from scripts.research import check_macro_calendar as check
from scripts.research import fetch_bls_pages as fetch


def calendar(*events):
    return {"events": [{"type": kind, "start": start, "end": start} for kind, start in events]}


class CheckCalendarTest(unittest.TestCase):
    def test_lists_added_and_removed_events_and_marks_upcoming_ones(self):
        now = datetime(2026, 11, 8, tzinfo=timezone.utc)
        shipped = calendar(("NFP", "2026-12-04T08:30:00-05:00"), ("CPI", "2027-06-10T08:30:00-04:00"))
        fresh = calendar(("NFP", "2026-12-11T08:30:00-05:00"), ("CPI", "2027-06-10T08:30:00-04:00"))
        lines = check.differences(shipped, fresh, now)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("added    NFP   2026-12-11"))
        self.assertTrue(lines[1].startswith("removed  NFP   2026-12-04"))
        self.assertTrue(all("within 120 days" in line for line in lines))
        self.assertEqual(check.differences(shipped, shipped, now), [])

    def test_far_changes_are_listed_without_the_upcoming_mark(self):
        now = datetime(2026, 11, 8, tzinfo=timezone.utc)
        lines = check.differences(calendar(), calendar(("FOMC", "2027-12-08T12:30:00-05:00")), now)
        self.assertEqual(len(lines), 1)
        self.assertNotIn("within 120 days", lines[0])


class FetchBlsPagesTest(unittest.TestCase):
    def test_the_contact_goes_only_into_the_user_agent(self):
        self.assertEqual(fetch.user_agent("owner@example.org"), "gold-monitoring research (owner@example.org)")

    def test_refuses_without_a_contact(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"BLS_CONTACT": ""}):
            self.assertEqual(fetch.main(["--out", "/nonexistent-not-used"]), 2)


if __name__ == "__main__":
    unittest.main()
