# SPDX-License-Identifier: GPL-3.0-or-later
"""
deck_edit_screen.py - Round EDIT2: the Commander deck editor's window (Karl, 12 Nov 2026 22:10 CST: "build: No Commander deck
editor: decks only come in by import"). EDIT1 built the model (deck_editor.Editor) and the card search (card_index); this draws them.

Opened from the deck screen: "New deck" (an empty deck in the format shown there) or "Edit" (the deck in focus). A bundled sample
deck is never written: Edit on one first asks "Copy to My decks first" and edits the copy. One window over the deck screen, as the
Card art window and the draft's builder are, laid out like CD4's builder (Arena's way):

  left    the search box (typing anywhere goes there), filter chips (colour, creature / noncreature / land, mana value) and the
          results as card tiles - Forge's every card, within the commander's colours. Click a result to add it. The list scrolls by
          the wheel, by dragging it (pen, finger or mouse - round PEN1) and by its scroll bar (round UI8).
  right   the commander slot ("Choose" shows only the cards that can be a commander; "Partner" the cards that can be the second
          one), the count ("97 / 100"), the deck's NOT LEGAL / UNCHECKED tag as the deck screen shows it, basic land steppers, then
          the deck as mana-value columns + Lands. Click a deck card to take it out (every copy); right-click or Ctrl+click takes one.
  hover   the card's big picture on the side away from the pointer.
  footer  Undo / Redo (Ctrl+Z / Ctrl+Y), Card size - / + (the card-picking windows' size, round UI8; Ctrl+wheel), Save (Ctrl+S),
          Done (Esc). Leaving with unsaved changes asks Save / Discard / Keep editing.

Done (or Save) returns to the deck screen with the deck in focus and chosen as YOUR DECK.
"""
import os

import pygame

import art_loader
import card_index
import crashlog
import deck_editor
import deck_library as lib
import formats
import forge_dialogs as dlg
import gfx
import legality as lg
import panning
import scrollbar
from gfx import DIM, GOLD, GREEN, ORANGE, RED, WHITE, clip_text, draw_text, round_rect

CARD_ASPECT = 488 / 680
TILE_BASE = 92                  # px at 100% text and card size 100%: a result tile's width (about four across at 1024 wide)
LEFT_SHARE = 0.46               # the search side's share of the window's width
ZOOM_STEPS = dlg.CHOOSE_ZOOM_STEPS
COLOUR_FILTERS = ("W", "U", "B", "R", "G", "C", "M")            # draft_builder's chips: C colourless, M more than one colour
TYPE_FILTERS = ("creature", "noncreature", "land")
MV_FILTERS = deck_editor.MV_COLUMNS
COLUMNS = deck_editor.MV_COLUMNS + ("Lands",)
COPY_TEXT = ("{name} is a sample deck that comes with Manticore, so it isn't changed here. Copy it to My decks first, then edit "
             "the copy.")
CONFIRM_TEXT = "Save your changes to {name}?"
WAIT_TEXT = "Reading Forge's cards ..."
HINT = "Click a card to add it. Click a deck card to take it out (right-click or Ctrl+click: one copy)."
HINT_CMD = "Choose your commander: click one. Esc goes back to every card."
HINT_PARTNER = "Choose a second commander to go beside {name}. Esc goes back."


def norm_words(text):
    return card_index.norm(text).split()


def hidden(card):
    """Arena's rebalanced cards ("A-Name") are left out of the search: they aren't paper cards (EDIT1's note)."""
    return card["name"].startswith("A-")


def card_picture(gui, card, name, w, h):
    """The card's picture at w x h through the art loader (fetched in the background); a drawn face until it is here."""
    art = getattr(gui, "art", None)
    radius = max(3, int(w * 0.05))
    key = ("edit2", name, w, h)
    hit = gfx.recall(key)
    if hit is not None:
        return hit
    big = h > art_loader.SOURCE_SIZE[1] + 20
    if art is not None:
        try:
            if big:
                pic = art.preview(name, w, h)
                if pic is not None:
                    return gfx.remember(key, gfx.rounded_image(pic, w, h, radius))
            img = art.get(name)
        except Exception:                                    # a picture must never stop the editor
            img = None
        if img is not None:
            surf = gfx.rounded_image(img, w, h, radius)
            return surf if big else gfx.remember(key, surf)
    face = {"name": name, "cost": (card or {}).get("mana_cost", ""), "type": (card or {}).get("type_line", ""),
            "text": (card or {}).get("oracle_text", ""), "colors": list((card or {}).get("colors", []))}
    return gfx.card_face(face, w, h, radius)


class EditorWindow(dlg.Dialog):
    """The deck editor. menu: the deck screen (forge_menu.DeckMenu); entry: the deck to edit (None: a new deck in `fmt`).
    index: a card_index.CardIndex (tests); else it is read in the background and the window says so until it's ready."""

    def __init__(self, gui, menu, entry=None, fmt=None, index=None):
        super().__init__()
        self.menu = menu
        dirs = getattr(gui, "deck_dirs", None) or (getattr(menu, "library_dir", None), getattr(menu, "sample_dir", None),
                                                   getattr(menu, "base_dir", None))
        self.library_dir, self.sample_dir, self.base_dir = dirs
        self.runtime = getattr(getattr(gui, "launcher", None), "runtime", None)
        self.entry = entry
        self.fmt = formats.normal(fmt or getattr(menu, "fmt", None) or "commander")
        if self.fmt not in deck_editor.EDITABLE:
            self.fmt = "commander"
        self.ix = index
        self.editor = None
        self.error = None
        self.stage = "copy" if entry is not None and entry.builtin else "edit"
        self.search = ""
        self.filters = {"colour": set(), "type": set(), "mv": set()}
        self.mode = None                                      # None | "commander" | "partner"
        self.scroll = 0
        self.bar = scrollbar.ScrollBar()
        self.results_area = pygame.Rect(0, 0, 0, 0)
        self.tiles = []                                      # (visible rect, "result" | "deck" | "cmd", name) drawn this frame
        self.hover = None
        self.message = None
        self.confirm = False                                  # the Save / Discard / Keep editing question is open
        self.saved_entry = None
        self.rects = {}                                       # name -> rect drawn this frame (the fit tests read them)
        self.labels = []                                      # (rect, text, font) of every label drawn this frame
        self.drawn_buttons = []                               # (rect, label, name, font key) of every button drawn this frame
        self._results_key = None
        self._results = []
        self._legal_key = None
        self._legal = (None, [])
        self._partner_key = None
        self._partner = []
        if self.ix is None:
            try:
                self.ix = card_index.get(self.runtime, wait=False)
            except Exception as e:
                self.error = f"Forge's cards couldn't be read: {e}"
        if self.stage == "edit":
            self.make_editor(gui)

    # ---- the model -------------------------------------------------------------------------------------------------------------
    def make_editor(self, gui):
        if self.editor is not None or self.ix is None or self.error:
            return
        try:
            self.editor = deck_editor.Editor(self.ix, self.entry, fmt=self.fmt, store=self.store(gui))
        except deck_editor.EditorError as e:
            self.error = str(e)
            return
        self.fmt = self.editor.fmt
        if formats.has_commander(self.fmt) and not self.editor.commanders:
            self.mode = "commander"                           # a new deck starts by choosing its commander
        self.prefetch(gui)

    @staticmethod
    def store(gui):
        """The table's Scryfall card data (legality reads the cached cards; Forge's scripts stand in for the rest)."""
        return getattr(getattr(gui, "art", None), "store", None)

    def prefetch(self, gui):
        art = getattr(gui, "art", None)
        ed = self.editor
        if art is None or ed is None:
            return
        try:
            art.add_names(set(ed.commanders) | set(ed.main))
        except Exception:
            pass

    def copy_first(self, gui):
        """The sample deck goes to My decks under a free name; the copy is what is edited (the sample is never written)."""
        try:
            self.entry = lib.copy_to_library(self.entry, self.library_dir or lib.LIBRARY_DIR, self.base_dir or lib.BASE_DIR)
        except OSError as e:
            self.message = (f"The copy couldn't be made: {e}", RED)
            gui.play_cue("ui.error")
            return False
        self.refresh_menu(self.entry)
        self.stage = "edit"
        self.make_editor(gui)
        self.message = (f"Copied to My decks as {self.entry.name}.", GREEN)
        gui.play_cue("ui.click")
        return True

    def identity_key(self):
        ed = self.editor
        return tuple(sorted(ed.identity())) if ed is not None and ed.identity() is not None else None

    def search_key(self):
        """Commander/Brawl: the commander's identity bounds the search; "brawl" for the commander mode in Brawl."""
        return "brawl" if self.fmt == "brawl" else "commander"

    def results(self):
        ed = self.editor
        if ed is None:
            return []
        key = (self.mode, self.search, tuple(sorted(self.filters["colour"])), tuple(sorted(self.filters["type"])),
               tuple(sorted(self.filters["mv"])), self.identity_key(), ed.fmt, tuple(ed.commanders))
        if key == self._results_key:
            return self._results
        if self.mode == "partner" and ed.commanders:
            words = norm_words(self.search)
            out = [c for c in self.partner_options() if all(w in card_index.norm(c["name"]) for w in words)]
        elif self.mode == "commander" and formats.has_commander(ed.fmt):
            out = self.ix.search(self.search, commander=self.search_key())
        else:
            ident = ed.identity() if formats.has_commander(ed.fmt) else None
            out = self.ix.search(self.search, identity=ident)
            out = [c for c in out if self.passes(c)]
        out = [c for c in out if not hidden(c)]
        self._results_key, self._results = key, out
        return out

    def passes(self, c):
        cols, types, mvs = self.filters["colour"], self.filters["type"], self.filters["mv"]
        if cols:
            cc = set(c["colors"])
            if not (("C" in cols and not cc) or ("M" in cols and len(cc) > 1) or (cc & cols)):
                return False
        if types:
            land = "Land" in c["types"]
            kind = "land" if land else ("creature" if "Creature" in c["types"] else "noncreature")
            if kind not in types and not ("creature" in types and "Creature" in c["types"]):
                return False
        if mvs and "Land" not in c["types"]:
            mv = int(c["mv"])
            col = "0-1" if mv <= 1 else "7+" if mv >= 7 else str(mv)
            if col not in mvs:
                return False
        elif mvs:
            return False
        return True

    def partner_options(self):
        ed = self.editor
        key = tuple(ed.commanders[:1])
        if key != self._partner_key:
            self._partner_key = key
            self._partner = ed.partner_options(ed.commanders[0]) if ed.commanders else []
        return self._partner

    def can_partner(self):
        ed = self.editor
        if ed is None or len(ed.commanders) != 1 or not formats.has_commander(ed.fmt):
            return False
        c = ed.card(ed.commanders[0])
        return bool(c and (c["partner"] or c["partner_unknown"] or "Background" in c["subtypes"]
                           or "Background" in (c.get("oracle_text") or "") or "Doctor" in (c.get("oracle_text") or "")))

    def verdict(self):
        """(legality verdict, problem lines) for the deck as it is now - worked out once per change of the deck."""
        ed = self.editor
        key = (ed._state(), lg.version() if hasattr(lg, "version") else 0)
        if key != self._legal_key:
            try:
                self._legal = (ed.legality(), ed.problem_lines())
            except Exception as e:                            # the tag must never stop the editor
                crashlog.note(f"Deck editor: legality failed: {type(e).__name__}: {e}")
                self._legal = (None, [])
            self._legal_key = key
        return self._legal

    def deck_columns(self):
        """{column: [(name, copies)]} - the commanders aren't here (they have their slot); lands apart, by name."""
        ed = self.editor
        cols = {k: [] for k in COLUMNS}
        for n, k in ed.main.items():
            c = ed.card(n)
            if c is None:
                cols["7+"].append((n, k))
                continue
            if "Land" in c["types"]:
                cols["Lands"].append((n, k))
            else:
                mv = int(c["mv"])
                cols["0-1" if mv <= 1 else "7+" if mv >= 7 else str(mv)].append((n, k))
        for k in cols:
            cols[k].sort(key=lambda t: ((ed.card(t[0]) or {}).get("mv", 99), t[0]) if k != "Lands" else
                         ((ed.card(t[0]) or {}).get("basic", False), t[0]))
        return cols

    # ---- actions -----------------------------------------------------------------------------------------------------------------
    def add(self, gui, name):
        ed = self.editor
        if self.mode == "commander":
            ok, why = ed.set_commanders([name])
            if ok:
                self.mode = None
                self.scroll = 0
                self.message = (f"{name} is your commander.", GREEN)
                gui.play_cue("card.pickup")
            else:
                self.message = (why, ORANGE)
                gui.play_cue("ui.error")
            return ok
        if self.mode == "partner":
            ok, why = ed.set_commanders(ed.commanders[:1] + [name])
            if ok:
                self.mode = None
                self.scroll = 0
                self.message = (f"{name} joins {ed.commanders[0]} as a commander.", GREEN)
                gui.play_cue("card.pickup")
            else:
                self.message = (why, ORANGE)
                gui.play_cue("ui.error")
            return ok
        ok, why = ed.add(name)
        if ok:
            self.message = None
            gui.play_cue("card.pickup")
            art = getattr(gui, "art", None)
            if art is not None:
                try:
                    art.add_names({name})
                except Exception:
                    pass
        else:
            self.message = (why, ORANGE)
            gui.play_cue("ui.error")
        return ok

    def take_out(self, gui, name, one=False):
        ed = self.editor
        n = ed.remove(name, 1 if one else ed.main.get(name, 0))
        if n:
            self.message = None
            gui.play_cue("card.pickup")
        return n

    def save(self, gui):
        ed = self.editor
        if ed is None:
            return None
        if ed.path is None and ed.name == "New deck" and ed.commanders:
            ed.name = " + ".join(n.split(",")[0] for n in ed.commanders)      # a new deck is named after its commander(s)
        try:
            entry = ed.save(self.library_dir or lib.LIBRARY_DIR, self.base_dir or lib.BASE_DIR)
        except deck_editor.EditorError as e:
            self.message = (str(e), RED)
            gui.play_cue("ui.error")
            return None
        self.saved_entry = self.entry = entry
        self.refresh_menu(entry)
        try:
            lg.ensure_card_data(set(entry.commanders or []) | set(entry.deck or []))
        except Exception:
            pass
        self.message = (f"Saved as {entry.name}.", GREEN)
        gui.play_cue("ui.menu_select")
        return entry

    def refresh_menu(self, entry):
        menu = self.menu
        if menu is None:
            return
        try:
            if getattr(menu, "fmt", None) != formats.normal(entry.format) and hasattr(menu, "set_format") \
                    and formats.normal(entry.format) in formats.ORDER:
                menu.set_format(formats.normal(entry.format))
            menu.refresh()
            e = menu.entry(entry.id)
            if e is not None:
                menu.active = "mine"
                menu.assign(e)
        except Exception as ex:                               # the deck screen catches up when it is drawn
            crashlog.note(f"Deck editor: the deck screen couldn't be updated: {type(ex).__name__}: {ex}")

    def leave(self, gui):
        """Done / Esc: back to the deck screen - after asking, when there are unsaved changes."""
        if self.editor is not None and self.editor.changed:
            self.confirm = True
            gui.play_cue("ui.click")
            return False
        self.close(gui)
        return True

    def close(self, gui):
        self.done = True
        self.confirm = False
        e = self.saved_entry or (self.entry if self.entry is not None and not self.entry.builtin else None)
        if e is not None:
            self.refresh_menu(e)

    def change_zoom(self, gui, step):
        old = self.zoom(gui)
        new = ZOOM_STEPS[max(0, min(len(ZOOM_STEPS) - 1, ZOOM_STEPS.index(old) + step))]
        if new == old:
            return
        self.scroll = int(self.scroll * new / old)
        gui.choose_card_zoom = new
        if hasattr(gui, "save_settings"):
            gui.save_settings()

    @staticmethod
    def zoom(gui):
        z = getattr(gui, "choose_card_zoom", 1.0)
        return min(ZOOM_STEPS, key=lambda s: abs(s - (z if isinstance(z, (int, float)) else 1.0)))

    def set_search(self, text):
        self.search = text[:60]
        self.scroll = 0

    def press(self, gui, name):
        ed = self.editor
        if name == "copy":
            self.copy_first(gui)
        elif name == "copy_cancel":
            self.done = True
        elif name == "c_save":
            if self.save(gui) is not None:
                self.close(gui)
        elif name == "c_discard":
            self.close(gui)
        elif name == "c_keep":
            self.confirm = False
        elif ed is None:
            if name == "done":
                self.done = True
        elif name == "done":
            self.leave(gui)
        elif name == "save":
            self.save(gui)
        elif name == "undo":
            if ed.undo():
                gui.play_cue("ui.click")
        elif name == "redo":
            if ed.redo():
                gui.play_cue("ui.click")
        elif name in ("zoom_in", "zoom_out"):
            self.change_zoom(gui, 1 if name == "zoom_in" else -1)
        elif name == "choose_cmd":
            self.mode = None if self.mode == "commander" else "commander"
            self.scroll = 0
            gui.play_cue("ui.click")
        elif name == "partner":
            self.mode = None if self.mode == "partner" else "partner"
            self.scroll = 0
            gui.play_cue("ui.click")
        elif name == "clear_search":
            self.set_search("")
        elif name.startswith("fmt_"):
            ok, why = ed.set_format(name[4:])
            if ok:
                self.fmt = ed.fmt
                self.mode = "commander" if formats.has_commander(ed.fmt) and not ed.commanders else None
                self.scroll = 0
            else:
                self.message = (why, ORANGE)
            gui.play_cue("ui.click")
        elif name.startswith("basic+_") or name.startswith("basic-_"):
            ed.step_basic(name[7:], 1 if name[5] == "+" else -1)
            gui.play_cue("ui.click")
        elif name.startswith("f_"):
            if name == "f_clear":
                for v in self.filters.values():
                    v.clear()
            else:
                _f, kind, value = name.split("_", 2)
                self.filters[kind] ^= {value}
            self.scroll = 0
            gui.play_cue("ui.click")
        elif name == "keyboard":
            gui.toggle_keyboard(self)

    # ---- input -------------------------------------------------------------------------------------------------------------------
    def click(self, gui, pos, button):
        name = self.button_at(pos)
        if name:
            if button == 1:
                self.press(gui, name)
            return
        if self.confirm or self.editor is None:
            return
        if button == 1:
            moved = self.bar.press(pos, self.scroll)
            if moved is not None:
                self.scroll = moved
                return
        ctrl = bool(pygame.key.get_mods() & pygame.KMOD_CTRL)
        for rect, where, name in reversed(self.tiles):
            if rect.collidepoint(pos):
                if where == "result" and button == 1:
                    self.add(gui, name)
                elif where == "deck":
                    self.take_out(gui, name, one=button == 3 or ctrl)
                return

    def key(self, gui, ev):
        k, mod = ev.key, getattr(ev, "mod", 0)
        ch = getattr(ev, "unicode", "") or ""
        ctrl = bool(mod & pygame.KMOD_CTRL)
        if self.stage == "copy":
            if k in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.copy_first(gui)
            elif k == pygame.K_ESCAPE:
                self.done = True
            return
        if self.confirm:
            if k == pygame.K_ESCAPE:
                self.confirm = False
            elif k in (pygame.K_RETURN, pygame.K_KP_ENTER) or (ctrl and k == pygame.K_s):
                self.press(gui, "c_save")
            return
        ed = self.editor
        if k == pygame.K_ESCAPE:
            if ed is not None and self.mode is not None and (self.mode == "partner" or ed.commanders):
                self.mode = None
                self.scroll = 0
            elif self.search:
                self.set_search("")
            else:
                self.press(gui, "done")
            return
        if ed is None:
            return
        if ctrl and k == pygame.K_z:
            self.press(gui, "redo" if mod & pygame.KMOD_SHIFT else "undo")
        elif ctrl and k == pygame.K_y:
            self.press(gui, "redo")
        elif ctrl and k == pygame.K_s:
            self.press(gui, "save")
        elif ctrl and k in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
            self.change_zoom(gui, 1)
        elif ctrl and k in (pygame.K_MINUS, pygame.K_KP_MINUS):
            self.change_zoom(gui, -1)
        elif k == pygame.K_BACKSPACE:
            self.set_search(self.search[:-1] if not ctrl else "")
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            res = self.results()
            if len(res) == 1:                                  # one card left by the search: Enter adds it
                self.add(gui, res[0]["name"])
        elif ch and ch.isprintable() and not mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT):
            self.set_search(self.search + ch)                  # typing goes to the search

    def wheel(self, gui, dy):
        if self.editor is None or self.confirm:
            return
        if pygame.key.get_mods() & pygame.KMOD_CTRL:
            self.change_zoom(gui, 1 if dy > 0 else -1)
            return
        step = int(80 * max(1.0, gui.L.fs))
        self.scroll = self.bar.clamp(self.scroll - dy * step)

    def drag_motion(self, gui, pos):
        moved = self.bar.drag(pos)
        if moved is not None:
            self.scroll = moved

    def drag_release(self, gui, pos):
        self.bar.release()

    def pan_view(self, gui, pos):
        """Round PEN1: the results drag with the pen, a finger or the mouse (a press that doesn't move still adds the card)."""
        if self.editor is None or self.confirm or not self.bar.needed or not self.results_area.collidepoint(pos) \
                or self.bar.track.collidepoint(pos):
            return None
        return panning.PanView(get=lambda: self.scroll, put=lambda v: setattr(self, "scroll", self.bar.clamp(v)))

    # ---- drawing -----------------------------------------------------------------------------------------------------------------
    def button(self, gui, rect, label, name, enabled=True, primary=False, focus=False, fkey="btn"):
        super().button(gui, rect, label, name, enabled, primary, focus, fkey)
        self.drawn_buttons.append((pygame.Rect(rect), label, name, fkey))           # every button, greyed ones too (fit tests)

    def label(self, gui, text, x, y, font, colour, anchor="topleft", room=None):
        """draw_text that records what it drew (clipped to `room` px when given) for the fit tests."""
        if room is not None:
            text = clip_text(text, font, max(10, room))
        r = draw_text(gui.screen, text, x, y, font, colour, anchor)
        w, h = font.size(text)
        rect = pygame.Rect(0, 0, w, h)
        setattr(rect, anchor, (x, y))
        self.labels.append((rect, text, font))
        return r

    def draw(self, gui):
        L = gui.L
        fs = max(1.0, L.fs)
        rect = self.panel(gui, L.W - 40, L.H - 40, real=True)
        self.tiles, self.labels, self.rects, self.drawn_buttons = [], [], {"panel": rect}, []
        self.hover = None
        self.fs, self.pad, self.gap = fs, int(14 * fs), int(8 * fs)
        self.bh = int(max(32, 38 * L.fs))
        if self.ix is None and not self.error:                 # the index is still being read (a first start: about 2-3 s)
            self.ix = card_index.get(self.runtime, wait=False)
            if self.ix is not None:
                self.make_editor(gui)
        if self.stage == "copy":
            return self.draw_copy(gui, rect)
        if self.error or self.editor is None:
            return self.draw_wait(gui, rect)
        self.draw_edit(gui, rect)
        if self.confirm:
            self.draw_confirm(gui, rect)
        elif self.hover is not None:
            self.draw_big(gui, rect, self.hover)

    def draw_wait(self, gui, rect):
        small = gui.font("small")
        self.header(gui, rect, "Deck editor")
        text, colour = (self.error, RED) if self.error else (WAIT_TEXT, DIM)
        y = rect.centery
        for ln in gfx.wrap_text(text, small, rect.w - 2 * self.pad)[:4]:
            self.label(gui, ln, rect.centerx, y, small, colour, "midtop")
            y += small.get_height() + 2
        self.footer(gui, rect, [], [("Back", "done", True, True)])

    def draw_copy(self, gui, rect):
        small, body = gui.font("small"), gui.font("body", True)
        w = min(rect.w - 2 * self.pad, int(720 * self.fs))
        lines = gfx.wrap_text(COPY_TEXT.format(name=self.entry.name), small, w - 2 * self.pad)
        h = body.get_height() + len(lines) * (small.get_height() + 2) + self.bh + 4 * self.pad
        box = pygame.Rect(rect.centerx - w // 2, rect.centery - h // 2, w, h)
        round_rect(gui.screen, box, gfx.ROW_BG, 10, 2, GOLD)
        self.rects["copy_box"] = box
        y = box.y + self.pad
        self.label(gui, "A sample deck", box.x + self.pad, y, body, GOLD, room=box.w - 2 * self.pad)
        y += body.get_height() + self.gap
        for ln in lines:
            self.label(gui, ln, box.x + self.pad, y, small, WHITE)
            y += small.get_height() + 2
        self.row_of_buttons(gui, box, [("Copy to My decks first", "copy", True), ("Cancel", "copy_cancel", False)])
        if self.message:
            self.label(gui, self.message[0], box.x + self.pad, box.bottom + self.gap, small, self.message[1],
                       room=box.w - 2 * self.pad)

    def row_of_buttons(self, gui, box, items):
        """Buttons right-aligned along the bottom of `box` (label, name, primary); small words when the big ones don't fit."""
        fkey = "btn"
        widths = [gui.button_width(t) for t, _n, _p in items]
        if sum(widths) + self.gap * (len(items) - 1) > box.w - 2 * self.pad:
            fkey = "small"
            widths = [gui.button_width(t, "small") for t, _n, _p in items]
        x = box.right - self.pad
        y = box.bottom - self.pad - self.bh
        for (label, name, primary), w in reversed(list(zip(items, widths))):
            x -= w
            r = pygame.Rect(x, y, w, self.bh)
            self.button(gui, r, label, name, True, primary, fkey=fkey)
            self.rects["btn_" + name] = r
            x -= self.gap

    def header(self, gui, rect, title):
        tf = gui.font("title", True)
        self.label(gui, title, rect.x + self.pad, rect.y + self.pad, tf, GOLD, room=rect.w // 2)
        return rect.y + self.pad + tf.get_height() + self.gap

    def footer(self, gui, rect, left, right):
        """Buttons along the bottom (label, name, enabled, primary); the "small" words when the "btn" ones don't fit.
        Returns the footer's top."""
        pad, gap = self.pad, self.gap
        items = left + right
        tiny = gui.font("tiny")
        for fkey in ("btn", "small"):
            widths = [gui.button_width(t, fkey) if name else tiny.size(t)[0] for t, name, *_ in items]
            if sum(widths) + gap * (len(items) + 1) <= rect.w - 2 * pad:
                break
        if sum(widths) + gap * (len(items) + 1) > rect.w - 2 * pad:      # still too wide: the words between buttons go
            keep = [i for i, it in enumerate(items) if it[1]]
            left = [it for it in left if it[1]]
            right = [it for it in right if it[1]]
            widths = [widths[i] for i in keep]
        y = rect.bottom - pad - self.bh
        x = rect.x + pad
        for (label, name, on, primary), w in zip(left, widths[:len(left)]):
            if not name:                                         # a caption between buttons ("Card size")
                self.label(gui, label, x, y + self.bh // 2, tiny, DIM, "midleft")
                x += w + gap
                continue
            r = pygame.Rect(x, y, w, self.bh)
            self.button(gui, r, label, name, on, primary, fkey=fkey)
            self.rects["btn_" + name] = r
            x += w + gap
        self.footer_left_end = x
        x = rect.right - pad
        for (label, name, on, primary), w in zip(right, widths[len(left):]):
            x -= w
            r = pygame.Rect(x, y, w, self.bh)
            self.button(gui, r, label, name, on, primary, fkey=fkey)
            self.rects["btn_" + name] = r
            x -= gap
        self.footer_right_start = x + gap
        self.footer_fkey = fkey
        return y

    def draw_edit(self, gui, rect):
        scr, fs, pad, gap = gui.screen, self.fs, self.pad, self.gap
        ed = self.editor
        small, smallb, tiny = gui.font("small"), gui.font("small", True), gui.font("tiny")
        title = ("Edit: " + ed.name) if ed.path else "New deck"
        tf = gui.font("title", True)
        # header: the title, then the format buttons at the right (smaller words, then none, when they don't fit)
        fmt_items = [(formats.name(k), "fmt_" + k, k == ed.fmt) for k in deck_editor.EDITABLE]
        fx_right = rect.right - pad
        fbh = int(max(26, 30 * gui.L.fs))
        fwidths = [gui.button_width(t, "small") for t, _n, _o in fmt_items]
        ftotal = sum(fwidths) + 6 * (len(fwidths) - 1)
        title_room = rect.w - 2 * pad
        if ftotal <= (rect.w - 2 * pad) * 0.55:
            x = fx_right - ftotal
            fy = rect.y + pad + (tf.get_height() - fbh) // 2
            for (label, name, on), w in zip(fmt_items, fwidths):
                r = pygame.Rect(x, fy, w, fbh)
                self.button(gui, r, label, name, True, on, fkey="small")
                self.rects["btn_" + name] = r
                x += w + 6
            title_room = fx_right - ftotal - (rect.x + pad) - gap
        self.label(gui, title, rect.x + pad, rect.y + pad, tf, GOLD, room=title_room)
        y = rect.y + pad + tf.get_height() + gap
        # the footer first (the columns end above it)
        z = self.zoom(gui)
        top = self.footer(gui, rect, [("Undo", "undo", ed.can_undo(), False), ("Redo", "redo", ed.can_redo(), False),
                                      ("Card size", None, True, False),
                                      ("−", "zoom_out", z > ZOOM_STEPS[0], False), ("+", "zoom_in", z < ZOOM_STEPS[-1], False)],
                          [("Done", "done", True, False), ("Save", "save", True, True)])
        msg_y = top - small.get_height() - int(6 * fs)
        body_bottom = msg_y - int(4 * fs)
        left_w = int((rect.w - 2 * pad) * LEFT_SHARE)
        left = pygame.Rect(rect.x + pad, y, left_w, body_bottom - y)
        right = pygame.Rect(left.right + int(16 * fs), y, rect.right - pad - left.right - int(16 * fs), body_bottom - y)
        self.rects.update(left=left, right=right)
        self.draw_search_side(gui, left)
        self.draw_deck_side(gui, right)
        # the message (or the first problem, or the hint) over the footer
        verdict, problems = self.verdict()
        if self.message:
            text, colour = self.message
        elif self.mode == "commander":
            text, colour = HINT_CMD, GOLD
        elif self.mode == "partner":
            text, colour = HINT_PARTNER.format(name=ed.commanders[0] if ed.commanders else ""), GOLD
        elif problems:
            blocking = [t for t, b in problems if b]
            text, colour = ((blocking[0], RED) if blocking else (problems[0][0] + "  (it still plays)", ORANGE))
        else:
            text, colour = HINT, DIM
        self.label(gui, text, rect.x + pad, msg_y, small, colour, room=rect.w - 2 * pad)

    def draw_search_side(self, gui, area):
        scr, fs, gap = gui.screen, self.fs, self.gap
        small, tiny = gui.font("small"), gui.font("tiny")
        # the search box
        sh = small.get_height() + int(12 * fs)
        box = pygame.Rect(area.x, area.y, area.w, sh)
        self.rects["search"] = box
        round_rect(scr, box, gfx.SEARCH_BG, 8, 2 if self.search else 1, GOLD if self.search else gfx.MENU_EDGE)
        tx = box.x + int(10 * fs)
        right = box.right - 2
        try:
            import osk
            kw = osk.button_width(gui)
            if box.w - kw > int(200 * fs):
                osk.toggle_button(self, gui, pygame.Rect(box.right - kw - 2, box.y + 2, kw, sh - 4))
                right = box.right - kw - 8
        except Exception:
            pass
        if self.search:
            clear = pygame.Rect(right - sh, box.y + 2, sh, sh - 4)
            self.button(gui, clear, "x", "clear_search", True, fkey="small")
            self.label(gui, self.search + "|", tx, box.centery, small, WHITE, "midleft", room=clear.x - tx - 8)
        else:
            hint = {"commander": "Type a commander's name", "partner": "Type a name"}.get(self.mode, "Type a card's name")
            self.label(gui, hint, tx, box.centery, small, DIM, "midleft", room=right - tx - 8)
        y = box.bottom + gap
        # the filter chips (not while choosing a commander)
        if self.mode is None:
            fh = int(max(24, 28 * gui.L.fs))
            chips = [("colour", c, "{%s}" % c if c in "WUBRG" else ("Colourless" if c == "C" else "Multi")) for c in COLOUR_FILTERS]
            chips += [("type", t, t.title()) for t in TYPE_FILTERS] + [("mv", m, m) for m in MV_FILTERS]
            if any(self.filters.values()):
                chips.append(("clear", "", "Clear"))
            fx, fy = area.x, y
            for kind, value, label in chips:
                on = value in self.filters.get(kind, ())
                w = (tiny.size(label)[0] if "{" not in label else fh) + int(12 * fs)
                if fx + w > area.right and fx > area.x:
                    fx, fy = area.x, fy + fh + 4
                r = pygame.Rect(fx, fy, w, fh)
                round_rect(scr, r, gfx.GOLD_DARK if on else gfx.ROW_BG, 6, 1, GOLD if on else gfx.ROW_EDGE)
                if "{" in label:
                    gfx.draw_rich(scr, label, r.x + (r.w - fh) // 2 + 2, r.centery, tiny, WHITE)
                else:
                    self.label(gui, label, r.centerx, r.centery, tiny, ORANGE if kind == "clear" else (WHITE if on else DIM),
                               "center")
                self.buttons.append((r, "f_clear" if kind == "clear" else f"f_{kind}_{value}"))
                fx += w + 4
            y = fy + fh + gap
            self.rects["filters"] = pygame.Rect(area.x, box.bottom + gap, area.w, y - gap - box.bottom - gap)
        res = self.results()
        what = {"commander": "commanders", "partner": "possible partners"}.get(self.mode, "cards")
        ident = self.editor.identity() if formats.has_commander(self.editor.fmt) and self.mode is None else None
        within = (" in " + ("".join("{%s}" % c for c in "WUBRG" if c in ident) or "colourless")) if ident is not None else ""
        count = f"{len(res)} {what}{within}"
        gfx.draw_rich(scr, clip_text(count, tiny, area.w), area.x, y + tiny.get_height() // 2, tiny, DIM)
        self.labels.append((pygame.Rect(area.x, y, min(area.w, tiny.size(count)[0]), tiny.get_height()), count, tiny))
        y += tiny.get_height() + 4
        rarea = pygame.Rect(area.x, y, area.w, max(20, area.bottom - y))
        self.draw_results(gui, rarea, res)

    def tile_size(self, gui, area):
        gap = int(6 * self.fs)
        bw = scrollbar.ScrollBar.width(gui.L.fs) + gap
        z = self.zoom(gui)
        w0 = int(TILE_BASE * self.fs * z)
        cap = int(area.h / 1.6 * CARD_ASPECT) if z <= 1.0 else 10 ** 6    # at 100% or less, a row and a half always shows
        w0 = max(24, min(w0, cap))
        per_row = max(1, (area.w - bw + gap) // (w0 + gap))
        w = max(24, min((area.w - bw - gap * (per_row - 1)) // per_row, int(w0 * 1.3), cap))
        return per_row, w, int(w / CARD_ASPECT), gap

    def draw_results(self, gui, area, res):
        scr = gui.screen
        self.results_area = area
        self.rects["results"] = area
        per_row, w, h, gap = self.tile_size(gui, area)
        rows = -(-len(res) // per_row) if res else 0
        content = rows * (h + gap) - (gap if rows else 0)
        self.bar.layout(area, content, self.scroll, gui.L.fs)
        self.scroll = self.bar.clamp(self.scroll)
        ed = self.editor
        prev = scr.get_clip()
        scr.set_clip(area)
        shade = None
        first = max(0, self.scroll // (h + gap)) * per_row
        last = min(len(res), (self.scroll + area.h) // (h + gap) * per_row + 2 * per_row)
        for k in range(first, last):
            c = res[k]
            r = pygame.Rect(area.x + (k % per_row) * (w + gap), area.y + (k // per_row) * (h + gap) - self.scroll, w, h)
            if r.bottom < area.y or r.y > area.bottom:
                continue
            scr.blit(card_picture(gui, c, c["name"], w, h), r)
            dim = self.mode is None and bool(ed.why_not(c["name"]))
            if dim:
                if shade is None:
                    shade = pygame.Surface((w, h), pygame.SRCALPHA)
                    shade.fill(gfx.BACKDROP + (160,))
                scr.blit(shade, r)
            have = ed.copies(c["name"])
            if have and self.mode is None:
                self.badge(gui, r, f"✓{have}" if have > 1 else "✓", GREEN)
            vis = r.clip(area)
            self.tiles.append((vis, "result", c["name"]))
            if vis.collidepoint(gui.mouse):
                self.hover = c["name"]
        scr.set_clip(prev)
        self.bar.draw(scr, gui.mouse)
        if not res:
            text = ("No card matches." if (self.search or any(self.filters.values())) else "No cards.")
            self.label(gui, text, area.centerx, area.y + 20, gui.font("tiny"), DIM, "midtop", room=area.w)

    def badge(self, gui, r, text, colour):
        tiny = gui.font("tiny", True)
        w, h = tiny.size(text)[0] + 8, tiny.get_height() + 2
        b = pygame.Rect(r.right - w - 2, r.y + 2, w, h)
        round_rect(gui.screen, b, gfx.BACKDROP, 5, 1, colour)
        draw_text(gui.screen, text, b.centerx, b.centery, tiny, colour, "center")

    def draw_deck_side(self, gui, area):
        scr, fs, gap = gui.screen, self.fs, self.gap
        ed = self.editor
        small, smallb, tiny, tinyb = gui.font("small"), gui.font("small", True), gui.font("tiny"), gui.font("tiny", True)
        y = area.y
        # the commander slot
        if formats.has_commander(ed.fmt):
            slot_h = int(min(area.h * 0.24, 150 * fs))
            ch = slot_h
            cw = int(ch * CARD_ASPECT)
            slot = pygame.Rect(area.x, y, area.w, slot_h)
            self.rects["commander"] = slot
            x = area.x
            if ed.commanders:
                for n in ed.commanders:
                    r = pygame.Rect(x, y, cw, ch)
                    scr.blit(card_picture(gui, ed.card(n), n, cw, ch), r)
                    self.tiles.append((r, "cmd", n))
                    if r.collidepoint(gui.mouse):
                        self.hover = n
                    x += cw + gap
            else:
                r = pygame.Rect(x, y, cw, ch)
                round_rect(scr, r, gfx.ROW_BG, max(3, int(cw * 0.05)), 1, gfx.ROW_EDGE)
                self.label(gui, "?", r.centerx, r.centery, gui.font("title", True), DIM, "center")
                x += cw + gap
            tx = x + gap
            room = area.right - tx
            names = " + ".join(ed.commanders) if ed.commanders else "No commander yet"
            self.label(gui, "Commander", tx, y, smallb, GOLD, room=room)
            self.label(gui, names, tx, y + smallb.get_height() + 2, small, WHITE if ed.commanders else ORANGE, room=room)
            by = y + smallb.get_height() + small.get_height() + gap
            bx = tx
            items = [("Choose" if not ed.commanders else "Change", "choose_cmd", self.mode == "commander")]
            if self.can_partner():
                items.append(("Partner", "partner", self.mode == "partner"))
            bh = int(max(26, 30 * gui.L.fs))
            for label, name, on in items:
                w = gui.button_width(label, "small")
                if bx + w > area.right:
                    break
                r = pygame.Rect(bx, by, w, bh)
                self.button(gui, r, label, name, True, on, fkey="small")
                self.rects["btn_" + name] = r
                bx += w + 6
            y = slot.bottom + gap
        # the count, the legality tag and the basics
        big = gui.font("body", True)
        total, target = ed.total(), ed.target()
        counter = ed.counter()
        ccol = GREEN if total == target else (ORANGE if total < target else (WHITE if ed.fmt == "standard" else RED))
        row_h = max(big.get_height(), int(max(24, 28 * gui.L.fs)))
        self.label(gui, counter, area.x, y + row_h // 2, big, ccol, "midleft")
        x = area.x + big.size(counter)[0] + gap
        verdict, _problems = self.verdict()
        tag = lg.label(verdict) if verdict is not None else None
        if tag:
            colour = gfx.DEFEAT if tag == "NOT LEGAL" else gfx.BTN_OFF_EDGE
            w = tinyb.size(tag)[0] + int(16 * fs)
            r = pygame.Rect(x, y + (row_h - tinyb.get_height() - 6) // 2, w, tinyb.get_height() + 6)
            round_rect(scr, r, colour, r.h // 2)
            self.label(gui, tag, r.centerx, r.centery, tinyb, WHITE, "center")
            self.rects["tag"] = r
            x = r.right + gap
        elif verdict is not None and verdict.status == "legal":
            self.label(gui, "Legal", x, y + row_h // 2, tinyb, GREEN, "midleft")
            x += tinyb.size("Legal")[0] + gap
        self.rects["counter"] = pygame.Rect(area.x, y, x - area.x, row_h)
        # basics: "- 12 Forest +" steppers, wrapping
        fh = int(max(24, 28 * gui.L.fs))
        sx, sy = x + gap, y + (row_h - fh) // 2
        basics_top = sy
        for name in ed.basic_names():
            n = ed.main.get(name, 0)
            lab = f"{n} {name}"
            w = fh + int(6 * fs) + small.size(lab)[0] + int(6 * fs) + fh
            if sx + w > area.right:
                sx, sy = area.x, sy + fh + 4
            minus = pygame.Rect(sx, sy, fh, fh)
            self.button(gui, minus, "−", f"basic-_{name}", n > 0, fkey="small")
            self.label(gui, lab, sx + fh + int(6 * fs), sy + fh // 2, small, WHITE if n else DIM, "midleft")
            plus = pygame.Rect(sx + fh + int(12 * fs) + small.size(lab)[0], sy, fh, fh)
            self.button(gui, plus, "+", f"basic+_{name}", True, fkey="small")
            self.rects[f"basic_{name}"] = pygame.Rect(sx, sy, w, fh)
            sx += w + int(12 * fs)
        y = max(y + row_h, sy + fh) + gap
        self.rects["basics"] = pygame.Rect(area.x, basics_top, area.w, y - gap - basics_top)
        cols_area = pygame.Rect(area.x, y, area.w, max(20, area.bottom - y))
        self.rects["columns"] = cols_area
        self.draw_columns(gui, cols_area)

    def draw_columns(self, gui, area):
        scr, fs = gui.screen, self.fs
        tinyb = gui.font("tiny", True)
        cols = self.deck_columns()
        names = list(cols)
        gap = int(6 * fs)
        cw = max(20, (area.w - gap * (len(names) - 1)) // len(names))
        ch = int(cw / CARD_ASPECT)
        tiny = gui.font("tiny")
        badge_h = gui.font("tiny", True).get_height() + 6
        head = tinyb.get_height() + tiny.get_height() + 6                # the column's name, its count under it
        for k, key in enumerate(names):
            x = area.x + k * (cw + gap)
            items = cols[key]
            n = sum(q for _n, q in items)
            self.label(gui, key, x, area.y, tinyb, GOLD if n else DIM, room=cw)
            if n:
                self.label(gui, f"{n} card{'s' if n != 1 else ''}" if tiny.size(f"{n} cards")[0] <= cw else str(n), x,
                           area.y + tinyb.get_height() + 2, tiny, DIM, room=cw)
            if not items:
                continue
            ch_k = min(ch, max(20, area.h - head))
            cw_k = int(ch_k * CARD_ASPECT) if ch_k < ch else cw
            room = area.h - head - ch_k
            m = len(items)
            least = badge_h if any(q > 1 for _n, q in items) else 4     # a stack's "x12" badge stays readable
            step = min(max(least, int(ch_k * 0.17)), room // max(1, m - 1)) if m > 1 else 0
            step = max(4, step)
            badges = []
            for j, (name, qty) in enumerate(items):
                r = pygame.Rect(x, area.y + head + j * step, cw_k, ch_k)
                scr.blit(card_picture(gui, self.editor.card(name), name, cw_k, ch_k), r)
                vis = pygame.Rect(r.x, r.y, cw_k, step if j < m - 1 else ch_k).clip(area)
                if qty > 1:
                    badges.append((r, f"x{qty}"))
                self.tiles.append((vis, "deck", name))
                if vis.collidepoint(gui.mouse):
                    self.hover = name
            for r, text in badges:                                      # on top of the stack, not under the next card
                self.badge(gui, r, text, GOLD)

    def draw_big(self, gui, rect, name):
        """The card under the pointer, big, on the side of the window away from it."""
        h = int(rect.h * 0.6)
        w = int(h * CARD_ASPECT)
        x = rect.x + self.pad if gui.mouse[0] > rect.centerx else rect.right - self.pad - w
        r = pygame.Rect(x, rect.y + int(rect.h * 0.18), w, h)
        gfx.shadowed(gui.screen, r, radius=max(4, int(w * 0.05)))
        gui.screen.blit(card_picture(gui, self.editor.card(name) if self.editor else None, name, w, h), r)
        self.rects["big"] = r

    def draw_confirm(self, gui, rect):
        scr = gui.screen
        shade = pygame.Surface(rect.size, pygame.SRCALPHA)
        shade.fill(gfx.BACKDROP + (200,))
        scr.blit(shade, rect)
        self.buttons = []                                      # only the three answers take clicks now
        small, body = gui.font("small"), gui.font("body", True)
        w = min(rect.w - 2 * self.pad, int(640 * self.fs))
        text = CONFIRM_TEXT.format(name=self.editor.name)
        lines = gfx.wrap_text("Leaving now would lose the changes made since the last save.", small, w - 2 * self.pad)
        h = body.get_height() + len(lines) * (small.get_height() + 2) + self.bh + 4 * self.pad
        box = pygame.Rect(rect.centerx - w // 2, rect.centery - h // 2, w, h)
        round_rect(scr, box, gfx.ROW_BG, 10, 2, GOLD)
        self.rects["confirm_box"] = box
        y = box.y + self.pad
        self.label(gui, text, box.x + self.pad, y, body, GOLD, room=box.w - 2 * self.pad)
        y += body.get_height() + self.gap
        for ln in lines:
            self.label(gui, ln, box.x + self.pad, y, small, WHITE)
            y += small.get_height() + 2
        self.row_of_buttons(gui, box, [("Keep editing", "c_keep", False), ("Discard", "c_discard", False),
                                       ("Save", "c_save", True)])
