# SPDX-License-Identifier: GPL-3.0-or-later
"""
deck_editor.py - Round EDIT1: a deck editor's model (Round EDIT2 draws it). No pygame; reads and writes deck files only in save().

Karl, 12 Nov 2026: "build: No Commander deck editor: decks only come in by import" (claude/BIG_PICTURE_2026-11-03.md section 3).
An Editor holds one deck while it is changed: open an existing deck (a deck_library.DeckEntry) or start a new one; add or remove
copies of any card Forge can play (card_index.py); set the commander (one, or a legal pair / Background, legality's own pair rules);
basic land steppers for the commander's colours (Wastes for a colourless commander); counts ("97 / 100", by type, by mana value);
live legality (legality.check, with what can't be checked offline said); undo / redo; save to My decks in the text format the
importer reads, keeping the file's printings, "# art:" lines, "# format:" line and other "#" lines.

Readings taken (Karl may change them):
- Formats: Commander and Brawl (same shape: a commander and 99 / 100 singleton cards); Standard too (no commander, at most four of
  a card in the deck and the sideboard together, a sideboard of 15 - legality's own CON1 rules). Other formats (Commander Draft,
  Draft) are not edited here: their pool decides the cards (draft_builder.py does that).
- add() refuses what a format never allows (a fifth Standard copy, a second copy of a singleton card, a card outside the commander's
  colours, a card Forge doesn't know, a plane or scheme) and says why; force=True adds it anyway (legality then says so). Opening a
  deck never drops anything, legal or not.
- set_commanders() refuses a card that can't be a commander and a pair legality says can't be paired; a pair whose partner ability
  this code doesn't know is accepted and its check is UNCHECKED (as on the deck screen). The new commander comes out of the deck's
  cards if it is there; the old commander(s) leave the deck (Undo brings them back).
- Legality reads the table's Scryfall card data where it has it, else the card as Forge's script describes it (card_index):
  colour identity, types, commander and partner rules all work offline; which cards a format allows ("not legal") needs Scryfall's
  data, so for those cards it is UNCHECKED ("card pool"), as is the banned list when neither a cached nor the bundled list exists.
- Saving: an unchanged deck is written back byte for byte. A changed deck is written in sections ("Commander", "Deck", and for
  Standard "Sideboard"), each card on one line with its quantity, keeping the first original line's decoration (printing, foil
  marker, tags - a "[Commander]" tag only on a commander's line); "#" lines first, a Sideboard section if the deck has one (a
  Commander file's too: the game never plays it), maybeboard / companion / about sections last, as they were. A sample deck is saved as a new deck in My decks (free name), as Card art does; a new deck gets a free name.
"""
import os
import re
import shutil

import card_index
import deck_importer
import deck_library
import formats
import legality

EDITABLE = ("commander", "brawl", "standard")
MV_COLUMNS = ("0-1", "2", "3", "4", "5", "6", "7+")            # draft_builder's columns; lands are counted apart
TYPE_ORDER = ("Land", "Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment", "Kindred")
BASIC_FOR = {"W": "Plains", "U": "Island", "B": "Swamp", "R": "Mountain", "G": "Forest"}
WASTES = "Wastes"
UNDO_LIMIT = 200
_CMD_TAG = re.compile(r"\s*\[[^\]]*\bCommander\b[^\]]*\]", re.I)
_QTY = re.compile(r"^\s*(\d+)x?\s+(.+?)\s*$")


class EditorError(Exception):
    pass


class LegalityStore:
    """What legality.check reads: the table's Scryfall data when it has the card, else the card as Forge describes it. Remembers
    which cards came from Forge (their card-pool legality can't be checked)."""

    def __init__(self, index, store=None):
        self.index, self.store, self.from_forge = index, store, set()

    def peek_card(self, name):
        real = self.store.peek_card(name) if self.store is not None and hasattr(self.store, "peek_card") else None
        if real is not None:
            return real
        shape = self.index.shape(name) if self.index is not None else None
        if shape is not None:
            self.from_forge.add(name)
        return shape

    def prefetch_cards(self, names):
        return None


class Editor:
    """One deck while it is edited. Cards are names as a deck file writes them (card_index's "name": the front face, or
    "A // B" for a split card)."""

    def __init__(self, index, entry=None, fmt=None, store=None, name=None):
        self.index = index
        self.store = store
        self.entry = entry
        self.path = entry.path if entry is not None else None
        self.builtin = bool(entry.builtin) if entry is not None else False
        self.name = name or (entry.name if entry is not None else "New deck")
        self._text = None
        self.printings = {}
        if entry is not None:
            entry.load()
            if entry.error or entry.deck is None:
                raise EditorError(entry.error or "This deck can't be read.")
            with open(entry.path, "r", encoding="utf-8-sig") as f:
                self._text = f.read()
            self.fmt = formats.normal(entry.format)
            self.commanders = list(entry.commanders or [])
            self.main = _counts(entry.deck)
            self.side = _counts(entry.sideboard)
            self.printings = dict(entry.printings or {})
        else:
            self.fmt = formats.normal(fmt)
            self.commanders, self.main, self.side = [], {}, {}
        if self.fmt not in EDITABLE:
            raise EditorError(f"{formats.name(self.fmt)} decks aren't edited here.")
        self._undo, self._redo = [], []
        self._saved = self._state()

    # ---- state, undo / redo -----------------------------------------------------------------------------------------------------
    def _state(self):
        return (self.fmt, tuple(self.commanders), tuple(self.main.items()), tuple(self.side.items()))

    def _restore(self, st):
        self.fmt, cmd, main, side = st
        self.commanders, self.main, self.side = list(cmd), dict(main), dict(side)

    def _push(self):
        self._undo.append(self._state())
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()

    def can_undo(self):
        return bool(self._undo)

    def can_redo(self):
        return bool(self._redo)

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(self._state())
        self._restore(self._undo.pop())
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(self._state())
        self._restore(self._redo.pop())
        return True

    @property
    def changed(self):
        """True when the deck differs from what was opened (or last saved). Edits that cancel out leave it False."""
        return _norm_state(self._state()) != _norm_state(self._saved)

    # ---- reading cards -----------------------------------------------------------------------------------------------------------
    def card(self, name):
        return self.index.card(name) if self.index is not None else None

    def _canon(self, name):
        """The name the deck keeps a card under: an existing entry's spelling if the deck has the card, else the index's."""
        c = self.card(name)
        for pool in (self.main, self.side):
            for n in pool:
                if n.lower() == name.lower() or (c is not None and self.card(n) is c):
                    return n
        for n in self.commanders:
            if n.lower() == name.lower() or (c is not None and self.card(n) is c):
                return n
        return c["name"] if c else name

    def identity(self):
        """The commanders' colour identity (a set of WUBRG letters), or None without a commander (or one Forge doesn't know)."""
        if not formats.has_commander(self.fmt) or not self.commanders:
            return None
        out = set()
        for n in self.commanders:
            c = self.card(n)
            if c is None:
                return None
            out |= set(c["color_identity"])
        return out

    def fits(self, name):
        """True when the card is within the commander's colours (always True without a commander)."""
        ident = self.identity()
        c = self.card(name)
        return ident is None or c is None or set(c["color_identity"]) <= ident

    def copies(self, name):
        n = self._canon(name)
        return self.main.get(n, 0) + self.side.get(n, 0) + (1 if n in self.commanders else 0)

    def copy_limit(self, name):
        """How many copies the format allows in the deck (sideboard included for Standard): None = any number."""
        c = self.card(name)
        if c is None:
            return None
        if c["basic"] or (c["copy_limit"] or 0) >= 10 ** 6:
            return None
        if c["copy_limit"]:
            return c["copy_limit"] if self.fmt != "standard" else max(c["copy_limit"], 4)
        return formats.get(self.fmt).copies

    def why_not(self, name, n=1, to="main"):
        """Why add(name, n) would be refused, or "" when it wouldn't."""
        c = self.card(name)
        if c is None:
            return f"Forge doesn't know a card called {name}."
        if not c["playable"]:
            return f"{c['name']} isn't a card for a deck ({c['type_line']})."
        if to == "side" and not formats.get(self.fmt).sideboard:
            return f"A {formats.name(self.fmt)} deck has no sideboard."
        canon = self._canon(name)
        if canon in self.commanders and formats.has_commander(self.fmt):
            return f"{canon} is the commander."
        limit = self.copy_limit(name)
        if limit is not None and self.copies(name) + n > limit:
            return (f"Only one copy of {canon} is allowed." if limit == 1 else
                    f"At most {limit} copies of {canon} are allowed.")
        if not self.fits(name):
            return f"{canon} is outside {self.commander_label()}'s colours."
        return ""

    # ---- edits -------------------------------------------------------------------------------------------------------------------
    def add(self, name, n=1, to="main", force=False):
        """Add n copies. Returns (ok, why)."""
        if n < 1:
            return False, "Nothing to add."
        why = self.why_not(name, n, to)
        if why and not (force and self.card(name) is not None and not (to == "side" and not formats.get(self.fmt).sideboard)):
            return False, why
        canon = self._canon(name)
        if formats.has_commander(self.fmt) and canon in self.commanders:
            return False, f"{canon} is the commander."
        self._push()
        pool = self.side if to == "side" else self.main
        pool[canon] = pool.get(canon, 0) + n
        return True, ""

    def remove(self, name, n=1, frm="main"):
        """Take n copies out (fewer if there are fewer). Returns how many went."""
        canon = self._canon(name)
        pool = self.side if frm == "side" else self.main
        have = pool.get(canon, 0)
        k = min(n, have)
        if k <= 0:
            return 0
        self._push()
        if have - k:
            pool[canon] = have - k
        else:
            del pool[canon]
        return k

    def set_count(self, name, n, where="main"):
        """Set the copies to n (a stepper). Returns (ok, why)."""
        canon = self._canon(name)
        pool = self.side if where == "side" else self.main
        have = pool.get(canon, 0)
        if n > have:
            return self.add(canon, n - have, where)
        if n < have:
            self.remove(canon, have - n, where)
        return True, ""

    def move(self, name, n=1, frm="main", to="side"):
        """Standard: move copies between the deck and the sideboard. Returns (ok, why)."""
        if not formats.get(self.fmt).sideboard:
            return False, f"A {formats.name(self.fmt)} deck has no sideboard."
        canon = self._canon(name)
        src, dst = (self.main, self.side) if frm == "main" else (self.side, self.main)
        k = min(n, src.get(canon, 0))
        if k <= 0:
            return False, f"No {canon} there."
        self._push()
        src[canon] -= k
        if not src[canon]:
            del src[canon]
        dst[canon] = dst.get(canon, 0) + k
        return True, ""

    def commander_ok(self, names):
        """(ok, unchecked, why) for this commander or pair, by legality's rules (CR 903.3, 903.12c, 702.124)."""
        if not formats.has_commander(self.fmt):
            return False, False, f"A {formats.name(self.fmt)} deck has no commander."
        if len(names) > 2:
            return False, False, "Only one or two commanders are allowed."
        shapes = []
        for n in names:
            c = self.card(n)
            if c is None:
                return False, False, f"Forge doesn't know a card called {n}."
            shapes.append((c["name"], card_index.scryfall_shape(c)))
        if not shapes:
            return True, False, ""
        if len(shapes) == 2:
            (na, a), (nb, b) = shapes
            if na.lower() == nb.lower():
                return False, False, "The same card twice."
            ok, unknown, why = legality.pair_ok(a, b, na, nb)
            if unknown:
                return True, True, ""
            if not ok:
                return False, False, f"{na} and {nb} can't be paired: {why}."
            for n, s in shapes:
                if not legality.can_be_commander(s, self.fmt)[0] and not legality._is_background(s):
                    return False, False, f"{n} can't be a commander ({legality.can_be_commander(s, self.fmt)[1]})."
            return True, False, ""
        n, s = shapes[0]
        ok, why = legality.can_be_commander(s, self.fmt)
        return (True, False, "") if ok else (False, False, f"{n} can't be a commander ({why}).")

    def set_commanders(self, names):
        """Make these the commander(s) ([] for none). Returns (ok, why)."""
        names = [self._canon(n) for n in names]
        ok, _unchecked, why = self.commander_ok(names)
        if not ok:
            return False, why
        if [n.lower() for n in names] == [n.lower() for n in self.commanders]:
            return True, ""
        self._push()
        for n in names:
            if self.main.get(n):
                self.main[n] -= 1
                if not self.main[n]:
                    del self.main[n]
        self.commanders = names
        return True, ""

    def partner_options(self, name):
        """Cards that can be the second commander beside `name` (partners, its "partner with", Backgrounds or a Background's
        commanders, a Doctor's companion's Doctors), by legality.pair_ok over the index."""
        first = self.card(name)
        if first is None or self.index is None:
            return []
        a = card_index.scryfall_shape(first)
        out = []
        for c in self.index.cards:
            if c is first or not c["playable"]:
                continue
            if not (c["partner"] or "Background" in c["subtypes"] or c["subtypes"] == ["Time", "Lord", "Doctor"]
                    or c["partner_unknown"]):
                continue
            ok, unknown, _why = legality.pair_ok(a, card_index.scryfall_shape(c), first["name"], c["name"])
            if ok or unknown:
                if self.commander_ok([first["name"], c["name"]])[0]:
                    out.append(c)
        return out

    def set_format(self, fmt):
        """Commander <-> Brawl keeps every card; to Standard the commanders join the deck; from Standard the deck has none yet."""
        fmt = formats.normal(fmt)
        if fmt not in EDITABLE:
            return False, f"{formats.name(fmt)} decks aren't edited here."
        if fmt == self.fmt:
            return True, ""
        self._push()
        if not formats.has_commander(fmt):
            for n in self.commanders:
                self.main[n] = self.main.get(n, 0) + 1
            self.commanders = []
        self.fmt = fmt                                          # a sideboard is kept (and written) whatever the format
        return True, ""

    # ---- basics ------------------------------------------------------------------------------------------------------------------
    def basic_names(self):
        """The basic land steppers to show: one per colour of the commander's identity, Wastes for a colourless commander (a
        colourless Brawl commander may use one basic type of its choice, 903.12e: all six). No commander yet, or Standard: all
        five."""
        ident = self.identity()
        if ident is None:
            return [BASIC_FOR[c] for c in "WUBRG"]
        if not ident:
            return [BASIC_FOR[c] for c in "WUBRG"] + [WASTES] if self.fmt == "brawl" else [WASTES]
        return [BASIC_FOR[c] for c in "WUBRG" if c in ident]

    def step_basic(self, name, delta):
        """One stepper click: delta copies more (or fewer). Returns the new count."""
        canon = self._canon(name)
        if delta > 0:
            self.add(canon, delta, force=not self.fits(canon))
        elif delta < 0:
            self.remove(canon, -delta)
        return self.main.get(canon, 0)

    # ---- counts ------------------------------------------------------------------------------------------------------------------
    def total(self):
        return len(self.commanders) * formats.has_commander(self.fmt) + sum(self.main.values())

    def target(self):
        return formats.get(self.fmt).deck_size

    def counter(self):
        """ "97 / 100" (Standard: "57 / 60", its minimum)."""
        return f"{self.total()} / {self.target()}"

    def type_of(self, name):
        c = self.card(name)
        if c is None:
            return "Unknown"
        return next((t for t in TYPE_ORDER if t in c["types"]), "Other")

    def by_type(self):
        """{type: copies} for the deck's cards (commanders included), each card under its first type in TYPE_ORDER."""
        out = {}
        for n, k in list(self._cards()):
            t = self.type_of(n)
            out[t] = out.get(t, 0) + k
        return {t: out[t] for t in TYPE_ORDER + ("Other", "Unknown") if t in out}

    def by_mv(self):
        """{column: copies} for the non-land cards (MV_COLUMNS), commanders included."""
        out = {col: 0 for col in MV_COLUMNS}
        for n, k in self._cards():
            c = self.card(n)
            if c is None or "Land" in c["types"]:
                continue
            mv = int(c["mv"])
            out["0-1" if mv <= 1 else "7+" if mv >= 7 else str(mv)] += k
        return out

    def _cards(self):
        if formats.has_commander(self.fmt):
            for n in self.commanders:
                yield n, 1
        yield from self.main.items()

    def unknown_cards(self):
        """Names in the deck Forge doesn't know (a typo, or a card newer than this Forge)."""
        names = list(self.commanders) + list(self.main) + list(self.side)
        return [n for n in names if self.card(n) is None]

    def deck_list(self):
        return [n for n, k in self.main.items() for _ in range(k)]

    def side_list(self):
        return [n for n, k in self.side.items() for _ in range(k)]

    # ---- legality ----------------------------------------------------------------------------------------------------------------
    def legality(self):
        """legality.Verdict for the deck as it is now, offline. Cards known only from Forge's scripts make "card pool" UNCHECKED."""
        if legality.banned(self.fmt).source == "none":
            legality.load(self.fmt)
        st = LegalityStore(self.index, self.store)
        cmd = list(self.commanders) if formats.has_commander(self.fmt) else []
        side = self.side_list() if formats.get(self.fmt).sideboard else None
        v = legality.check(cmd, self.deck_list(), st, self.fmt, sideboard=side)
        if st.from_forge:
            unchecked = list(v.unchecked) + [("card pool", len(st.from_forge))]
            status = v.status if v.status == "not_legal" else "unchecked"
            v = legality.Verdict(status, v.issues, unchecked, v.as_of)
        return v

    def problem_lines(self):
        v = self.legality()
        out = legality.problem_lines(v, self.fmt)
        for what, detail in v.unchecked:
            if what == "card pool":
                out.append((f"Not checked offline: whether {formats.name(self.fmt)} allows {detail} of these cards "
                            "(needs Scryfall's card data).", False))
        return out

    def commander_label(self):
        return " + ".join(n.split(",")[0] for n in self.commanders) or "the commander"

    # ---- saving ------------------------------------------------------------------------------------------------------------------
    def text(self):
        """The deck file's text as it would be saved."""
        if not self.changed and self._text is not None:
            return self._text
        return _render(self)

    def save(self, library_dir=None, base_dir=None):
        """Write the deck to My decks; returns the saved DeckEntry. A sample deck (or a new deck) is saved under a free name;
        an imported deck is written back to its own file. Atomic (.tmp, then os.replace)."""
        library_dir = library_dir or deck_library.LIBRARY_DIR
        base_dir = base_dir or deck_library.BASE_DIR
        os.makedirs(library_dir, exist_ok=True)
        if self.path is None or self.builtin:
            stem = deck_library.free_name(self.name or "New deck", library_dir)
            path = os.path.join(library_dir, stem + ".txt")
        else:
            stem, path = os.path.splitext(os.path.basename(self.path))[0], self.path
        tmp = path + ".tmp"
        try:
            if not self.changed and self.path is not None:
                shutil.copyfile(self.path, tmp)                 # byte for byte: the file as it was (BOM, line endings)
            else:
                with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                    f.write(_render(self))
            os.replace(tmp, path)
        except OSError as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise EditorError(f"Could not save the deck: {e}")
        entry = deck_library.DeckEntry(path, stem, False, base_dir).load()
        self.entry, self.path, self.builtin, self.name = entry, path, False, stem
        with open(path, "r", encoding="utf-8-sig") as f:
            self._text = f.read()
        self._saved = self._state()
        return entry


def _counts(names):
    out = {}
    for n in names or []:
        out[n] = out.get(n, 0) + 1
    return out


def _norm_state(st):
    fmt, cmd, main, side = st
    return (fmt, tuple(cmd), tuple(sorted(main)), tuple(sorted(side)))


# ---- writing a deck file --------------------------------------------------------------------------------------------------------
def _original_parts(text):
    """From the opened file: its "#" lines (in order), each card's first line decoration ({name lower: rest}), and the excluded
    sections (maybeboard / companion / about) as raw blocks."""
    comments, rests, excluded = [], {}, []
    section, block = "deck", []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            if section == "excluded" and block:
                excluded.append(block)
            block = []
            section = "deck"
            continue
        if line.startswith("#"):
            comments.append(line)
            continue
        h = deck_importer._SECTION_HEADER.match(line)
        if h:
            if section == "excluded" and block:
                excluded.append(block)
            word = h.group(1).lower()
            section = "excluded" if word in ("maybeboard", "companion", "about") else "deck"
            block = [line] if section == "excluded" else []
            continue
        if section == "excluded":
            block.append(line)
            continue
        m = _QTY.match(line)
        rest = m.group(2) if m else line
        key = deck_importer._strip_printing_info(rest).lower()
        rests.setdefault(key, rest)
    if section == "excluded" and block:
        excluded.append(block)
    return comments, rests, excluded


def _line(qty, name, rests, printings, commander=False):
    rest = rests.get(name.lower())
    if rest is None:
        p = printings.get(name.lower())
        rest = f"{name} ({p[0].upper()}) {p[1]}" if p and not p[0].startswith("_") else name
    elif not commander:
        rest = _CMD_TAG.sub("", rest).rstrip()
    return f"{qty} {rest}"


def _render(ed):
    comments, rests, excluded = _original_parts(ed._text)
    declared = formats.declared("\n".join(comments))
    comments = [c for c in comments if not formats._TXT_LINE.match(c)]
    head = formats.text_line(ed.fmt)
    if head or declared:
        comments = ([head] if head else []) + comments
    parts = []
    if comments:
        parts.append("\n".join(comments))
    if formats.has_commander(ed.fmt) and ed.commanders:
        parts.append("Commander\n" + "\n".join(_line(1, n, rests, ed.printings, True) for n in ed.commanders))
    if ed.main:
        parts.append("Deck\n" + "\n".join(_line(k, n, rests, ed.printings) for n, k in ed.main.items()))
    if ed.side:                                         # a Commander file's Sideboard section is kept too (never played)
        parts.append("Sideboard\n" + "\n".join(_line(k, n, rests, ed.printings) for n, k in ed.side.items()))
    parts += ["\n".join(b) for b in excluded]
    return "\n\n".join(parts) + "\n"
