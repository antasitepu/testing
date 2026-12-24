import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.research import build_macro_events as macro

CURRENT = """
<h4>2024 FOMC Meetings</h4>
<div class="fomc-meeting__month"><strong>January</strong></div><div class="fomc-meeting__date">30-31</div>
<div class="fomc-meeting__month"><strong>Apr/May</strong></div><div class="fomc-meeting__date">30-1</div>
<div class="fomc-meeting__month"><strong>June</strong></div><div class="fomc-meeting__date">11-12*</div>
<div class="fomc-meeting__month"><strong>August</strong></div><div class="fomc-meeting__date">22 (notation vote)</div>
<h4>2027 FOMC Meetings</h4>
<div class="fomc-meeting__month"><strong>December</strong></div><div class="fomc-meeting__date">7-8*</div>
"""

HISTORICAL_2020 = """
<h5>January 28-29 Meeting - 2020</h5>
<h5>March 2 (unscheduled) Meeting - 2020</h5>
<h5>March 15 (unscheduled) Meeting - 2020</h5>
<h5>March 17-18 (cancelled) Meeting - 2020</h5>
<h5>March 19 (notation vote) - 2020</h5>
<h5>April 28-29 Meeting - 2020</h5>
"""

HISTORICAL_2013 = "<h5>April 30-May 1 Meeting - 2013</h5><h5>October 16 Conference Call - 2013</h5>"


class FederalReserveTest(unittest.TestCase):
    def test_current_calendar_takes_the_last_day_of_scheduled_meetings(self):
        years = macro.parse_fed_current(CURRENT)
        self.assertEqual(years[2024], [date(2024, 1, 31), date(2024, 5, 1), date(2024, 6, 12)])
        self.assertEqual(years[2027], [date(2027, 12, 8)])

    def test_historical_pages_skip_unscheduled_cancelled_and_votes(self):
        self.assertEqual(
            macro.parse_fed_historical(HISTORICAL_2020, 2020),
            [date(2020, 1, 29), date(2020, 4, 29)],
        )
        self.assertEqual(macro.parse_fed_historical(HISTORICAL_2013, 2013), [date(2013, 5, 1)])


class BureauOfLaborStatisticsTest(unittest.TestCase):
    def test_archive_links_carry_the_release_date(self):
        markup = (
            '<a href="/news.release/archives/empsit_01082021.htm">Dec 2020</a>'
            '<a href="/news.release/archives/empsit_01082021.pdf">PDF</a>'
            '<a href="/news.release/archives/cpi_01132021.htm">CPI</a>'
        )
        self.assertEqual(macro.parse_bls_archive(markup, "empsit"), [date(2021, 1, 8)])
        # Placeholders for future releases sit inside HTML comments and are ignored.
        placeholder = markup + '<!-- <a href="/news.release/archives/empsit_12042026.pdf">PDF</a> -->'
        self.assertEqual(macro.parse_bls_archive(placeholder, "empsit"), [date(2021, 1, 8)])
        self.assertEqual(macro.parse_bls_archive(markup, "cpi"), [date(2021, 1, 13)])

    def test_schedule_lists_release_days_at_0830(self):
        markup = "<td>Nov. 06, 2026</td><td>08:30 AM</td><td>Dec. 04, 2026 08:30 AM</td><td>Jan. 08, 2027 10:00 AM</td>"
        self.assertEqual(
            macro.parse_bls_schedule(markup), [date(2026, 11, 6), date(2026, 12, 4)]
        )

    def test_missing_bls_pages_name_the_urls_to_save(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(macro.MissingSource) as raised:
                macro.bls_releases(Path(directory), "NFP")
        self.assertIn("https://www.bls.gov/bls/news-release/empsit.htm", str(raised.exception))


class OutputTest(unittest.TestCase):
    def test_times_carry_new_york_offsets_across_daylight_saving(self):
        self.assertEqual(macro.stamp(date(2026, 1, 9), macro.clock(8, 30)), "2026-01-09T08:30:00-05:00")
        self.assertEqual(macro.stamp(date(2026, 7, 2), macro.clock(8, 30)), "2026-07-02T08:30:00-04:00")


if __name__ == "__main__":
    unittest.main()
