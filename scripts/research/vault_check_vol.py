"""Apply the vol-v2 vault rules once: live model, band coverage and refit candidate.

Spec: docs/superpowers/specs/2026-11-08-range-forecast-vault-check-and-band-design.md
  Part 1  live model passes at R = 1 - MSE / MSE_ATR >= 0.10 and one-sided
          Diebold-Mariano p <= 0.05 (daily means, Newey-West lag 10 days)
  Part 2  coverage of [yhat + q10, yhat + q90] within 0.75..0.85
  Part 3  refit adopted only if it passes Part 1 and has a lower vault MSE than
          the live model; its band (leave-one-month-out quantiles) must pass Part 2
  Part 4  vol-v3 (event-aware-range-forecast spec): the frozen pre-vault candidate
          passes at R_E >= 0.10 on event horizons and R_N >= -0.01 on the rest
          against its seasonal baseline; few events, so no significance test

Refuses, without printing any vault statistic, when the vault holds fewer than 60
trading days, when the band or refit was not recorded first, or when a vault check
already exists. Records one vol-vault event with every number and the log hash.

Usage: python3 -m scripts.research.vault_check_vol LOG [--ledger PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.research.summarize_baseline import DEFAULT_LEDGER, read_text
from scripts.research.summarize_edge import append_events, read_ledger
from scripts.research.summarize_volatility import MIN_REDUCTION, newey_west_t, one_sided_p

MIN_TRADING_DAYS = 60
MIN_EVENT_REDUCTION = 0.10
MAX_OTHER_HARM = -0.01
ALPHA = 0.05
COVERAGE = (0.75, 0.85)
DAY_MS = 86_400_000
NEW_YORK = ZoneInfo("America/New_York")


class Refused(ValueError):
    """The vault check may not run yet, or ran already."""


def read_vault(log: Path) -> tuple[dict[str, dict], str | None]:
    models, dataset = {}, None
    for text in read_text(log).splitlines():
        if text.startswith("VOL_VAULT_EVENTS,"):
            line = json.loads(text.split(",", 1)[1])
            if line["symbol"] != "XAUUSDT" or line["timeframe"] != "15m":
                raise Refused(f"{log.name}: the vault check is for XAUUSDT 15m only")
            models["events"] = line
        elif text.startswith("VOL_VAULT,"):
            line = json.loads(text.split(",", 1)[1])
            if line["symbol"] != "XAUUSDT" or line["timeframe"] != "15m":
                raise Refused(f"{log.name}: the vault check is for XAUUSDT 15m only")
            models[line["model"]] = line
        elif text.startswith("DATASET,XAUUSDT,15m,"):
            dataset = text
    if set(models) != {"live", "refit", "events"}:
        raise Refused(f"{log.name} lacks a live, refit or events vault line")
    return models, dataset


def daily_differentials(scores: dict) -> list[float]:
    days: dict[int, list[float]] = {}
    for time, residual, baseline in zip(
        scores["openTimes"], scores["residuals"], scores["baselineResiduals"]
    ):
        days.setdefault(time // DAY_MS, []).append(baseline**2 - residual**2)
    return [sum(values) / len(values) for _, values in sorted(days.items())]


def point_check(scores: dict) -> dict:
    count = len(scores["residuals"])
    mse = sum(value**2 for value in scores["residuals"]) / count
    mse_baseline = sum(value**2 for value in scores["baselineResiduals"]) / count
    differentials = daily_differentials(scores)
    t = newey_west_t(differentials)
    p = None if t is None else one_sided_p(t)
    reduction = 1 - mse / mse_baseline
    return {
        "origins": count,
        "days": len(differentials),
        "mse": mse,
        "mseBaseline": mse_baseline,
        "reduction": reduction,
        "p": p,
        "passed": p is not None and reduction >= MIN_REDUCTION and p <= ALPHA,
    }


def coverage(scores: dict, q10: float, q90: float) -> dict:
    residuals = scores["residuals"]
    below = sum(value < q10 for value in residuals) / len(residuals)
    above = sum(value > q90 for value in residuals) / len(residuals)
    inside = 1 - below - above
    by_hour: dict[int, list[bool]] = {}
    for time, value in zip(scores["openTimes"], residuals):
        hour = datetime.fromtimestamp(time / 1000, tz=timezone.utc).astimezone(NEW_YORK).hour
        by_hour.setdefault(hour, []).append(q10 <= value <= q90)
    return {
        "q10": q10,
        "q90": q90,
        "coverage": inside,
        "below": below,
        "above": above,
        "coverageByNewYorkHour": {
            str(hour): sum(flags) / len(flags) for hour, flags in sorted(by_hour.items())
        },
        "passed": COVERAGE[0] <= inside <= COVERAGE[1],
    }


def events_check(scores: dict) -> dict:
    def mse(values: list[float]) -> float | None:
        return sum(value**2 for value in values) / len(values) if values else None

    flags = scores["eventHorizon"]
    split = {
        name: (
            [r for r, flag in zip(scores["residuals"], flags) if flag == wanted],
            [b for b, flag in zip(scores["baselineResiduals"], flags) if flag == wanted],
        )
        for name, wanted in (("event", True), ("other", False))
    }
    result = {}
    for name, (candidate, baseline) in split.items():
        result[f"origins_{name}"] = len(candidate)
        result[f"reduction_{name}"] = (
            None if not baseline else 1 - mse(candidate) / mse(baseline)
        )
    result["passed"] = (
        result["reduction_event"] is not None
        and result["reduction_other"] is not None
        and result["reduction_event"] >= MIN_EVENT_REDUCTION
        and result["reduction_other"] >= MAX_OTHER_HARM
    )
    return result


def check(log: Path, ledger: Path) -> dict:
    events = read_ledger(ledger)
    if any(event.get("event") == "vol-vault" for event in events):
        raise Refused("the vault check already ran; a second run needs a new pre-registration")
    bands = {
        event["fit"]: event for event in events if event.get("event") == "vol-band-quantiles"
    }
    if set(bands) != {"train", "refit-leave-one-month-out"} or not any(
        event.get("event") == "vol-refit" for event in events
    ):
        raise Refused("record the band quantiles and the refit (record_vol_band) first")
    if not any(event.get("event") == "vol-v3-fit" for event in events):
        raise Refused("freeze the vol-v3 fit (record_vol_events_fit) first")
    models, dataset = read_vault(log)
    days = {line["tradingDays"] for line in models.values()}
    if len(days) != 1 or min(days) < MIN_TRADING_DAYS:
        raise Refused(f"the vault holds {min(days)} trading days; the rule needs {MIN_TRADING_DAYS}")

    live = point_check(models["live"])
    live_band = coverage(models["live"], bands["train"]["q10"], bands["train"]["q90"])
    refit = point_check(models["refit"])
    lomo = bands["refit-leave-one-month-out"]
    refit_band = coverage(models["refit"], lomo["q10"], lomo["q90"])
    adopt_refit = refit["passed"] and refit["mse"] < live["mse"]
    with_events = events_check(models["events"])
    event = {
        "event": "vol-vault",
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "symbol": "XAUUSDT",
        "timeframe": "15m",
        "tradingDays": min(days),
        "cutoff": models["live"]["cutoff"],
        "dataset": dataset,
        "log": log.name,
        "logSha256": hashlib.sha256(log.read_bytes()).hexdigest(),
        "live": live,
        "liveBand": live_band,
        "refit": refit,
        "refitBand": refit_band,
        "adoptRefit": adopt_refit,
        "events": with_events,
    }
    append_events(ledger, [event])
    return event


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    args = parser.parse_args(argv)
    try:
        event = check(args.log, args.ledger)
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    verdict = lambda passed: "PASS" if passed else "FAIL"  # noqa: E731
    print(f"vault: {event['tradingDays']} trading days to {event['cutoff']}")
    for name in ("live", "refit"):
        result = event[name]
        print(
            f"  {name:<5} R {result['reduction']:+.3f}  p {result['p']}  "
            f"({result['origins']} origins, {result['days']} days)  {verdict(result['passed'])}"
        )
        band = event[f"{name}Band"]
        print(
            f"        band coverage {band['coverage']:.3f} (below {band['below']:.3f}, "
            f"above {band['above']:.3f})  {verdict(band['passed'])}"
        )
    print(f"  adopt refit: {'yes' if event['adoptRefit'] else 'no'}")
    result = event["events"]
    print(
        f"  vol-v3 R_E {result['reduction_event']:+.3f} ({result['origins_event']} event origins)  "
        f"R_N {result['reduction_other']:+.3f}  {verdict(result['passed'])}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
