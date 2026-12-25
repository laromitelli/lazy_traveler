#!/usr/bin/env python3
"""Turn data/raw/operators/trenitalia_origins.json into data/curated/trenitalia.csv.

The CSV is the reviewed, hand-editable list of Trenitalia ids per capoluogo.
It is never overwritten: if it exists, the script only prints what differs.
Use --force to regenerate it from scratch.
"""
import csv
import json
import sys

from common import CURATED, OPS, RAW

from lazy_traveler.refdata.geonames import Cities
from lazy_traveler.refdata.origins import capoluoghi

FIELDS = ["istat", "city", "code", "name", "level", "verified", "probe_status", "probe_solutions", "probe_by_train", "note"]


def main():
    caps = {c.istat: c for c in capoluoghi(Cities(RAW), RAW)}
    raw = json.load(open(OPS / "trenitalia_origins.json"))
    rows = []
    for istat, v in sorted(raw.items(), key=lambda kv: caps[kv[0]].name_local):
        name = caps[istat].name_local
        if not v["picked"]:
            rows.append({"istat": istat, "city": name, "code": "", "name": "", "level": "", "verified": "0",
                         "probe_status": "", "probe_solutions": "", "probe_by_train": "",
                         "note": "no candidate found; candidates seen: " + "; ".join(v["candidates"][:5])})
        for p in v["picked"]:
            rows.append({"istat": istat, "city": name, "code": p["code"], "name": p["name"], "level": p["level"],
                         "verified": "1" if p["verified"] else "0", "probe_status": p["probe_status"],
                         "probe_solutions": p["probe_solutions"], "probe_by_train": p["probe_by_train"],
                         "note": "" if p["verified"] or not p["probe_solutions"] else "only buses (FrecciaLink) in the probe"})
    path = CURATED / "trenitalia.csv"
    if path.exists() and "--force" not in sys.argv:
        old = {(r["istat"], r["code"]) for r in csv.DictReader(open(path, encoding="utf-8"))}
        new = {(r["istat"], r["code"]) for r in rows}
        print(f"{path} exists; not overwritten. New: {len(new - old)}, gone: {len(old - new)}")
        return
    CURATED.mkdir(exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)
    ok = len({r["istat"] for r in rows if r["verified"] == "1"})
    print(f"wrote {path}: {len(rows)} rows, {ok} of {len(caps)} capoluoghi with a verified id")


if __name__ == "__main__":
    main()
