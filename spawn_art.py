# SPDX-License-Identifier: GPL-3.0-or-later
"""
spawn_art.py - Round TOKENS-ART1 (written as token_art.py; renamed in RC18 because backup.py treats any file named
*token* as a secret and leaves it out - as Round 27b's go_wide_adeline and AU1's spawn.N.ogg did): real Scryfall faces for tokens, and the deck's choice of a token's printing.

Karl's idea, 1 Nov 2026: "token cards should have card faces, and selectable art like other cards".

No pygame and no network here: this module only DESCRIBES a token from Forge's snapshot and MATCHES it against Scryfall token
objects. card_data.CardDataStore fetches the candidates (store.match_token), art_loader.ArtLoader runs that on its thread, and
forge_table asks for the key while it draws.

How a token on the table is matched (the readings are in claude/TOKENS_ART1_2026-11-12.md):
  1. the tokens Scryfall lists in `all_parts` (component "token") of the cards its owner plays - the deck's own token;
  2. else a Scryfall search: exact name, "t:token", power and toughness, exact colours (newest printing first; Forge's own token
     edition, "t" + its set, preferred);
  3. else nothing: the drawn stand-in face, as before this round.
A candidate must have the same name, the same types and subtypes, the same power and toughness and the same colours; its rules
text must read like Forge's (difflib ratio >= TEXT_MIN after normalising), so a 1/1 red Goblin is not a 1/1 red Goblin with haste.

A deck chooses a token's printing with a "# token-art: <label> = <set>/<cn> <oracle id>" line (deck_library.token_art_lines). The
line's identity is the printing itself: on the table, a token whose match has the same Scryfall oracle id gets that printing.
"""
import difflib
import re
from typing import NamedTuple, Optional, Tuple

TOKEN_SUFFIX = " (token)"          # on the picture key's name: a token's key never collides with a real card's name, and a
                                   # failed download never falls back to a card of the same name (card_data.get_image_path)
TOKEN_PREFIX = "#token:"           # a deck's chosen token printings ride in DeckEntry.printings under "#token:<set>:<cn>"
TEXT_MIN = 0.6                     # how alike the rules texts must be (1.0 = the same; both empty = 1.0)
SEARCH_PAGE_MAX = 1                # one page (175 printings) of a search is plenty for one token
ORACLE_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
RETRY = "retry"                    # store.match_token: Scryfall couldn't be reached - ask again later


class TokenDesc(NamedTuple):
    """What Forge's snapshot says about a token, normalised for matching. Hashable (a cache key)."""
    name: str                       # "goblin" (Forge's "Goblin Token" without " Token", lower case)
    types: Tuple[str, ...]          # ("creature", "goblin") - card types and subtypes, sorted, without "token"
    power: Optional[str]
    toughness: Optional[str]
    colors: str                     # "R", "WU", "" (colourless) - in WUBRG order
    text: str                       # normalised rules text
    set_hint: str                   # Forge's token edition, lower case ("ktk"), or ""
    label: str                      # "Goblin" - for people


WUBRG = "WUBRG"


def norm_name(name):
    n = re.sub(r"\s+token$", "", str(name or "").strip(), flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", n).strip().lower()


def norm_types(type_line):
    t = str(type_line or "").replace("—", " ").replace(" - ", " ").replace("//", " ")
    return tuple(sorted(w for w in re.split(r"[\s,]+", t.lower()) if w and w not in ("token", "-")))


def norm_colors(colors):
    got = {str(c).upper()[:1] for c in (colors or [])}
    return "".join(c for c in WUBRG if c in got)


def norm_text(text):
    """Rules text for comparing Forge's wording with Scryfall's: no reminder text, the same words for "this", lower case."""
    t = str(text or "")
    t = re.sub(r"\([^)]*\)", " ", t)                                    # reminder text
    t = re.sub(r"\b(this (artifact|creature|token|enchantment|permanent)|cardname|~)\b", "this", t, flags=re.IGNORECASE)
    t = re.sub(r"[^a-z0-9{}/+\- ]+", " ", t.lower())
    return re.sub(r"\s+", " ", t).strip()


def _pt(v):
    if v is None or v == "":
        return None
    return str(v).strip()


def describe(card):
    """A TokenDesc for a token in Forge's snapshot, or None when it isn't one we can match (not a token, hidden, no name)."""
    if not card or not card.get("token") or card.get("hidden") or card.get("faceDown"):
        return None
    label = re.sub(r"\s+token$", "", str(card.get("name") or "").strip(), flags=re.IGNORECASE)
    name = norm_name(card.get("name"))
    if not name or name in ("face-down card", "?"):
        return None
    creature = bool(card.get("isCreature")) or "power" in card
    return TokenDesc(name, norm_types(card.get("type")),
                     _pt(card.get("power")) if creature else None, _pt(card.get("toughness")) if creature else None,
                     norm_colors(card.get("colors")), norm_text(card.get("text")), str(card.get("set") or "").lower(), label)


def faces(obj):
    """The token faces of a Scryfall object, as flat dicts {name, type_line, power, toughness, colors, oracle_text, oracle_id,
    set, cn, released}. A double-faced token gives one per face; an object that isn't a token gives none."""
    if not obj or not isinstance(obj, dict):
        return []
    layout = obj.get("layout") or ""
    top_type = obj.get("type_line") or ""
    if "token" not in layout and "Token" not in top_type and "emblem" not in layout:
        return []
    base = {"set": (obj.get("set") or "").lower(), "cn": str(obj.get("collector_number") or ""),
            "released": obj.get("released_at") or ""}
    parts = obj.get("card_faces") if (obj.get("card_faces") and not obj.get("image_uris")) else None
    out = []
    for f in (parts or [obj]):
        d = dict(base)
        d.update({"name": f.get("name") or obj.get("name") or "", "type_line": f.get("type_line") or top_type,
                  "power": f.get("power"), "toughness": f.get("toughness"),
                  "colors": f.get("colors") if f.get("colors") is not None else obj.get("colors"),
                  "oracle_text": f.get("oracle_text") or "", "oracle_id": f.get("oracle_id") or obj.get("oracle_id") or ""})
        out.append(d)
    return out


def text_score(desc, face):
    a, b = desc.text, norm_text(face.get("oracle_text"))
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def same_token(desc, face, check_pt=True):
    """True when a Scryfall token face is the token Forge describes, apart from its rules text (text_score decides that)."""
    if norm_name(face.get("name")) != desc.name:
        return False
    if norm_types(face.get("type_line")) != desc.types:
        return False
    if check_pt and (_pt(face.get("power")), _pt(face.get("toughness"))) != (desc.power, desc.toughness):
        return False
    return norm_colors(face.get("colors")) == desc.colors


def best_match(desc, candidates, check_pt=True):
    """The candidate face that is this token, or None. The most alike rules text wins (at least TEXT_MIN); on a tie the one from
    Forge's own token edition ("t" + its set), then the first given (all_parts first, then the newest printing)."""
    best, best_key = None, None
    for i, f in enumerate(candidates or []):
        if not same_token(desc, f, check_pt):
            continue
        s = text_score(desc, f)
        if s < TEXT_MIN:
            continue
        key = (s, 1 if (desc.set_hint and f.get("set") == "t" + desc.set_hint) else 0, -i)
        if best_key is None or key > best_key:
            best, best_key = f, key
    return best


def search_query(desc):
    """The Scryfall search for a token: exact name, a token, power/toughness when it has them, exact colours."""
    q = f'!"{desc.label}" t:token'
    if desc.power is not None and desc.toughness is not None:
        q += f" pow={desc.power} tou={desc.toughness}"
    q += f" c={desc.colors.lower() or 'c'}"
    return q


def key_name(face_name):
    return f"{face_name}{TOKEN_SUFFIX}"


def is_token_key_name(name):
    return isinstance(name, str) and name.endswith(TOKEN_SUFFIX)


def face_name_of(key_name_):
    return key_name_[:-len(TOKEN_SUFFIX)] if is_token_key_name(key_name_) else key_name_


# ---- the deck's choices, carried in DeckEntry.printings ----------------------------------------------------------------------

def printing_key(set_code, cn):
    return f"{TOKEN_PREFIX}{str(set_code).lower()}:{cn}"


def chosen_from(printings):
    """The token printings a seat's DeckEntry.printings carries: ((set, cn), ...), sorted (a cache key)."""
    out = set()
    for k, v in (printings or {}).items():
        if isinstance(k, str) and k.startswith(TOKEN_PREFIX) and v and len(v) >= 2:
            out.add((str(v[0]).lower(), str(v[1])))
    return tuple(sorted(out))


def is_token_printing_key(k):
    return isinstance(k, str) and k.startswith(TOKEN_PREFIX)


def creator_token_ids(card):
    """The Scryfall ids of the tokens a card makes (its all_parts, component "token"), from its cached card object."""
    out = []
    for p in (card or {}).get("all_parts") or []:
        if p.get("component") == "token" and p.get("id"):
            out.append(p["id"])
    return out


def deck_token_parts(names, peek_card):
    """[(id, name, type_line)] - every token the deck's cards list in all_parts, each id once, in the deck's order."""
    seen, out = set(), []
    for n in names or []:
        card = peek_card(n) if peek_card else None
        for p in (card or {}).get("all_parts") or []:
            if p.get("component") == "token" and p.get("id") and p["id"] not in seen:
                seen.add(p["id"])
                out.append((p["id"], p.get("name") or "", p.get("type_line") or ""))
    return out


def desc_from_object(obj):
    """A TokenDesc from a Scryfall token object (for the Card art window), or None when it isn't a token."""
    fs = faces(obj)
    if not fs:
        return None
    f = fs[0]
    name = norm_name(f.get("name"))
    if not name:
        return None
    return TokenDesc(name, norm_types(f.get("type_line")), _pt(f.get("power")), _pt(f.get("toughness")),
                     norm_colors(f.get("colors")), norm_text(f.get("oracle_text")), "",
                     re.sub(r"\s+token$", "", str(f.get("name") or "").strip(), flags=re.IGNORECASE))


def describe_face(face):
    """A short label for a token face, for people: "Goblin 1/1 red, haste"."""
    bits = [face.get("name") or "?"]
    if face.get("power") is not None:
        bits.append(f"{face.get('power')}/{face.get('toughness')}")
    names = {"W": "white", "U": "blue", "B": "black", "R": "red", "G": "green"}
    cols = norm_colors(face.get("colors"))
    bits.append(" ".join(names[c] for c in cols) if cols else "colourless")
    label = " ".join(bits)
    text = (face.get("oracle_text") or "").strip()
    if text and len(text) <= 24:
        label += ", " + text.lower()
    return label
