#!/usr/bin/env python3
"""
geocode_temples.py

Fills the lat / lon / precision columns of data/temples-under-masjids.csv
using OpenStreetMap's Nominatim geocoder. Uses only the Python standard
library, so there is nothing to install.

For every distinct place (town + district + state) the script tries, in order:

    1. town, district, state        -> precision "town"
    2. town, state                  -> precision "town"
    3. district, state              -> precision "district"

A result is accepted only if it is a populated place or administrative area
AND Nominatim reports the same state as the CSV (or the right country, for
Bangladesh) AND the point lies inside a rough bounding box for that country.
Anything else is left blank and written to data/temples-geocode-review.csv,
together with the best candidate that was rejected, so you can fix it by hand.

Progress is cached in data/temples-geocode-cache.json, so the script can be
stopped and re-run: it only looks up places it has not resolved yet.

Usage
    python3 scripts/geocode_temples.py                 # whole file (about 20-30 minutes)
    python3 scripts/geocode_temples.py --limit 20      # quick trial on 20 places
    python3 scripts/geocode_temples.py --retry-failed  # try the places that failed last time again
    python3 scripts/geocode_temples.py --force         # redo everything, even rows that already have coordinates

Nominatim's usage policy allows at most one request per second, so the script
waits 1.1 s between live requests. Cached lookups are instant.
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "hindugenocide.com-temple-map/1.0 (+https://hindugenocide.com)"

BBOX = {  # (min_lat, max_lat, min_lon, max_lon) - generous, only catches wild misses
    "India": (6.0, 37.5, 68.0, 98.0),
    "Bangladesh": (20.5, 26.8, 88.0, 92.8),
}
COUNTRY_CODE = {"India": "in", "Bangladesh": "bd"}

# Nominatim state names that differ from the names used in the CSV.
STATE_ALIASES = {
    "nct of delhi": "delhi",
    "national capital territory of delhi": "delhi",
    "dadra and nagar haveli and daman and diu": "daman and diu",
    "dadra and nagar haveli": "daman and diu",
    "orissa": "odisha",
    "jammu & kashmir": "jammu and kashmir",
}
ACCEPTED_CATEGORIES = {"place", "boundary"}


def norm_state(s):
    s = (s or "").strip().lower()
    return STATE_ALIASES.get(s, s)


# --------------------------------------------------------------------------
# Talking to Nominatim
# --------------------------------------------------------------------------
class GeocodeError(Exception):
    pass


def fetch(base_url, query, country_code, retries=3):
    params = urllib.parse.urlencode({
        "q": query,
        "format": "jsonv2",
        "addressdetails": 1,
        "limit": 5,
        "countrycodes": country_code,
        "accept-language": "en",
    })
    req = urllib.request.Request(f"{base_url}?{params}", headers={"User-Agent": USER_AGENT})
    delay = 5
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            transient = e.code in (429, 500, 502, 503, 504)
            if not transient or attempt == retries:
                raise GeocodeError(f"HTTP {e.code} for {query!r}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            if attempt == retries:
                raise GeocodeError(f"{type(e).__name__} for {query!r}")
        time.sleep(delay)
        delay *= 3
    raise GeocodeError(f"gave up on {query!r}")


def judge(candidates, expected_state, country):
    """Return (accepted_candidate_or_None, reason_for_rejecting_best_candidate)."""
    reason = "no results"
    lat0, lat1, lon0, lon1 = BBOX[country]
    for c in candidates:
        addr = c.get("address", {})
        try:
            lat, lon = float(c["lat"]), float(c["lon"])
        except (KeyError, ValueError):
            continue
        if c.get("category") not in ACCEPTED_CATEGORIES:
            reason = f"not a populated place ({c.get('category')}/{c.get('type')})"
            continue
        if addr.get("country_code", "").lower() != COUNTRY_CODE[country]:
            reason = f"wrong country ({addr.get('country_code')})"
            continue
        if not (lat0 <= lat <= lat1 and lon0 <= lon <= lon1):
            reason = "outside country bounding box"
            continue
        if country == "India" and norm_state(addr.get("state")) != norm_state(expected_state):
            reason = f"state mismatch (got {addr.get('state')!r}, expected {expected_state!r})"
            continue
        return c, None
    return None, reason


def lookup_place(base_url, town, district, state, country, sleep_s, last_call):
    """Try the strategies in order. Returns (result_dict, last_call_time)."""
    region = state if country == "India" else country
    strategies = []
    if town:
        if district:
            strategies.append((f"{town}, {district}, {region}", "town"))
        strategies.append((f"{town}, {region}", "town"))
    if district:
        strategies.append((f"{district}, {region}", "district"))
    if not strategies:
        return {"failed": "no town or district given"}, last_call

    notes = []
    for query, precision in strategies:
        wait = sleep_s - (time.time() - last_call)
        if wait > 0:
            time.sleep(wait)
        candidates = fetch(base_url, query, COUNTRY_CODE[country])
        last_call = time.time()
        hit, why = judge(candidates, state, country)
        if hit:
            return {
                "lat": round(float(hit["lat"]), 5),
                "lon": round(float(hit["lon"]), 5),
                "precision": precision,
                "matched": hit.get("display_name", ""),
                "query": query,
            }, last_call
        best = candidates[0].get("display_name", "") if candidates else ""
        notes.append(f"{query!r}: {why}" + (f" -> {best}" if best else ""))
    return {"failed": " | ".join(notes)}, last_call


# --------------------------------------------------------------------------
# CSV / cache helpers
# --------------------------------------------------------------------------
def place_key(row):
    return "|".join([row["town"], row["district"], row["state"], row["country"]])


def load_json(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", default="data/temples-under-masjids.csv")
    ap.add_argument("--cache", default="data/temples-geocode-cache.json")
    ap.add_argument("--review", default="data/temples-geocode-review.csv")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ap.add_argument("--sleep", type=float, default=1.1, help="seconds between live requests")
    ap.add_argument("--limit", type=int, default=0, help="only look up this many new places (trial run)")
    ap.add_argument("--retry-failed", action="store_true", help="look up again the places that failed on an earlier run")
    ap.add_argument("--force", action="store_true", help="redo everything and overwrite coordinates that are already filled in")
    args = ap.parse_args()

    with open(args.csv, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fields = list(reader.fieldnames)
        rows = list(reader)
    for col in ("lat", "lon", "precision"):
        if col not in fields:
            fields.append(col)
            for r in rows:
                r[col] = ""

    cache = load_json(args.cache)

    todo = {}  # place_key -> sample row, for rows that still need coordinates
    for r in rows:
        if r["lat"] and r["lon"] and not args.force:
            continue
        todo.setdefault(place_key(r), r)
    pending = [k for k in todo
               if k not in cache or args.force or (args.retry_failed and "failed" in cache[k])]
    if args.limit:
        pending = pending[: args.limit]
    print(f"{len(rows)} rows | {len(todo)} distinct places need coordinates | "
          f"{len(pending)} to look up now | {len(todo) - len(pending)} answered from cache/limit")

    last_call = 0.0
    try:
        for i, k in enumerate(pending, 1):
            r = todo[k]
            result, last_call = lookup_place(args.base_url, r["town"], r["district"], r["state"],
                                             r["country"] or "India", args.sleep, last_call)
            cache[k] = result
            status = f"{result['precision']:8} {result['lat']},{result['lon']}" if "lat" in result else "FAILED"
            print(f"[{i}/{len(pending)}] {k.replace('|', ' / ')}  ->  {status}", flush=True)
            if i % 20 == 0:
                save_json(args.cache, cache)
    except GeocodeError as e:
        print(f"\nStopped early: {e}\nProgress is saved; run the script again to continue.", file=sys.stderr)
        save_json(args.cache, cache)
        write_outputs(args, fields, rows, cache)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. Saving progress.", file=sys.stderr)
        save_json(args.cache, cache)
        write_outputs(args, fields, rows, cache)
        return 1

    save_json(args.cache, cache)
    write_outputs(args, fields, rows, cache)
    return 0


def write_outputs(args, fields, rows, cache):
    placed = {"town": 0, "district": 0}
    review = {}
    for r in rows:
        hit = cache.get(place_key(r))
        if hit and "lat" in hit:
            if not r["lat"] or args.force:
                r["lat"], r["lon"], r["precision"] = hit["lat"], hit["lon"], hit["precision"]
            if r["precision"] in placed:
                placed[r["precision"]] += 1
        elif hit and "failed" in hit and not (r["lat"] and r["lon"]):
            e = review.setdefault(place_key(r), {"ids": [], "reason": hit["failed"]})
            e["ids"].append(r["id"])

    with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, quoting=csv.QUOTE_MINIMAL)
        w.writeheader()
        w.writerows(rows)

    with open(args.review, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["town", "district", "state", "country", "rows", "ids", "why_it_failed"])
        for k, e in sorted(review.items()):
            town, district, state, country = k.split("|")
            w.writerow([town, district, state, country, len(e["ids"]),
                        " ".join(e["ids"][:12]) + (" ..." if len(e["ids"]) > 12 else ""), e["reason"]])

    total = len(rows)
    unplaced = sum(1 for r in rows if not (r["lat"] and r["lon"]))
    print(f"\nRows with coordinates: {total - unplaced} of {total} "
          f"(town level {placed['town']}, district level {placed['district']}).")
    print(f"Rows still without coordinates: {unplaced}  ->  see {args.review}")


if __name__ == "__main__":
    sys.exit(main())
