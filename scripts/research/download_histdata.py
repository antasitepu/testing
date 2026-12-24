"""Download HistData XAU/USD ASCII M1 files the way a browser does, politely.

Yearly files 2009-2025 and monthly 2026 files January-August only (later 2026
months overlap the sealed XAUUSDT test window and are refused). For each file:
GET its page, then POST the page's own download and status forms. One request
at a time, at least 5 seconds apart; a file already on disk is never fetched
again. Writes SHA256SUMS next to the files.

Usage: python3 -m scripts.research.download_histdata [--out research/data/histdata]
"""

from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import io
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://www.histdata.com"
PAGE = BASE + "/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/xauusd/{}"
USER_AGENT = "gold-monitoring-research/1.0"
PAUSE_SECONDS = 5.0
YEARS = range(2009, 2026)
LAST_2026_MONTH = 8  # 2026-09 onward overlaps the sealed XAUUSDT test window


class Forms(HTMLParser):
    """Collects the hidden inputs of the named forms."""

    def __init__(self, names: set[str]):
        super().__init__()
        self.names, self.current, self.forms = names, None, {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "form" and attributes.get("id") in self.names:
            self.current = attributes["id"]
            self.forms[self.current] = {"action": attributes.get("action"), "fields": {}}
        elif tag == "input" and self.current and attributes.get("name"):
            self.forms[self.current]["fields"][attributes["name"]] = attributes.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None


class Client:
    def __init__(self):
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        self.last = 0.0

    def request(self, url: str, data: dict | None = None, referer: str | None = None) -> bytes:
        wait = PAUSE_SECONDS - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        headers = {"User-Agent": USER_AGENT}
        if referer:
            headers["Referer"] = referer
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        request = urllib.request.Request(url, data=body, headers=headers)
        try:
            with self.opener.open(request, timeout=120) as response:
                return response.read()
        finally:
            self.last = time.monotonic()


def targets() -> list[tuple[str, str]]:
    """(page path, label) for every file this protocol allows."""
    items = [(str(year), str(year)) for year in YEARS]
    items += [(f"2026/{month}", f"2026{month:02d}") for month in range(1, LAST_2026_MONTH + 1)]
    return items


def fetch(client: Client, path: str, label: str, out: Path) -> None:
    archive = out / f"HISTDATA_COM_ASCII_XAUUSD_M1_{label}.zip"
    status = out / f"HISTDATA_COM_ASCII_XAUUSD_M1_{label}.status.txt"
    if archive.exists() and status.exists():
        print(f"{label}: already on disk")
        return
    page_url = PAGE.format(path)
    parser = Forms({"file_down", "file_status"})
    parser.feed(client.request(page_url).decode("utf-8", "replace"))
    for form in ("file_down", "file_status"):
        if form not in parser.forms:
            raise RuntimeError(f"{label}: form {form} not found on {page_url}")
    if not archive.exists():
        down = parser.forms["file_down"]
        payload = client.request(urllib.parse.urljoin(BASE, down["action"]), down["fields"], page_url)
        with zipfile.ZipFile(io.BytesIO(payload)) as bundle:  # raises if not a zip
            broken = bundle.testzip()
            if broken:
                raise RuntimeError(f"{label}: corrupt member {broken}")
        archive.write_bytes(payload)
    if not status.exists():
        check = parser.forms["file_status"]
        status.write_bytes(
            client.request(urllib.parse.urljoin(BASE, check["action"]), check["fields"], page_url)
        )
    print(f"{label}: {archive.stat().st_size} bytes")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("research/data/histdata"))
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    client = Client()
    for path, label in targets():
        fetch(client, path, label, args.out)
    sums = [
        f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}"
        for file in sorted(args.out.glob("HISTDATA_COM_ASCII_XAUUSD_M1_*"))
    ]
    (args.out / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    print(f"{len(sums)} files listed in SHA256SUMS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
