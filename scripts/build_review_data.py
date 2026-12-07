"""Build the data files for the logo-change review page.

Writes, under the output folder (default ../review_build):
  events.json   one record per candidate change in data/logo_change_events.csv
  firms.json    each firm's yearly logo picks as runs, plus its live logo
  img/cNN.json  logo thumbnails as WebP data URIs, grouped by firm

Usage: python build_review_data.py [--out DIR]
"""
from __future__ import annotations

import argparse
import base64
import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from common import CONFIG, DATA, ROOT, read_csv
from features import to_image

MAX_W, MAX_H = 360, 140
FIRMS_PER_CHUNK = 12


def thumb(path: str) -> str | None:
    p = ROOT / path
    if not p.exists():
        return None
    img = to_image(p.read_bytes(), url=path, size=MAX_W * 2)
    if img is None:
        return None
    box = img.getbbox()  # drop fully transparent margins
    if box:
        img = img.crop(box)
    img.thumbnail((MAX_W, MAX_H), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=82, method=6)
    return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()


def homepage_for(ticker: str, year: int, firms: dict, history: dict) -> str:
    for r in history.get(ticker, []):
        lo = int(r["from_year"] or 0)
        hi = int(r["to_year"] or 9999)
        if lo <= year <= hi:
            return r["homepage"]
    return firms[ticker]["homepage"]


def num(x, nd=None):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if nd is not None else v


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "img").mkdir(exist_ok=True)
    firms = {r["ticker"]: r for r in read_csv(CONFIG / "firms.csv")}
    history: dict[str, list] = {}
    for r in read_csv(CONFIG / "homepage_history.csv"):
        history.setdefault(r["ticker"], []).append(r)
    events = read_csv(DATA / "logo_change_events.csv")
    changes = {(r["ticker"], r["old_image"], r["new_image"]): r for r in read_csv(DATA / "wayback_changes.csv")}

    tickers = sorted({e["ticker"] for e in events})
    chunk_of = {t: i // FIRMS_PER_CHUNK for i, t in enumerate(tickers)}

    # yearly confident picks per firm, as runs of the same image
    yearly: dict[str, list] = {}
    for r in read_csv(DATA / "wayback_observations.csv"):
        if r["obs_type"] == "yearly" and r.get("strong") == "1" and r.get("image_path"):
            yearly.setdefault(r["ticker"], []).append((int(r["capture_ts"][:4]), r["image_path"], r["capture_ts"]))
    live = {}
    for r in read_csv(DATA / "live_observations.csv"):
        if r.get("image_path"):
            live[r["ticker"]] = r["image_path"]  # last snapshot wins

    paths: dict[str, int] = {}

    def pid(p: str | None) -> int | None:
        if not p:
            return None
        if p not in paths:
            paths[p] = len(paths)
        return paths[p]

    firm_out = {}
    for t in tickers:
        runs = []
        for y, p, ts in sorted(yearly.get(t, [])):
            i = pid(p)
            if runs and runs[-1][2] == i:
                runs[-1][1] = y
            else:
                runs.append([y, y, i, ts])
        firm_out[t] = {"co": firms.get(t, {}).get("company", t), "sector": firms.get(t, {}).get("gics_sector", ""),
                       "runs": runs, "live": pid(live.get(t)), "c": chunk_of[t]}

    ev_out = []
    for e in events:
        t = e["ticker"]
        ch = changes.get((t, e["old_image"], e["new_image"]), {})
        old_ts, new_ts = ch.get("last_old_ts", ""), ch.get("first_new_ts", "")
        if e["source"] == "live":  # monthly snapshots: link to the archive's capture nearest each snapshot date
            old_ts, new_ts = e["date_lower"].replace("-", ""), e["date_upper"].replace("-", "")
        ev_out.append({
            "k": f"{t}|{e['source']}|{e['event_month']}", "t": t, "src": e["source"], "ty": e["change_type"],
            "lo": e["date_lower"], "up": e["date_upper"], "mo": e["event_month"], "mu": num(e["months_uncertain"], 1),
            "ph": num(e["phash_dist"], 0), "cd": num(e["color_dist"], 2),
            "oh": e["old_dominant_hue"], "nh": e["new_dominant_hue"],
            "oi": pid(e["old_image"]), "ni": pid(e["new_image"]),
            "ory": ch.get("old_run_years", ""), "nry": ch.get("new_run_years", ""),
            "ots": old_ts, "nts": new_ts,
            "ohp": homepage_for(t, int(old_ts[:4]), firms, history) if old_ts else firms[t]["homepage"],
            "nhp": homepage_for(t, int(new_ts[:4]), firms, history) if new_ts else firms[t]["homepage"],
            "us": num(e.get("uspto_filing_lead_months"), 1), "sn": e.get("uspto_serial_no") or "",
            "itu": e.get("uspto_intent_to_use") or "", "v": e.get("validated", ""), "n": e.get("notes", ""),
        })

    # thumbnails, grouped by the chunk of the firm folder they sit in
    by_path = list(paths.items())
    with ThreadPoolExecutor(8) as pool:
        uris = list(pool.map(lambda kv: thumb(kv[0]), by_path))
    chunks: dict[int, dict] = {}
    missing = 0
    for (p, i), u in zip(by_path, uris):
        t = p.split("/")[3] if p.count("/") >= 3 else ""
        c = chunk_of.get(t, 0)
        if u is None:
            missing += 1
            continue
        chunks.setdefault(c, {})[str(i)] = u
    for c, d in chunks.items():
        (out / "img" / f"c{c:02d}.json").write_text(json.dumps(d, separators=(",", ":")))
    with open(out / "events.json", "w") as f:
        f.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in ev_out) + "\n]\n")
    (out / "firms.json").write_text(json.dumps(firm_out, separators=(",", ":")))
    size = sum(p.stat().st_size for p in (out / "img").glob("*.json"))
    print(f"{len(ev_out)} events, {len(firm_out)} firms, {len(paths)} images ({missing} unreadable), "
          f"{len(chunks)} image files, {size / 1e6:.1f} MB")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT.parent / "review_build"))
    main(Path(ap.parse_args().out))
