# SPDX-License-Identifier: GPL-3.0-or-later
"""
tools/edit1_identity_check.py - Round EDIT1: compare card_index's colour identity (read from Forge's scripts) with Scryfall's
color_identity, for every card of the sample decks plus 200 random cards of the index (seed 1112, playable cards whose names
don't start with "A-" - Alchemy's rebalanced cards, which aren't paper cards).

    python tools/edit1_identity_check.py [--runtime forge_runtime] [--out tests/fixtures/edit1/scryfall_identity.json]

Asks Scryfall's /cards/collection (75 names a request, 0.1 s apart). Writes what Scryfall said (name -> color_identity,
type_line, layout, cmc) to --out, so tests/test_edit1.py checks the same cards offline, and prints the mismatches.
"""
import argparse
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import card_index          # noqa: E402
import deck_library        # noqa: E402

SEED = 1112
RANDOM_N = 200
URL = "https://api.scryfall.com/cards/collection"
HEADERS = {"User-Agent": "Manticore/edit1-check (+https://github.com/Eliminate7532/Manticore)",
           "Accept": "application/json"}


def sample_cards(ix):
    names = []
    for e in deck_library.list_decks(library_dir="/nonexistent"):
        if not e.builtin:
            continue
        e.load()
        for n in (e.commanders or []) + (e.deck or []) + (e.sideboard or []):
            c = ix.card(n)
            if c and c["name"] not in names:
                names.append(c["name"])
    return names


def random_cards(ix, n=RANDOM_N, seed=SEED):
    pool = [c["name"] for c in ix.cards if c["playable"] and not c["name"].startswith("A-")]
    return random.Random(seed).sample(pool, n)


def fetch(names):
    import requests
    s = requests.Session()
    out, missing = {}, []
    for i in range(0, len(names), 75):
        chunk = names[i:i + 75]
        ids = [{"name": n.split(" // ")[0]} for n in chunk]
        r = s.post(URL, json={"identifiers": ids}, headers=HEADERS, timeout=30)
        r.raise_for_status()
        page = r.json()
        got = {}
        for c in page.get("data", []):
            rec = {"name": c["name"], "color_identity": c.get("color_identity", []), "type_line": c.get("type_line", ""),
                   "layout": c.get("layout"), "cmc": c.get("cmc")}
            got[c["name"].lower()] = rec
            for f in c.get("card_faces") or []:
                got.setdefault(f["name"].lower(), rec)
        for n in chunk:
            rec = got.get(n.lower()) or got.get(n.split(" // ")[0].lower())
            if rec:
                out[n] = rec
            else:
                missing.append(n)
        time.sleep(0.1)
    return out, missing


def compare(ix, scry):
    bad = []
    for n, rec in scry.items():
        c = ix.card(n)
        if c is None:
            continue
        if sorted(c["color_identity"]) != sorted(rec["color_identity"]):
            bad.append((n, c["color_identity"], rec["color_identity"]))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", default="forge_runtime")
    ap.add_argument("--out", default="tests/fixtures/edit1/scryfall_identity.json")
    a = ap.parse_args(argv)
    data = card_index.build(a.runtime)
    ix = card_index.CardIndex(data["cards"], data["forge"])
    samples, rand = sample_cards(ix), random_cards(ix)
    scry, missing = fetch(samples + [n for n in rand if n not in samples])
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"forge": data["forge"], "seed": SEED, "fetched": time.strftime("%Y-%m-%d"), "samples": samples,
                   "random": rand, "scryfall": scry, "missing": missing}, f, indent=0, ensure_ascii=False, sort_keys=True)
    for label, names in (("sample decks", samples), ("random", rand)):
        sub = {n: scry[n] for n in names if n in scry}
        bad = compare(ix, sub)
        print(f"{label}: {len(names)} cards, {len(sub)} found on Scryfall, {len(bad)} identity mismatches")
        for n, mine, theirs in bad:
            print(f"   {n}: index {mine}, Scryfall {theirs}")
    print("not found on Scryfall:", missing)


if __name__ == "__main__":
    main()
