"""Fetch the four BLS pages the macro calendar needs, as BLS terms ask of robots.

BLS blocks robots that carry no way to contact their owner, so the contact is read
from the BLS_CONTACT environment variable and only sent to bls.gov in the
User-Agent; it is never written to the repository. Run only with the owner's
approval for that run. Four requests, three seconds apart.

Usage: BLS_CONTACT=<owner contact> python3 -m scripts.research.fetch_bls_pages [--out DIR]
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from scripts.research.build_macro_events import BLS_PAGES
from scripts.research.summarize_baseline import ROOT


def user_agent(contact: str) -> str:
    return f"gold-monitoring research ({contact})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "research" / "data" / "macro" / "bls")
    args = parser.parse_args(argv)
    contact = os.environ.get("BLS_CONTACT", "").strip()
    if not contact:
        print("refused: set BLS_CONTACT to the owner's contact (BLS terms for robots)", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    failures = 0
    for index, (name, url) in enumerate(BLS_PAGES.items()):
        if index:
            time.sleep(3)
        request = urllib.request.Request(url, headers={"User-Agent": user_agent(contact)})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (fixed bls.gov URL)
                body = response.read()
        except urllib.error.HTTPError as error:
            print(f"{error.code} {url}", file=sys.stderr)
            failures += 1
            continue
        (args.out / name).write_bytes(body)
        print(f"200 {len(body)} {name}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
