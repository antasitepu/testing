"""Build config/macro-events.json: scheduled NFP, CPI and FOMC events for vol-v3.

Spec: docs/superpowers/specs/2026-11-08-event-aware-range-forecast-design.md

Sources are public domain; cite them.
- BLS ("The Employment Situation", "Consumer Price Index"). BLS forbids automated
  retrieval outside its usage policy, so its pages are read only from files the
  user saved in a browser, under research/data/macro/bls/.
- Federal Reserve Board FOMC calendars. The Board's site allows reuse; its pages
  are fetched once with a plain user agent and cached under research/data/macro/fed/.

NFP and CPI are points at 08:30 New York time. An FOMC statement is the interval
12:30-14:15 New York time on the last day of a scheduled meeting. Unscheduled
or cancelled meetings, conference calls and notation votes are not events.

Usage: python3 -m scripts.research.build_macro_events [--bls-dir DIR] [--fed-dir DIR] [--out PATH]
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.request
from collections import Counter
from datetime import date, datetime, time as clock
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.research.summarize_baseline import ROOT

NEW_YORK = ZoneInfo("America/New_York")
FIRST_YEAR = 2009
FED = "https://www.federalreserve.gov/monetarypolicy/"
FED_CURRENT = FED + "fomccalendars.htm"
FED_HISTORICAL = FED + "fomchistorical{year}.htm"
BLS_FILES = {
    "NFP": ("empsit-archive.htm", "empsit-schedule.htm"),
    "CPI": ("cpi-archive.htm", "cpi-schedule.htm"),
}
BLS_PAGES = {
    "empsit-archive.htm": "https://www.bls.gov/bls/news-release/empsit.htm",
    "empsit-schedule.htm": "https://www.bls.gov/schedule/news_release/empsit.htm",
    "cpi-archive.htm": "https://www.bls.gov/bls/news-release/cpi.htm",
    "cpi-schedule.htm": "https://www.bls.gov/schedule/news_release/cpi.htm",
}
BLS_STEMS = {"NFP": "empsit", "CPI": "cpi"}
EXPECTED = {"NFP": 12, "CPI": 12, "FOMC": 8}
# Years that differ from 12/12/8, with the reason from the source pages.
EXCEPTIONS = {
    "2020": "FOMC 7: the March 17-18 meeting was cancelled (Board's 2020 calendar); the "
    "unscheduled March 2 and March 15 meetings were not known in advance and are not events.",
    "2025": "NFP 11 and CPI 11: the October 2025 Employment Situation was not published and the "
    "October 2025 CPI was cancelled because of the 2025 lapse in appropriations (BLS archive "
    "and 2025 revised release dates); the September 2025 reports came out on Oct 24 (CPI) and "
    "Nov 20 (NFP).",
}
MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ],
        start=1,
    )
    for name in names
}


class MissingSource(RuntimeError):
    """A source page is not available locally."""


def text_of(markup: str) -> str:
    markup = re.sub(r"<script.*?</script>|<style.*?</style>", " ", markup, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


# --- Federal Reserve Board -------------------------------------------------------


def statement_day(year: int, months: str, days: str) -> date | None:
    """Last day of a scheduled meeting from a calendar cell, or None when the cell
    is not a scheduled meeting (notation vote, unscheduled, conference call)."""
    if re.search(r"notation|unscheduled|conference|cancel", days, flags=re.I):
        return None
    month_names = [part.strip().lower() for part in re.split(r"/", months)]
    numbers = [int(value) for value in re.findall(r"\d+", days)]
    if not numbers or month_names[-1] not in MONTHS:
        return None
    return date(year, MONTHS[month_names[-1]], numbers[-1])


def parse_fed_current(markup: str) -> dict[int, list[date]]:
    """Scheduled statement days per year from fomccalendars.htm."""
    years: dict[int, list[date]] = {}
    sections = re.split(r"(\d{4}) FOMC Meetings", markup)
    for index in range(1, len(sections) - 1, 2):
        year = int(sections[index])
        cells = re.findall(
            r"fomc-meeting__month[^>]*>(.*?)</div>.*?fomc-meeting__date[^>]*>(.*?)</div>",
            sections[index + 1],
            flags=re.S,
        )
        days = [statement_day(year, text_of(month), text_of(day)) for month, day in cells]
        years[year] = sorted(day for day in days if day)
    return years


def parse_fed_historical(markup: str, year: int) -> list[date]:
    """Scheduled statement days from fomchistoricalYYYY.htm meeting headings,
    for example "January 27-28 Meeting - 2015" or "April 30-May 1 Meeting - 2013"."""
    statements = []
    for heading in re.findall(r"<h5[^>]*>(.*?)</h5>", markup, flags=re.S):
        heading = text_of(heading)
        match = re.fullmatch(rf"(.+?) Meeting - {year}", heading)
        if not match or re.search(r"unscheduled|conference|notation|cancel", heading, flags=re.I):
            continue
        parts = re.findall(r"([A-Za-z]+)\s+(\d+)|(?<=-)(\d+)", match.group(1))
        month, day = None, None
        for name, number, trailing in parts:
            if name and name.lower() in MONTHS:
                month, day = MONTHS[name.lower()], int(number)
            elif trailing:
                day = int(trailing)
        if month and day:
            statements.append(date(year, month, day))
    return sorted(statements)


def fetch_cached(url: str, cache: Path) -> str:
    path = cache / url.rsplit("/", 1)[-1]
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(url, headers={"User-Agent": "gold-monitoring research"})
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (fixed https URL)
            path.write_bytes(response.read())
        time.sleep(1)
    return path.read_text(encoding="utf-8", errors="replace")


def fomc_statements(cache: Path, last_year: int) -> dict[int, list[date]]:
    years = parse_fed_current(fetch_cached(FED_CURRENT, cache))
    for year in range(FIRST_YEAR, min(years) if years else last_year + 1):
        years[year] = parse_fed_historical(
            fetch_cached(FED_HISTORICAL.format(year=year), cache), year
        )
    return dict(sorted(years.items()))


# --- BLS ---------------------------------------------------------------------------


def parse_bls_archive(markup: str, stem: str) -> list[date]:
    """Release dates encoded in archived release links, e.g. empsit_01082021.htm.
    HTML comments are dropped first: BLS keeps placeholder links for releases that
    have not happened yet inside them; future dates come from the schedule page."""
    markup = re.sub(r"<!--.*?-->", " ", markup, flags=re.S)
    found = {
        datetime.strptime(stamp, "%m%d%Y").date()
        for stamp in re.findall(rf"/{stem}_(\d{{8}})\.(?:htm|pdf)", markup)
    }
    return sorted(found)


def parse_bls_schedule(markup: str) -> list[date]:
    """Scheduled release dates such as "Nov. 06, 2026 08:30 AM"."""
    found = set()
    for month, day, year in re.findall(
        r"\b([A-Z][a-z]{2,8})\.?\s+(\d{1,2}),\s+(\d{4})\s+08:30\s*AM", text_of(markup)
    ):
        if month.lower() in MONTHS:
            found.add(date(int(year), MONTHS[month.lower()], int(day)))
    return sorted(found)


def bls_releases(directory: Path, kind: str) -> list[date]:
    archive, schedule = BLS_FILES[kind]
    missing = [name for name in (archive, schedule) if not (directory / name).exists()]
    if missing:
        raise MissingSource(
            "save these BLS pages from a browser (File > Save Page As, HTML only):\n"
            + "\n".join(f"  {BLS_PAGES[name]}  ->  {directory / name}" for name in missing)
        )
    dates = set(parse_bls_archive((directory / archive).read_text(errors="replace"), BLS_STEMS[kind]))
    dates |= set(parse_bls_schedule((directory / schedule).read_text(errors="replace")))
    return sorted(day for day in dates if day.year >= FIRST_YEAR)


# --- Output ------------------------------------------------------------------------


def stamp(day: date, at: clock) -> str:
    return datetime.combine(day, at, tzinfo=NEW_YORK).isoformat()


def build(bls_dir: Path, fed_dir: Path) -> dict:
    releases = {kind: bls_releases(bls_dir, kind) for kind in ("NFP", "CPI")}
    last_year = max(day.year for days in releases.values() for day in days)
    statements = fomc_statements(fed_dir, last_year)
    events = [
        {"type": kind, "start": stamp(day, clock(8, 30)), "end": stamp(day, clock(8, 30)), "source": "BLS"}
        for kind, days in releases.items()
        for day in days
    ]
    events += [
        {"type": "FOMC", "start": stamp(day, clock(12, 30)), "end": stamp(day, clock(14, 15)), "source": "FRB"}
        for days in statements.values()
        for day in days
    ]
    events.sort(key=lambda event: (event["start"], event["type"]))
    counts: dict[str, Counter] = {}
    for event in events:
        counts.setdefault(event["start"][:4], Counter())[event["type"]] += 1
    return {
        "version": "macro-events-v1",
        "spec": "docs/superpowers/specs/2026-11-08-event-aware-range-forecast-design.md",
        "sources": {
            "BLS": "U.S. Bureau of Labor Statistics, Employment Situation and Consumer Price Index "
            "release archives and schedules (public domain).",
            "FRB": "Board of Governors of the Federal Reserve System, FOMC meeting calendars "
            "(public domain).",
        },
        "times": "NFP and CPI 08:30 America/New_York; FOMC statement interval 12:30-14:15 "
        "America/New_York on the last day of a scheduled meeting",
        "counts": {year: dict(sorted(counter.items())) for year, counter in sorted(counts.items())},
        "exceptions": EXCEPTIONS,
        "events": events,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bls-dir", type=Path, default=ROOT / "research" / "data" / "macro" / "bls")
    parser.add_argument("--fed-dir", type=Path, default=ROOT / "research" / "data" / "macro" / "fed")
    parser.add_argument("--out", type=Path, default=ROOT / "config" / "macro-events.json")
    args = parser.parse_args(argv)
    try:
        calendar = build(args.bls_dir, args.fed_dir)
    except MissingSource as error:
        print(error, file=sys.stderr)
        return 2
    args.out.write_text(json.dumps(calendar, indent=1) + "\n", encoding="utf-8")
    unexplained = 0
    for year, counts in calendar["counts"].items():
        if counts == EXPECTED:
            flag = ""
        elif year in EXCEPTIONS:
            flag = f"   named: {EXCEPTIONS[year][:60]}..."
        else:
            flag, unexplained = "   <- differs from 12/12/8 with no named reason", unexplained + 1
        print(f"{year}  {counts}{flag}")
    if unexplained:
        print(f"{unexplained} year(s) differ without a named reason; not usable yet", file=sys.stderr)
        return 1
    print(f"wrote {args.out} ({len(calendar['events'])} events)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
