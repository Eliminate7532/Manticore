# SPDX-License-Identifier: GPL-3.0-or-later
"""Round EDIT2: the Commander deck editor's window (deck_edit_screen.py) and the deck screen's New deck / Edit buttons.

  FlowTests     through the real table (headless): a new deck from nothing to 100 cards with a commander, saved and chosen; a sample
                deck copied to My decks first, edited and saved (the sample untouched); the unsaved-changes question; deck cards
                taken out (all copies, or one); undo / redo / save keys; Standard has no commander slot; the hover picture
  ScrollTests   the results scroll by dragging (pen, finger or mouse), the wheel and the scroll bar - and a drag adds nothing
  FitTests      every size of the brief: nothing outside the window, no clipped label, no two buttons overlapping, the regions
                apart - the rects recorded in checkpoint/edit2_rects.json when EDIT2_RECORD is set
  LiveTests     the saved deck starts a real game in Forge (its commander in the command zone)
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import pygame  # noqa: E402

import card_index  # noqa: E402
import deck_edit_screen as des  # noqa: E402
import deck_library as lib  # noqa: E402
import forge_client as fc  # noqa: E402
import forge_table as ft  # noqa: E402
from tests import live  # noqa: E402
from tests.forge_fake import StubStore  # noqa: E402
from tests.test_cd2 import DraftLauncher  # noqa: E402
from tests.test_forge_table import click, frame, key  # noqa: E402

SIZES = (((1024, 640), 1.0), ((1360, 840), 2.0), ((1920, 1080), 1.0), ((2736, 1824), 2.0), ((4096, 2019), 1.75))
GORECLAW = "Goreclaw, Terror of Qal Sisma"
GREEN_CARDS = ("Llanowar Elves", "Elvish Mystic", "Cultivate", "Rampant Growth", "Beast Within", "Craterhoof Behemoth",
               "Sol Ring", "Kodama's Reach", "Harmonize", "Garruk's Uprising")
_IX = None


def index():
    global _IX
    if _IX is None:
        _IX = card_index.get()
    return _IX


def have_runtime():
    return os.path.isdir(os.path.join(card_index.default_runtime(), "res", "cardsfolder"))


def motion(g, pos, held=False):
    g.handle_event(pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(1 if held else 0, 0, 0)))


def type_text(g, text):
    for ch in text:
        key(g, pygame.K_a, unicode=ch)


@unittest.skipUnless(have_runtime(), "needs forge_runtime (python setup_forge.py)")
class Base(unittest.TestCase):
    size, scale = (1360, 840), 1.0

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edit2_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lib = os.path.join(self.tmp, "my_decks")
        self.samples = os.path.join(self.tmp, "sample_decks")
        os.makedirs(self.samples)
        shutil.copy(os.path.join(BASE, "sample_decks", "stompy_goreclaw.txt"), self.samples)
        shutil.copy(os.path.join(BASE, "sample_decks", "brawl_krenko.txt"), self.samples)
        self.dirs = (self.lib, self.samples, self.tmp)
        index()

    def gui(self, size=None, scale=None, launcher=None):
        g = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), settings_path=None, window_size=size or self.size,
                          launcher=launcher or DraftLauncher(), deck_dirs=self.dirs)
        g.text_scale = scale or self.scale
        self.addCleanup(self.close, g)
        frame(g, 2)
        if g.menu is None:
            g.open_menu()
            frame(g, 2)
        self.assertIsNotNone(g.menu)
        return g

    @staticmethod
    def close(g):
        with mock.patch.object(ft.pygame, "quit"):
            g.shutdown()

    @staticmethod
    def btn(win, name):
        return next(r for r, n in win.buttons if n == name).center

    def open_new(self, g):
        click(g, g.menu.edit_rects["new_deck"].center)
        self.assertIsInstance(g.modal, des.EditorWindow)
        frame(g, 2)
        return g.modal

    def tile(self, win, name, where="result"):
        return next(r for r, w, n in win.tiles if w == where and n == name)

    def search_and_add(self, g, win, name):
        """Type the card's name, click its tile, clear the search (Esc) - the way a player adds a card."""
        type_text(g, name.lower())
        click(g, self.tile(win, name).center)
        key(g, pygame.K_ESCAPE)                               # clears the search (it never closes the window while text is there)

    def goreclaw_deck(self, g, win, extra=GREEN_CARDS):
        self.assertEqual(win.mode, "commander")
        self.search_and_add(g, win, GORECLAW)
        self.assertEqual(win.editor.commanders, [GORECLAW])
        self.assertIsNone(win.mode)
        for n in extra:
            self.search_and_add(g, win, n)
        return win


class FlowTests(Base):
    def test_a_new_deck_from_nothing_to_100_with_a_commander_saved_and_chosen(self):
        g = self.gui()
        win = self.open_new(g)
        self.assertEqual(win.editor.counter(), "0 / 100")
        self.goreclaw_deck(g, win)
        self.assertEqual(win.editor.total(), 1 + len(GREEN_CARDS))
        forest = self.btn(win, "basic+_Forest")
        while win.editor.total() < 100:
            click(g, forest)
            forest = self.btn(win, "basic+_Forest")
        self.assertEqual(win.editor.counter(), "100 / 100")
        verdict, problems = win.verdict()
        self.assertNotEqual(verdict.status, "not_legal", problems)          # offline: "unchecked" (card pool), never NOT LEGAL
        self.assertEqual(verdict.issues, [])
        self.assertFalse([t for t, b in problems if b])
        click(g, self.btn(win, "save"))
        saved = os.path.join(self.lib, "Goreclaw.txt")
        self.assertTrue(os.path.exists(saved), os.listdir(self.lib) if os.path.isdir(self.lib) else "no folder")
        e = lib.DeckEntry(saved, "Goreclaw", False, self.tmp).load()
        self.assertEqual(e.commanders, [GORECLAW])
        self.assertEqual(len(e.deck), 99)
        self.assertEqual(e.deck.count("Forest"), 99 - len(GREEN_CARDS))
        click(g, self.btn(win, "done"))
        self.assertIsNone(g.modal)
        self.assertEqual(g.menu.mine_id, e.id)                               # back on the deck screen, the deck chosen
        self.assertEqual(g.menu.focus_id, e.id)

    def test_a_sample_is_copied_to_my_decks_first_then_edited_and_saved(self):
        g = self.gui()
        sample = os.path.join(self.samples, "stompy_goreclaw.txt")
        with open(sample, "rb") as f:
            before = f.read()
        menu = g.menu
        menu.focus_id = next(e.id for e in menu.entries if e.path == sample)
        frame(g, 2)
        click(g, menu.edit_rects["edit_deck"].center)
        win = g.modal
        self.assertIsInstance(win, des.EditorWindow)
        self.assertEqual(win.stage, "copy")
        self.assertIsNone(win.editor)                                        # nothing is edited before the copy
        self.assertIn("copy", [n for _r, n in win.buttons])
        click(g, self.btn(win, "copy"))
        self.assertEqual(win.stage, "edit")
        ed = win.editor
        self.assertFalse(ed.builtin)                                          # the copy-first rule: the copy is what is edited
        self.assertEqual(os.path.dirname(os.path.abspath(ed.path)), os.path.abspath(self.lib))
        copies = os.listdir(self.lib)
        self.assertEqual(len(copies), 1)
        victim = next(n for n in ed.main if n not in ("Forest", "Mountain"))
        click(g, self.tile(win, victim, "deck").center)
        self.assertNotIn(victim, ed.main)
        self.assertEqual(ed.counter(), "99 / 100")
        self.search_and_add(g, win, "Harmonize" if "Harmonize" not in ed.main else "Kodama's Reach")
        self.assertEqual(ed.counter(), "100 / 100")
        click(g, self.btn(win, "save"))
        self.assertEqual(os.listdir(self.lib), copies)                       # written back to the copy, no second file
        with open(sample, "rb") as f:
            self.assertEqual(f.read(), before)                               # the sample is never written
        e = lib.DeckEntry(os.path.join(self.lib, copies[0]), copies[0][:-4], False, self.tmp).load()
        self.assertNotIn(victim, e.deck)
        click(g, self.btn(win, "done"))
        self.assertIsNone(g.modal)
        self.assertEqual(g.menu.mine_id, e.id)

    def test_cancel_on_the_copy_question_writes_nothing(self):
        g = self.gui()
        menu = g.menu
        menu.focus_id = next(e.id for e in menu.entries if e.builtin and e.format == "commander")
        frame(g, 2)
        click(g, menu.edit_rects["edit_deck"].center)
        click(g, self.btn(g.modal, "copy_cancel"))
        self.assertIsNone(g.modal)
        self.assertFalse(os.path.isdir(self.lib) and os.listdir(self.lib))

    def test_unsaved_changes_ask_save_discard_or_keep_editing(self):
        g = self.gui()
        win = self.open_new(g)
        self.goreclaw_deck(g, win, extra=("Sol Ring",))
        key(g, pygame.K_ESCAPE)
        self.assertTrue(win.confirm)
        self.assertEqual(sorted(n for _r, n in win.buttons), ["c_discard", "c_keep", "c_save"])   # only the three answers
        click(g, self.btn(win, "c_keep"))
        self.assertFalse(win.confirm)
        self.assertIs(g.modal, win)
        click(g, self.btn(win, "done"))
        self.assertTrue(win.confirm)
        click(g, self.btn(win, "c_discard"))
        self.assertIsNone(g.modal)
        self.assertFalse(os.path.isdir(self.lib) and os.listdir(self.lib))  # discarded: nothing written
        win = self.open_new(g)                                               # ... and Save from the question writes and closes
        self.goreclaw_deck(g, win, extra=("Sol Ring",))
        click(g, self.btn(win, "done"))
        click(g, self.btn(win, "c_save"))
        self.assertIsNone(g.modal)
        self.assertEqual(os.listdir(self.lib), ["Goreclaw.txt"])

    def test_no_question_without_changes(self):
        g = self.gui()
        win = self.open_new(g)
        key(g, pygame.K_ESCAPE)                                              # leaves "choose a commander"? no commander: closes
        self.assertIsNone(g.modal)

    def test_deck_cards_click_takes_all_right_click_or_ctrl_one(self):
        g = self.gui()
        win = self.open_new(g)
        self.goreclaw_deck(g, win, extra=())
        for _ in range(5):
            click(g, self.btn(win, "basic+_Forest"))
        self.assertEqual(win.editor.main["Forest"], 5)
        click(g, self.tile(win, "Forest", "deck").center, button=3)
        self.assertEqual(win.editor.main["Forest"], 4)
        with mock.patch.object(pygame.key, "get_mods", return_value=pygame.KMOD_LCTRL):
            click(g, self.tile(win, "Forest", "deck").center)
        self.assertEqual(win.editor.main["Forest"], 3)
        click(g, self.tile(win, "Forest", "deck").center)
        self.assertNotIn("Forest", win.editor.main)

    def test_off_colour_cards_are_not_offered_and_a_second_copy_says_why(self):
        g = self.gui()
        win = self.open_new(g)
        self.goreclaw_deck(g, win, extra=("Sol Ring",))
        type_text(g, "lightning bolt")
        self.assertFalse([t for t in win.tiles if t[1] == "result"])        # red: outside Goreclaw's colours
        key(g, pygame.K_ESCAPE)
        type_text(g, "sol ring")
        click(g, self.tile(win, "Sol Ring").center)
        self.assertEqual(win.editor.main["Sol Ring"], 1)
        self.assertIn("Only one copy", win.message[0])

    def test_undo_redo_and_save_keys(self):
        g = self.gui()
        win = self.open_new(g)
        self.goreclaw_deck(g, win, extra=("Sol Ring",))
        key(g, pygame.K_z, mod=pygame.KMOD_LCTRL)
        self.assertNotIn("Sol Ring", win.editor.main)
        key(g, pygame.K_y, mod=pygame.KMOD_LCTRL)
        self.assertIn("Sol Ring", win.editor.main)
        key(g, pygame.K_s, mod=pygame.KMOD_LCTRL)
        self.assertEqual(os.listdir(self.lib), ["Goreclaw.txt"])
        self.assertFalse(win.editor.changed)

    def test_partner_mode_offers_only_possible_partners(self):
        g = self.gui()
        win = self.open_new(g)
        self.search_and_add(g, win, "Thrasios, Triton Hero")
        self.assertIn("partner", [n for _r, n in win.buttons])
        click(g, self.btn(win, "partner"))
        self.assertEqual(win.mode, "partner")
        names = [c["name"] for c in win.results()]
        self.assertIn("Tymna the Weaver", names)
        self.assertNotIn(GORECLAW, names)
        self.search_and_add(g, win, "Tymna the Weaver")
        self.assertEqual(win.editor.commanders, ["Thrasios, Triton Hero", "Tymna the Weaver"])

    def test_standard_has_no_commander_slot_and_counts_to_60(self):
        g = self.gui()
        win = self.open_new(g)
        click(g, self.btn(win, "fmt_standard"))
        self.assertEqual(win.editor.fmt, "standard")
        self.assertIsNone(win.mode)
        self.assertNotIn("commander", win.rects)
        self.assertEqual(win.editor.counter(), "0 / 60")

    def test_hover_shows_the_big_picture(self):
        g = self.gui()
        win = self.open_new(g)
        r = win.tiles[0][0]
        motion(g, r.center)
        frame(g)
        self.assertIn("big", win.rects)
        big = win.rects["big"]
        self.assertFalse(big.collidepoint(r.center))                        # on the side away from the pointer

    def test_card_size_buttons_change_the_tiles(self):
        g = self.gui()
        win = self.open_new(g)
        w0 = win.tiles[0][0].w
        click(g, self.btn(win, "zoom_in"))
        click(g, self.btn(win, "zoom_in"))
        self.assertGreater(win.tiles[0][0].w, w0)


class ScrollTests(Base):
    def test_the_results_drag_and_a_drag_adds_nothing(self):
        g = self.gui()
        win = self.open_new(g)
        self.assertTrue(win.bar.needed)
        area = win.results_area
        start = (area.centerx - 40, area.bottom - 20)
        before = dict(win.editor.main), list(win.editor.commanders)
        g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=start, button=1))
        for dy in range(0, 200, 20):
            motion(g, (start[0], start[1] - dy), held=True)
        g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=(start[0], start[1] - 200), button=1))
        frame(g)
        self.assertGreater(win.scroll, 100)
        self.assertEqual((dict(win.editor.main), list(win.editor.commanders)), before)   # a drag is not a click
        self.assertEqual(win.mode, "commander")

    def test_the_wheel_and_the_scroll_bar(self):
        g = self.gui()
        win = self.open_new(g)
        g.mouse = win.results_area.center
        g.handle_event(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=-2))
        frame(g)
        self.assertGreater(win.scroll, 0)
        s = win.scroll
        track = win.bar.track
        click(g, (track.centerx, track.bottom - 3))                          # the groove below the handle: a page down
        self.assertGreater(win.scroll, s)


class FitTests(Base):
    """Every size of the brief, with a full deck, the copy question and the save question."""

    def check_frame(self, g, win, where):
        panel = win.rects["panel"]
        screen = g.screen.get_rect()
        self.assertTrue(screen.contains(panel), where)
        for r, text, _font in win.labels:
            self.assertTrue(panel.contains(r), f"{where}: label {text!r} {r} outside {panel}")
            self.assertFalse(text.endswith("..."), f"{where}: clipped label {text!r}")
        btns = [(r, n) for r, n in win.buttons]
        for i, (a, na) in enumerate(btns):
            self.assertTrue(panel.contains(a), f"{where}: button {na} {a} outside")
            for b, nb in btns[i + 1:]:
                if not (na.startswith("f_") and nb.startswith("f_")):
                    self.assertFalse(a.colliderect(b), f"{where}: {na} {a} overlaps {nb} {b}")
        for r, label, name, fkey in win.drawn_buttons:
            if name.startswith("f_") or name == "keyboard" or name == "clear_search":
                continue
            self.assertLessEqual(g.ui_font(fkey, True).size(label)[0] + 4, r.w,
                                 f"{where}: {label!r} wider than its button")
            self.assertTrue(panel.contains(r), f"{where}: button {name} outside")
        return btns

    def test_every_size(self):
        record = {}
        for size, scale in SIZES:
            with self.subTest(size=size, scale=scale):
                g = self.gui(size, scale)
                where = f"{size[0]}x{size[1]} @{int(scale * 100)}%"
                # the deck screen's two new buttons
                lr = g.menu.edit_rects
                self.assertEqual(set(lr), {"new_deck", "edit_deck"}, where)
                others = [r for r, n in g.menu.btns if n not in ("new_deck", "edit_deck")]
                for r in lr.values():
                    self.assertTrue(g.screen.get_rect().contains(r), where)
                    self.assertFalse(any(r.colliderect(o) for o in others), where)
                self.assertGreaterEqual(lr["new_deck"].w, g.button_width(des_menu_label("new_deck"), "small"), where)
                win = self.open_new(g)
                self.goreclaw_deck(g, win, extra=GREEN_CARDS[:6])
                for _ in range(20):
                    win.editor.step_basic("Forest", 1)
                g.mouse = win.results_area.center
                frame(g, 2)
                self.check_frame(g, win, where + " editor")
                r = win.rects
                self.assertFalse(r["left"].colliderect(r["right"]), where)
                for part in ("results", "columns", "commander", "counter"):
                    for b in ("btn_save", "btn_done", "btn_undo"):
                        self.assertFalse(r[part].colliderect(r[b]), f"{where}: {part} / {b}")
                self.assertLessEqual(r["columns"].bottom, r["btn_save"].y, where)
                self.assertGreaterEqual(r["results"].h, 3 * win.tile_size(g, r["results"])[2] // 2, where)   # 1.5 rows at least
                record[where] = {k: list(v) for k, v in r.items()}
                g.mouse = (-1, -1)
                key(g, pygame.K_ESCAPE)
                self.assertTrue(win.confirm)
                self.check_frame(g, win, where + " question")
                click(g, self.btn(win, "c_discard"))
                sample = next(e for e in g.menu.entries if e.builtin and e.format == "commander")
                g.menu.focus_id = sample.id
                frame(g)
                click(g, g.menu.edit_rects["edit_deck"].center)
                self.check_frame(g, g.modal, where + " copy")
                click(g, self.btn(g.modal, "copy_cancel"))
        if os.environ.get("EDIT2_RECORD"):
            os.makedirs(os.path.join(BASE, "checkpoint"), exist_ok=True)
            with open(os.path.join(BASE, "checkpoint", "edit2_rects.json"), "w", encoding="utf-8") as f:
                json.dump(record, f, indent=1)


def des_menu_label(name):
    import forge_menu
    return forge_menu.NEW_LABEL if name == "new_deck" else forge_menu.EDIT_LABEL


@unittest.skipUnless(live.live_enabled(), "needs Java and forge_runtime")
class LiveTests(Base):
    def test_the_saved_deck_starts_a_real_game(self):
        fc.sync_bridge()
        g = self.gui(launcher=ft.Launcher(None, "Tester", seed=4321))
        win = self.open_new(g)
        self.goreclaw_deck(g, win)
        while win.editor.total() < 100:
            win.editor.step_basic("Forest", 1)
        click(g, self.btn(win, "save"))
        click(g, self.btn(win, "done"))
        self.assertIsNone(g.modal)
        menu = g.menu
        self.assertEqual(menu.mine.name, "Goreclaw")
        menu.count = 1
        menu.opps = [None, None, None]                                        # the AI plays the same deck
        menu.start(g)
        t0 = time.time()
        while time.time() - t0 < 180:
            g.tick(time.monotonic())
            g.vs = None
            s = g.session
            self.assertFalse(s.fatal, s.fatal)
            st = g.state or {}
            me = next((p for p in st.get("players", []) if p.get("id") == st.get("me")), None)
            if me and st.get("prompt", {}).get("message"):
                cmd = [c.get("name") for c in me["zones"].get("command", [])]
                self.assertIn(GORECLAW, cmd)
                self.assertEqual(me["life"], 40)
                self.assertEqual(me["handCount"] + me["libraryCount"], 99)
                return
            time.sleep(0.05)
        self.fail("the game never started")


if __name__ == "__main__":
    unittest.main()
