"""Merge hand codes from the logo change review page into the data.

Input: a CSV with columns ticker, source, event_month, validated, notes and,
optionally, coded_at, as the review page's "Copy codes as CSV" button gives it.

1. Merges the input into data/hand_codes.csv, the lasting record of hand codes
   (for a candidate coded twice, the later coded_at wins).
2. Writes the codes into the validated and notes columns of
   data/logo_change_events.csv. build_panel.py reads hand_codes.csv too, so the
   codes survive every rebuild.

validated: 1 real change, 0 false, 2 minor refresh, blank not coded (or unsure).

Usage: python import_validations.py codes.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

from common import DATA, read_csv, write_rows

CODES = DATA / "hand_codes.csv"
EVENTS = DATA / "logo_change_events.csv"
FIELDS = ["ticker", "source", "event_month", "validated", "notes", "coded_at"]
VALID = {"", "0", "1", "2"}


def key(r: dict) -> tuple:
    return (r["ticker"].strip(), r["source"].strip(), r["event_month"].strip())


def merge(new_rows: list[dict]) -> dict:
    codes = {key(r): r for r in read_csv(CODES)} if CODES.exists() else {}
    bad = 0
    for r in new_rows:
        r = {f: (r.get(f) or "").strip() for f in FIELDS}
        if r["validated"] not in VALID:
            bad += 1
            continue
        k = key(r)
        if k not in codes or r["coded_at"] >= codes[k].get("coded_at", ""):
            codes[k] = r
    if bad:
        print(f"skipped {bad} row(s) whose validated value is not 0, 1, 2 or blank")
    write_rows(CODES, sorted(codes.values(), key=key), FIELDS)
    return codes


def apply(codes: dict) -> None:
    events = read_csv(EVENTS)
    fields = list(events[0].keys()) if events else []
    seen = set()
    for e in events:
        c = codes.get(key(e))
        if c:
            e["validated"], e["notes"] = c["validated"], c["notes"]
            seen.add(key(e))
    write_rows(EVENTS, events, fields)
    missing = [k for k in codes if k not in seen]
    done = sum(1 for e in events if e.get("validated") in {"0", "1", "2"})
    print(f"{len(codes)} hand codes on record; {done} of {len(events)} candidates now coded")
    if missing:
        print(f"{len(missing)} code(s) match no current candidate, kept in hand_codes.csv: {missing[:5]}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    apply(merge(read_csv(Path(sys.argv[1]))))
