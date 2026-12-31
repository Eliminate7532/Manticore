# SPDX-License-Identifier: GPL-3.0-or-later
"""
card_index.py - every card Forge can play, read from its own card scripts, for the deck editor's search (Round EDIT1).
No pygame, no network.

Forge's scripts (forge_runtime/res/cardsfolder/**/*.txt) hold, per face: Name, ManaCost ("2 R", "BG" = {B/G}, "2R" = {2/R},
"BP" = {B/P}, "RWP" = {R/W/P}, "CW" = {C/W}, "no cost"), Types ("Legendary Creature Elf Warrior" - no dash), PT, Loyalty, Defense,
Colors (a colour indicator or a colour-setting ability), K: keyword lines, Text: lines and the Oracle text (newlines written \\n).
Faces of one card are joined by an "ALTERNATE" line and AlternateMode says how (Split, Adventure, DoubleFaced, Modal, Flip, Meld,
Omen, Prepare, Specialize).

Per card this keeps (a plain dict, so the index is one JSON file): name (what a deck file and Forge use: the front face, or
"A // B" for a split card - forge_client's rule), faces, layout, mana_cost ("{2}{R}"), mv, colors, color_identity, type_line
("Legendary Creature — Elf Warrior", Scryfall's shape), supertypes/types/subtypes, power/toughness/loyalty/defense, oracle,
keywords, copy limit, commander eligibility (Commander and Brawl, via legality's own rule) and partner abilities.

COLOUR IDENTITY (CR 903.4, rules of 25 Sep 2026): the colours of every mana symbol in the card's mana cost or rules text, plus
colours given by a colour indicator or a characteristic-defining ability. Read here as: every {..} symbol in every face's
ManaCost and Oracle text (reminder text - anything in parentheses - left out, 903.4a/207.2), each colour letter in a hybrid or
Phyrexian symbol counted ({W/U} -> W and U, {2/R} -> R, {G/P} -> G, {C/W} -> W), plus every face's Colors: line, plus the
all five for a card that says it is all colours (Transguild Courier - Forge has no Colors: line for it), plus the
colour of each basic land type a land has (CR 305.6: a Plains has "{T}: Add {W}" - Forge's Oracle leaves it out, or writes it as
reminder text on Steam Vents; Scryfall counts it). A melded
card's back face counts only for itself (Scryfall gives the front card the front's identity). Checked against Scryfall's
color_identity: see tools/edit1_identity_check.py and claude/EDIT1_2026-11-12.md.

The index is kept in the card cache as forge_card_index.json, keyed by forge_runtime/VERSION.txt and SCHEMA, and rebuilt when
either changes (as forge_card_names.json is, patch 38).
"""
import json
import os
import re
import threading
import time
import unicodedata

import paths

SCHEMA = 1
INDEX_FILE = "forge_card_index.json"
COLOURS = "WUBRG"
COLOUR_WORDS = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}
SUPERTYPES = ("Basic", "Legendary", "Ongoing", "Snow", "World", "Host", "Elite")
CARD_TYPES = ("Artifact", "Battle", "Conspiracy", "Creature", "Dungeon", "Enchantment", "Instant", "Kindred", "Land",
              "Phenomenon", "Plane", "Planeswalker", "Scheme", "Sorcery", "Tribal", "Vanguard")
NOT_FOR_DECKS = {"Conspiracy", "Dungeon", "Phenomenon", "Plane", "Scheme", "Vanguard"}   # never in a Constructed deck
LAYOUTS = {"Split": "split", "Adventure": "adventure", "DoubleFaced": "transform", "Modal": "modal_dfc", "Flip": "flip",
           "Meld": "meld", "Omen": "adventure", "Prepare": "adventure", "Specialize": "specialize", "Vengeance": "transform"}
FRONT_ONLY_IDENTITY = {"meld", "specialize"}        # the back face isn't part of this card in a deck (see the module doc)
LAND_TYPE_COLOUR = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}   # CR 305.6: "{T}: Add {W}"
SYMBOL = re.compile(r"\{([^{}]+)\}")
REMINDER = re.compile(r"\([^()]*\)")

_lock = threading.Lock()
_INDEX = {}                                         # runtime -> CardIndex
_THREADS = {}


# ---- reading one script ---------------------------------------------------------------------------------------------------------
def cost_symbols(cost):
    """Forge's ManaCost ("2 R", "BG BG", "2R", "RWP", "no cost") -> Scryfall's "{2}{R}" symbols (a list of their insides)."""
    out = []
    cost = (cost or "").strip()
    if not cost or cost.lower() == "no cost":
        return out
    for tok in cost.split():
        t = tok.upper()
        if t.isdigit() or t in ("X", "Y", "Z", "S", "C"):
            out.append(t)
        elif "/" in t:                               # "2/R"
            out.append(t)
        elif len(t) >= 2:                            # "BG" hybrid, "BP" Phyrexian, "2R" two-or-colour, "RWP"
            out.append("/".join(t))
        else:
            out.append(t)
    return out


def symbol_mv(sym):
    if sym.isdigit():
        return int(sym)
    if sym in ("X", "Y", "Z"):
        return 0
    parts = sym.split("/")
    if parts[0].isdigit():                           # {2/R} counts 2
        return int(parts[0])
    return 1


def symbol_colours(sym):
    return {c for c in sym.split("/") if c in COLOURS}


def mana_cost_text(symbols):
    return "".join("{" + s + "}" for s in symbols)


def rules_text(oracle):
    """The Oracle text without reminder text (anything in parentheses, nested or not)."""
    text = oracle
    while True:
        new = REMINDER.sub("", text)
        if new == text:
            return text
        text = new


def text_colours(oracle):
    out = set()
    for m in SYMBOL.finditer(rules_text(oracle)):
        out |= symbol_colours(m.group(1).upper())
    return out


def _all_colours(name, oracle):
    """A characteristic-defining "<this card> is all colors." (Transguild Courier) - Forge writes no Colors: line for it. Not
    when the card says the ability doesn't affect its colour identity (Fallaji Wayfarer)."""
    text = rules_text(oracle)
    short = name.split(",")[0]
    for who in {name, short}:
        i = text.find(who + " is all colors.")
        if i >= 0 and "doesn't affect its color identity" not in text[i:i + 120]:
            return True
    return False


def split_types(types):
    words = (types or "").split()
    sup = [w for w in words if w in SUPERTYPES]
    card = [w for w in words if w in CARD_TYPES]
    sub = [w for w in words if w not in SUPERTYPES and w not in CARD_TYPES]
    return sup, card, sub


def type_line(sup, card, sub):
    head = " ".join(sup + card)
    return head + (" — " + " ".join(sub) if sub else "")


def norm(text):
    """Lower case, accents gone, punctuation as spaces collapsed: "Lim-Dûl's Vault" -> "lim dul s vault"."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).lower()
    t = t.replace("æ", "ae").replace("’", "'")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def parse_script(text):
    """One script's text -> a list of face dicts (raw keys), and its AlternateMode (or None)."""
    faces, cur, mode = [], {"K": [], "Text": []}, None
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if line.strip() == "ALTERNATE":
            faces.append(cur)
            cur = {"K": [], "Text": []}
            continue
        if line.startswith("SPECIALIZE:"):           # Alchemy's specialize faces: the base card only
            faces.append(cur)
            cur = None
            break
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        if key == "AlternateMode":
            mode = val.strip()
        elif key in ("K", "Text"):
            cur[key].append(val.strip())
        elif key in ("Name", "ManaCost", "Types", "PT", "Loyalty", "Defense", "Colors", "Oracle") and key not in cur:
            cur[key] = val.strip()
    if cur is not None:
        faces.append(cur)
    return [f for f in faces if f.get("Name")], mode


def card_from_faces(faces, mode):
    """The index's dict for one card (see the module doc)."""
    layout = LAYOUTS.get(mode or "", "normal")
    names = [f["Name"] for f in faces]
    if layout == "specialize":
        faces, names = faces[:1], names[:1]
    out_faces = []
    identity, colours_front = set(), set()
    for i, f in enumerate(faces):
        syms = cost_symbols(f.get("ManaCost"))
        sup, card, sub = split_types(f.get("Types"))
        oracle = (f.get("Oracle") or "").replace("\\n", "\n")
        extra = [t.replace("CARDNAME", f["Name"]) for t in f.get("Text", [])]
        if extra:
            oracle = "\n".join([oracle] + [t for t in extra if t not in oracle]).strip("\n")
        indicator = {COLOUR_WORDS[w.strip().lower()] for w in (f.get("Colors") or "").split(",")
                     if w.strip().lower() in COLOUR_WORDS}
        fcolours = set().union(*(symbol_colours(s) for s in syms)) if syms else set()
        if f.get("Colors"):
            fcolours = indicator
        pt = f.get("PT")
        power, toughness = (pt.split("/", 1) + [None])[:2] if pt else (None, None)
        face = {"name": f["Name"], "mana_cost": mana_cost_text(syms), "mv": sum(symbol_mv(s) for s in syms),
                "colors": sorted(fcolours, key=COLOURS.index), "type_line": type_line(sup, card, sub),
                "supertypes": sup, "types": card, "subtypes": sub, "power": power, "toughness": toughness,
                "loyalty": f.get("Loyalty"), "defense": f.get("Defense"), "oracle_text": oracle,
                "keywords": [k.split(":", 1)[0] for k in f.get("K", [])]}
        out_faces.append(face)
        if i == 0 or layout not in FRONT_ONLY_IDENTITY:
            identity |= set().union(*(symbol_colours(s) for s in syms)) if syms else set()
            identity |= text_colours(oracle) | indicator
            identity |= {LAND_TYPE_COLOUR[t] for t in sub if t in LAND_TYPE_COLOUR and "Land" in card}
            if _all_colours(f["Name"], oracle):
                identity |= set(COLOURS)
        if i == 0 or layout in ("split",):
            colours_front |= fcolours
    front = out_faces[0]
    if layout == "split":                            # CR 709.4: a split card's characteristics combine both halves
        mv = sum(f["mv"] for f in out_faces)
        mana_cost = " // ".join(f["mana_cost"] for f in out_faces)
    else:
        mv, mana_cost = front["mv"], front["mana_cost"]
    deck_name = " // ".join(names) if layout == "split" else names[0]
    full_name = " // ".join(names) if layout not in ("normal", "meld", "specialize") else names[0]
    multi = layout not in ("normal", "meld", "specialize")
    all_types = []
    for f in (out_faces if layout == "split" else out_faces[:1]):
        all_types += [t for t in f["types"] if t not in all_types]
    card = {"name": deck_name, "full_name": full_name, "faces": names if multi else names[:1], "layout": layout,
            "mana_cost": mana_cost, "mv": mv, "colors": sorted(colours_front, key=COLOURS.index),
            "color_identity": sorted(identity, key=COLOURS.index), "type_line": front["type_line"],
            "supertypes": front["supertypes"], "types": all_types, "subtypes": front["subtypes"],
            "power": front["power"], "toughness": front["toughness"], "loyalty": front["loyalty"], "defense": front["defense"],
            "oracle_text": "\n".join(f["oracle_text"] for f in out_faces[:1 if not multi else None] if f["oracle_text"]),
            "keywords": sorted({k for f in out_faces[:1 if not multi else None] for k in f["keywords"]}),
            "card_faces": [{k: f[k] for k in ("name", "mana_cost", "type_line", "oracle_text", "power", "toughness", "loyalty",
                                             "colors")} for f in out_faces] if multi else [],
            "playable": not (set(all_types) & NOT_FOR_DECKS)}
    _add_rules(card)
    return card


def scryfall_shape(card):
    """The card as the Scryfall-shaped dict legality.py reads (name, type_line, oracle_text, keywords, card_faces, layout,
    power, color_identity). No "legalities": Forge's scripts don't say which formats allow a card (that stays UNCHECKED)."""
    return {"name": card["full_name"], "layout": card["layout"], "type_line": card["type_line"],
            "oracle_text": card["oracle_text"] if not card["card_faces"] else "", "keywords": card["keywords"],
            "card_faces": card["card_faces"], "power": card["power"], "toughness": card["toughness"],
            "color_identity": card["color_identity"], "colors": card["colors"], "mana_cost": card["mana_cost"],
            "cmc": card["mv"], "forge_index": True}


def _add_rules(card):
    import legality
    shape = scryfall_shape(card)
    card["commander"] = {fmt: legality.can_be_commander(shape, fmt)[0] for fmt in ("commander", "brawl")}
    found, unknown = legality.partner_abilities(shape)
    card["partner"] = sorted(["|".join(a) for a in found])
    card["partner_unknown"] = bool(unknown)
    card["copy_limit"] = legality._copy_limit(shape)            # None: one copy; 10**6: any number; N: up to N
    card["basic"] = "Basic" in card["supertypes"]


# ---- the whole index ------------------------------------------------------------------------------------------------------------
def build(runtime):
    """Read every script under runtime/res/cardsfolder. Returns {"forge": ..., "schema": ..., "cards": [...]} or None."""
    root = os.path.join(runtime, "res", "cardsfolder")
    if not os.path.isdir(root):
        return None
    cards, seen = [], set()
    for dirpath, _dirs, files in os.walk(root):
        for fn in sorted(files):
            if not fn.endswith(".txt"):
                continue
            try:
                with open(os.path.join(dirpath, fn), "r", encoding="utf-8", errors="replace") as f:
                    faces, mode = parse_script(f.read())
            except OSError:
                continue
            if not faces:
                continue
            try:
                card = card_from_faces(faces, mode)
            except Exception:                         # one odd script never stops the index
                continue
            if card["name"].lower() in seen:
                continue
            seen.add(card["name"].lower())
            cards.append(card)
    cards.sort(key=lambda c: norm(c["name"]))
    return {"forge": _forge_key(runtime), "schema": SCHEMA, "cards": cards}


def _forge_key(runtime):
    try:
        with open(os.path.join(runtime, "VERSION.txt"), encoding="utf-8", errors="replace") as f:
            return f.read().strip() or None
    except OSError:
        return None


def index_files():
    return [os.path.join(paths.program_dir(), INDEX_FILE), os.path.join(paths.cache_dir(), INDEX_FILE)]


def load_saved(runtime, files=None):
    key = _forge_key(runtime)
    if not key:
        return None
    for path in files or index_files():
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("forge") == key and data.get("schema") == SCHEMA and data.get("cards"):
            return data
    return None


def save(data, path=None):
    if not data or not data.get("forge"):
        return None
    if path is None and os.environ.get("MANTICORE_NO_CARD_INDEX_SAVE"):        # the test suite: never into the project's cache/
        return None
    path = path or os.path.join(paths.cache_dir(), INDEX_FILE)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        return path
    except OSError:
        return None


def default_runtime():
    import forge_client
    return os.environ.get("FORGE_RUNTIME") or forge_client.DEFAULT_RUNTIME


def get(runtime=None, wait=True):
    """The CardIndex for this runtime: in memory, else the saved file for this Forge build, else built (on a background thread
    when wait=False, which then returns None until it's ready). None when the runtime has no card scripts."""
    runtime = runtime or default_runtime()
    if runtime in _INDEX:
        return _INDEX[runtime]
    data = load_saved(runtime)
    if data:
        _INDEX[runtime] = CardIndex(data["cards"], data["forge"])
        return _INDEX[runtime]
    with _lock:
        t = _THREADS.get(runtime)
        if t is None and runtime not in _INDEX:
            t = threading.Thread(target=_build_and_keep, args=(runtime,), daemon=True, name="card-index")
            _THREADS[runtime] = t
            t.start()
    if not wait:
        return _INDEX.get(runtime)
    t.join()
    return _INDEX.get(runtime)


def _build_and_keep(runtime):
    data = build(runtime)
    if data:
        save(data)
        _INDEX[runtime] = CardIndex(data["cards"], data["forge"])
    else:
        _INDEX[runtime] = None


# ---- search ---------------------------------------------------------------------------------------------------------------------
class CardIndex:
    """The cards, with what search needs worked out once."""

    def __init__(self, cards, forge=None):
        self.cards = cards
        self.forge = forge
        self.by_name = {}
        self._keys, self._ci, self._types = [], [], []
        for c in cards:
            for n in [c["name"], c["full_name"]] + c["faces"]:
                self.by_name.setdefault(n.lower(), c)
                self.by_name.setdefault(norm(n), c)
            self._keys.append(" | ".join(dict.fromkeys(norm(n) for n in [c["full_name"]] + c["faces"])))
            self._ci.append(frozenset(c["color_identity"]))
            self._types.append(frozenset(t.lower() for t in c["types"] + c["subtypes"] + c["supertypes"]))

    def __len__(self):
        return len(self.cards)

    def card(self, name):
        """The card a deck line names (front face, "A // B", "A/B" or any face; case and accents don't matter), or None."""
        if not name:
            return None
        n = name.strip()
        hit = self.by_name.get(n.lower()) or self.by_name.get(norm(n))
        if hit is None and "/" in n:
            front = re.split(r"\s*/{1,2}\s*", n)[0]
            hit = self.by_name.get(front.lower()) or self.by_name.get(norm(front))
        return hit

    def shape(self, name):
        c = self.card(name)
        return scryfall_shape(c) if c else None

    def search(self, text="", colours=None, colour_mode="any", identity=None, types=None, mv=None, mv_max=None, mv_min=None,
               commander=None, playable=True, limit=None):
        """Cards matching every filter given, in name order.
        text        words that must all appear in the name (any face; case, accents and punctuation ignored)
        colours     a set of "WUBRGC" letters; colour_mode "any" (has one of them; "C" = colourless), "exact", "all"
        identity    a set of colours: only cards whose colour identity is within it (the commander's - CR 903.5c)
        types       words that must all be among the card's types / subtypes / supertypes ("creature", "legendary", "elf")
        mv          an exact mana value; mv_min / mv_max at least / at most this (the editor's "7+" column is mv_min=7)
        commander   "commander" or "brawl": only cards that can be the commander there
        playable    leave out planes, schemes, vanguards, conspiracies and dungeons
        """
        words = norm(text).split()
        idset = frozenset(identity) if identity is not None else None
        want_types = [t.lower() for t in (types or [])]
        cols = set(colours or ())
        out = []
        keys = self._keys
        for i, c in enumerate(self.cards):
            if words:
                k = keys[i]
                if not all(w in k for w in words):
                    continue
            if playable and not c["playable"]:
                continue
            if idset is not None and not self._ci[i] <= idset:
                continue
            if cols:
                cc = set(c["colors"])
                if colour_mode == "exact":
                    if cc != (cols - {"C"}) or ("C" in cols and cc):
                        continue
                elif colour_mode == "all":
                    if not (cols - {"C"}) <= cc:
                        continue
                elif not ((cc & cols) or ("C" in cols and not cc)):
                    continue
            if want_types and not all(t in self._types[i] for t in want_types):
                continue
            if mv is not None and c["mv"] != mv:
                continue
            if mv_max is not None and c["mv"] > mv_max:
                continue
            if mv_min is not None and c["mv"] < mv_min:
                continue
            if commander and not c["commander"].get(commander):
                continue
            out.append(c)
            if limit and len(out) >= limit:
                break
        return out
