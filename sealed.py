# SPDX-License-Identifier: GPL-3.0-or-later
"""
sealed.py - Round SEALED1: Sealed Deck - open six packs, build 40 cards from them (Karl, 12 Nov 2026 22:10 CST: "build: More
formats: Two-Headed Giant and Sealed"; claude/FORMATS_SKETCH_2026-10-02.md section 11, decisions D9/D10). No pygame.

The rules (Comprehensive Rules effective 25 Sep 2026): 100.2b "In limited play ... each deck has a minimum deck size of 40 cards.
A limited deck may contain as many duplicates of a card as are included with the product." The glossary's "Sealed Deck" is a
limited game where each player builds a deck from a set number of unopened booster packs plus basic land cards. 103.4: 20 life.
Six packs is the usual sealed product (a prerelease kit - general knowledge; Arena's Sealed opens six too).

Where the packs come from (the readings this round took - Karl may change them):
  a set     one of the 16 sets whose packs the Adventure already has (rpg/data/packs/<SET>.json: 200 packs each, opened by
            Forge 9a6f776's own BoosterGenerator from its own booster recipes at build time - rpg/products.py). The 24 packs of a
            sealed pod (4 players x 6) are 24 DIFFERENT packs of that pool, drawn by the pod's seed (random.Random(seed).sample).
            Another set needs its pack file made the same way first (tools/rpg_build_data.py packs ... - Java and Forge at build
            time); this round doesn't make more (the 16 cover Sixth Edition to Foundations).
  a cube    one of the stock cubes (cube_source.STOCK_CUBES), any style: its playable cards shuffled by the seed and dealt as 24
            packs of 15 - so a cube needs 360 cards this Forge can play (Entry-level Cubing's 180 is too small, and says so).
Every player's deck is a 40-card Draft deck (formats "draft": the classic draft's - any number of a card from the pool, the basic
lands free, 20 life, no commander), built by draft_deck.build_classic for the AIs (and Auto-build for you).

A set card's value (the builder's and the AI's "Elo") - Forge's draft pick rankings (res/draft/rankings.txt) are not in Manticore's
Forge bundle, and Cube Cobra rates only cube cards, so this round rates a set card itself (Claude's estimate, not measured - set_elo):
1200, plus the rarity it was opened at (C 0, U +50, R +100, M +130), plus 120 for removal (rpg/data/removal.json - the Adventure's
rule over Forge's Oracle text), plus 40 for a creature (and 20 more with flying), plus 30 a tier above 1 of the Adventure's
constructed power tiers (rpg/data/tiers.json, at most +90).
"""
from collections import namedtuple
import json
import os
import random
import re

import cube_source as cs

SEATS = 4
PACKS = 6
CUBE_PACK_SIZE = 15
SAVE_VERSION = 1
# The 16 sets with pack files, newest first (release order - general knowledge; tests check every pack file is listed).
SET_ORDER = ("FDN", "M21", "M20", "M19", "ORI", "M15", "M14", "M13", "M12", "M11", "M10", "10E", "9ED", "8ED", "7ED", "6ED")
SET_LABELS = {"FDN": "Foundations", "M21": "M21", "M20": "M20", "M19": "M19", "ORI": "Origins", "M15": "M15", "M14": "M14",
              "M13": "M13", "M12": "M12", "M11": "M11", "M10": "M10", "10E": "10th Ed.", "9ED": "9th Ed.", "8ED": "8th Ed.",
              "7ED": "7th Ed.", "6ED": "6th Ed."}
RARITY_ORDER = {"M": 0, "R": 1, "U": 2, "C": 3, "L": 4}          # the reveal shows rares first
RARITY_ELO = {"C": 0.0, "U": 50.0, "R": 100.0, "M": 130.0, "L": 0.0}
REMOVAL_ELO, CREATURE_ELO, FLYING_ELO, TIER_ELO, TIER_MAX = 120.0, 40.0, 20.0, 30.0, 90.0

Source = namedtuple("Source", "kind key label name")             # kind: "set" | "cube"


class SealedError(Exception):
    """Something a player can read: why these packs can't be opened."""


# ---- the sources ------------------------------------------------------------------------------------------------------------
def set_sources():
    """Source("set", code, button label, set name) for every set with a pack file, newest first."""
    from rpg import products
    out = []
    for code in SET_ORDER:
        if not products.has_packs(code):
            continue
        try:
            name = products.read_pool(code).get("name") or code
        except (OSError, ValueError):
            continue
        out.append(Source("set", code, SET_LABELS.get(code, code), name))
    return out


def cube_sources():
    return [Source("cube", st.key, st.label, st.name) for st in cs.STOCK_CUBES]


def sources():
    return set_sources() + cube_sources()


def find_source(kind, key):
    k = (key or "").lower()
    return next((s for s in sources() if s.kind == kind and s.key.lower() == k), None)


# ---- a set card from its Forge script ----------------------------------------------------------------------------------------
_COLOUR_WORD = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}
_SYMBOL = re.compile(r"\{([^}]+)\}")


def _first_face(text):
    return (text or "").split("\nALTERNATE")[0]


def _field(text, key):
    m = re.search(r"^%s:(.*)$" % re.escape(key), text, re.M)
    return m.group(1).strip() if m else ""


def card_from_script(name, text, rarity="C", elo=None):
    """A CubeCard for a set card from its Forge script (the front face of a double-faced card). `elo` - the card's value; None
    = 1200 (set_elo gives the real one)."""
    face = _first_face(text)
    cost_raw = _field(face, "ManaCost")
    cost = () if cost_raw.lower() in ("", "no cost") else tuple(s.lower() for s in cost_raw.split())
    cmc = 0.0
    for s in cost:
        if s.isdigit():
            cmc += int(s)
        elif s not in ("x", "y", "z"):
            cmc += 1
    cols = set()
    for s in cost:
        cols.update(ch.upper() for ch in s if ch in "wubrg")
    colour_line = _field(face, "Colors").lower()
    if colour_line:
        cols = {_COLOUR_WORD[w] for w in re.split(r"[ ,]+", colour_line) if w in _COLOUR_WORD}
    oracle = _field(face, "Oracle").replace("\\n", "\n")
    ident = set(cols)
    for sym in _SYMBOL.findall(oracle):
        ident.update(ch for ch in sym.upper() if ch in "WUBRG")
    pt = _field(face, "PT")
    power, toughness = (pt.split("/", 1) + [None])[:2] if pt else (None, None)
    keywords = tuple(m.split(":")[0].strip() for m in re.findall(r"^K:(.*)$", face, re.M))
    types = _field(face, "Types")
    return cs.CubeCard(name=name, oracle_id="", type_line=_type_line(types), oracle_text=oracle, cost=cost, cmc=cmc,
                       colors=tuple(c for c in "WUBRG" if c in cols), identity=tuple(c for c in "WUBRG" if c in ident),
                       elo=1200.0 if elo is None else float(elo), power=power, toughness=toughness, keywords=keywords,
                       set="", number="", scryfall_id="", commander=False)


_SUPER = {"Basic", "Legendary", "Snow", "World", "Ongoing"}
_TYPES = {"Artifact", "Creature", "Enchantment", "Instant", "Land", "Planeswalker", "Sorcery", "Battle", "Kindred", "Tribal"}


def _type_line(types):
    """Forge's "Legendary Creature Elf Druid" -> "Legendary Creature — Elf Druid" (Scryfall's shape, which cube_source.is_land
    and the builder read)."""
    words = types.split()
    head = [w for w in words if w in _SUPER or w in _TYPES]
    tail = [w for w in words if w not in _SUPER and w not in _TYPES]
    return " ".join(head) + (" — " + " ".join(tail) if tail else "")


_DATA = {}


def _rpg_json(name):
    if name not in _DATA:
        try:
            from rpg import data_path
            with open(data_path(name), encoding="utf-8") as f:
                _DATA[name] = json.load(f)
        except (OSError, ValueError, ImportError):
            _DATA[name] = {}
    return _DATA[name]


def set_elo(card, rarity):
    """A set card's value - Claude's estimate (module docstring): rarity, removal, creature, flying, constructed tier."""
    removal = set((_rpg_json("removal.json") or {}).get("cards") or ())
    tiers = (_rpg_json("tiers.json") or {}).get("cards") or {}
    elo = 1200.0 + RARITY_ELO.get(rarity, 0.0)
    if card.name in removal:
        elo += REMOVAL_ELO
    if "creature" in card.type_line.lower():
        elo += CREATURE_ELO + (FLYING_ELO if "Flying" in card.keywords else 0.0)
    tier = (tiers.get(card.name) or [0])[0]
    elo += min(TIER_MAX, TIER_ELO * max(0, int(tier) - 1))
    return elo


# ---- the sealed "draft": the pools, as draft_pod.Pod reads a draft ------------------------------------------------------------
class Sealed:
    """Every seat's six opened packs (card ints into the pod's card list). Shaped like draft_core.Draft where draft_pod.Pod and
    the draft window read one: pools, seats, seed, n, done (always - nothing is picked), label, review (empty), to_dict."""
    kind = "sealed"

    def __init__(self, seats, seed, packs, n_cards):
        self.seats = [s if isinstance(s, tuple) else tuple(s) for s in seats]
        self.seed, self.packs_by_seat, self.n_cards = seed, [[list(p) for p in ps] for ps in packs], n_cards
        self.pools = [[c for p in ps for c in p] for ps in self.packs_by_seat]
        self.packs = PACKS
        self.pack_size = max((len(p) for ps in self.packs_by_seat for p in ps), default=CUBE_PACK_SIZE)
        self.picks = self.pack_size
        self.round = PACKS
        self.log = []
        if len(self.seats) != len(self.packs_by_seat):
            raise SealedError("Every seat needs its packs.")

    @property
    def n(self):
        return len(self.seats)

    done = True

    def pack_for(self, seat):
        return None

    def needed(self, seat):
        return 0

    def label(self, seat):
        return "Sealed - packs opened"

    def direction(self, rnd=None):
        return 1

    def next_seat(self, seat, rnd=None):
        return (seat + 1) % self.n

    def review(self, seat=None):
        return []

    def opened(self, seat):
        """This seat's packs, each a list of card ints."""
        return [list(p) for p in self.packs_by_seat[seat]]

    def to_dict(self):
        return {"v": SAVE_VERSION, "kind": self.kind, "seed": self.seed, "n_cards": self.n_cards,
                "seats": [list(s) for s in self.seats], "packs": self.packs_by_seat}

    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict) or d.get("v") != SAVE_VERSION or d.get("kind") != cls.kind:
            raise SealedError("This saved sealed pool is from another version.")
        return cls(d["seats"], d["seed"], d["packs"], d["n_cards"])


def is_sealed_dict(d):
    return isinstance(d, dict) and d.get("kind") == Sealed.kind


# ---- opening ---------------------------------------------------------------------------------------------------------------
def open_set(code, seed, script_text, seats=SEATS, packs=PACKS):
    """(cards, packs by seat, flagged names, missing names) for a set: seats x packs DIFFERENT packs of its pool, drawn by `seed`
    alone. A card this Forge has no script for (none in the 16 sets' pools, which Forge itself made) is left out and named."""
    from rpg import products
    pool = products.read_pool(code)["packs"]
    need = seats * packs
    if len(pool) < need:
        raise SealedError(f"The {code} pack file holds {len(pool)} packs; {seats} players x {packs} packs needs {need}.")
    chosen = random.Random(seed).sample(range(len(pool)), need)
    cards, by_seat, flagged, missing, known = [], [], set(), [], {}
    for s in range(seats):
        mine = []
        for p in range(packs):
            ids = []
            for row in pool[chosen[s * packs + p]]:
                name, rarity = row[0], row[3]
                if name not in known:
                    known[name] = script_text(name)
                    if known[name] is None:
                        missing.append(name)
                    elif cs.AI_FLAG.search(known[name]):
                        flagged.add(name)
                text = known[name]
                if text is None:
                    continue
                card = card_from_script(name, text, rarity)
                card = card._replace(elo=set_elo(card, rarity), set=str(row[1]), number=str(row[2]))
                _RARITY[(str(row[1]), str(row[2]))] = rarity
                ids.append(len(cards))
                cards.append(card)
            mine.append(ids)
        by_seat.append(mine)
    return cards, by_seat, frozenset(flagged), tuple(dict.fromkeys(missing))


def open_cube(playable, seed, seats=SEATS, packs=PACKS, size=CUBE_PACK_SIZE):
    """Packs by seat for a cube: its playable cards shuffled by `seed` and dealt as seats x packs packs of `size`."""
    need = seats * packs * size
    if len(playable) < need:
        raise SealedError(f"Too small for sealed: {seats} players x {packs} packs x {size} cards needs {need} cards, and this "
                          f"cube has {len(playable)} that this Forge can play.")
    order = list(range(len(playable)))
    random.Random(seed).shuffle(order)
    return [[order[(s * packs + p) * size:(s * packs + p + 1) * size] for p in range(packs)] for s in range(seats)]


def reveal_order(cards, pack):
    """A pack's cards in the order the reveal shows them: mythic and rare first, then uncommon, common, basic land."""
    def rank(i):
        return (RARITY_ORDER.get(rarity_of(cards[i]), 3), cards[i].name)
    return sorted(pack, key=rank)


def rarity_of(card):
    """The rarity a set card was opened at ("C" for a cube card - a cube's packs have no rarity slots, and for a printing this run
    hasn't read: note_rarities reads a set's pack file)."""
    return _RARITY.get((card.set, card.number), "C")


_RARITY = {}


def note_rarities(code):
    """Remember each printing's rarity in a set's pack file ((set, number) -> rarity) for reveal_order (a pod loaded from disk)."""
    from rpg import products
    for pack in products.read_pool(code)["packs"]:
        for row in pack:
            _RARITY.setdefault((str(row[1]), str(row[2])), row[3])
