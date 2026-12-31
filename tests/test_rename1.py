# SPDX-License-Identifier: GPL-3.0-or-later
"""Round RENAME1: rename your decks on the deck screen (Karl Shuh, 6 Nov 2026: "the ability to edit deck names").

A deck's name is its file name and its id is its path, so a rename changes the id. These tests check that the deck keeps
everything that pointed at the old id: the selection, the picks (every seat, every format, settings.json), its stats history
(the Stats page shows the old games under the new name) and the online saves; that every name Windows or the library can't
take is refused with its reason; that a sample deck is copied first; and that a failed rename changes nothing."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame

import backup
import deck_library as lib
import forge_client as fc
import forge_dialogs as dlg
import forge_menu as fmenu
import forge_table as ft
import online_save
import stats
import stats_view
from deck_importer import DeckImportError
from tests.forge_fake import StubStore
from tests.test_deck_screen import FakeLauncher, TempDecks, other_deck_text, sample_text
from tests.test_forge_table import click, frame, key

FIT_SIZES = (((1024, 640), 1.0), ((1360, 840), 2.0), ((1920, 1080), 1.0))


def start_line(gid, deck_id, name, opp=None, online=None):
    return {"t": "start", "v": 1, "id": gid, "at": 1.0, "format": "commander", "online": online, "players": 2,
            "deck": {"id": deck_id, "name": name, "commanders": ["Kinnan, Bonder Prodigy"]},
            "opponents": [{"name": "AI 1", "ai": True, "deck": opp, "commanders": ["Tymna the Weaver"]}]}


def end_line(gid, result="won"):
    return {"t": "end", "v": 1, "id": gid, "at": 2.0, "result": result, "seat": 1, "my_turns": 7, "turn": 14,
            "how": {"cause": "combat"}}


class RenameBase(TempDecks):
    def setUp(self):
        super().setUp()
        self.stats_dir = os.path.join(self.tmp, "stats")
        self.saves = os.path.join(self.tmp, "saves")
        for p in (mock.patch.object(stats, "folder", return_value=self.stats_dir),
                  mock.patch.object(ft, "SAVES_DIR", self.saves)):
            p.start()
            self.addCleanup(p.stop)
        self.a = lib.save_text("Alpha", sample_text(), self.lib, self.tmp)
        self.b = lib.save_text("Bravo", other_deck_text(), self.lib, self.tmp)
        self.settings = os.path.join(self.tmp, "settings.json")

    def gui(self, size=(1360, 840), scale=None, choice=None):
        gui = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), settings_path=self.settings, window_size=size,
                            launcher=FakeLauncher(), deck_dirs=self.dirs)
        if scale is not None:
            gui.text_scale = scale
        if choice is not None:
            gui.deck_choice = choice
        gui.open_menu()
        frame(gui, 2)
        return gui

    def focus(self, gui, entry):
        gui.menu.focus_id = entry.id
        frame(gui)

    def names(self, gui):
        return [n for _r, n in gui.menu.btns]

    def point(self, gui, name):
        return next(r for r, n in gui.menu.btns if n == name).center

    def type_name(self, gui, text):
        dlg_ = gui.modal
        dlg_.field.set("")
        for ch in text:
            key(gui, 0, 0, ch)
        return dlg_


class LibraryRenameTests(RenameBase):
    def test_the_file_is_renamed_and_the_old_one_is_gone(self):
        new, old_id = lib.rename(self.a, "Kinnan Combo", self.lib, self.tmp)
        self.assertEqual(old_id, "my_decks/Alpha.txt")
        self.assertEqual(new.id, "my_decks/Kinnan Combo.txt")
        self.assertEqual(new.name, "Kinnan Combo")
        self.assertTrue(os.path.isfile(new.path))
        self.assertFalse(os.path.exists(self.a.path))
        self.assertEqual(new.commanders, self.a.commanders)

    def test_spaces_at_the_ends_are_dropped(self):
        new, _ = lib.rename(self.a, "   Spaced   ", self.lib, self.tmp)
        self.assertEqual(new.name, "Spaced")

    def test_a_case_only_change_is_allowed(self):
        new, _ = lib.rename(self.a, "ALPHA", self.lib, self.tmp)
        self.assertEqual(new.name, "ALPHA")
        self.assertEqual(sorted(f for f in os.listdir(self.lib) if f.endswith(".txt")), ["ALPHA.txt", "Bravo.txt"])

    def test_every_refused_name_says_why(self):
        cases = {
            "": "Type a name",
            "    ": "only spaces",
            "a/b": "can't contain /",
            "a\\b": "can't contain \\",
            "what?": "can't contain ?",
            'say "hi"': 'can\'t contain "',
            "a:b": "can't contain :",
            "a*b": "can't contain *",
            "<x>": "can't contain <>",
            "a|b": "can't contain |",
            "tab\there": "control characters",
            "ends with a dot.": "end with a dot",
            "CON": "Windows keeps for itself",
            "nul.txt": "Windows keeps for itself",
            "com7": "Windows keeps for itself",
            "Lpt1.deck": "Windows keeps for itself",
            "aux ": "Windows keeps for itself",
            "x" * (lib.NAME_MAX + 1): f"{lib.NAME_MAX} at most",
            "Bravo": "already called 'Bravo'",
            "bRAVO": "already called",
        }
        for name, words in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(DeckImportError) as cm:
                    lib.rename(self.a, name, self.lib, self.tmp)
                self.assertIn(words, str(cm.exception))
                self.assertTrue(os.path.isfile(self.a.path))             # nothing moved

    def test_the_longest_allowed_name_is_accepted(self):
        new, _ = lib.rename(self.a, "y" * lib.NAME_MAX, self.lib, self.tmp)
        self.assertEqual(len(new.name), lib.NAME_MAX)

    def test_reserved_names_are_backups_own(self):
        self.assertEqual(lib.RESERVED_NAMES, backup.RESERVED_NAMES)

    def test_a_sample_deck_cant_be_renamed_in_place(self):
        sample = next(e for e in lib.list_decks(*self.dirs) if e.builtin)
        with self.assertRaises(DeckImportError) as cm:
            lib.rename(sample, "Mine now", self.lib, self.tmp)
        self.assertIn("Save a copy to My decks", str(cm.exception))
        self.assertTrue(os.path.isfile(sample.path))

    def test_a_failed_move_leaves_the_old_file(self):
        with mock.patch.object(lib.os, "replace", side_effect=PermissionError("in use")):
            with self.assertRaises(DeckImportError) as cm:
                lib.rename(self.a, "Gamma", self.lib, self.tmp)
        self.assertIn("in use", str(cm.exception))
        self.assertTrue(os.path.isfile(self.a.path))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "Gamma.txt")))

    def test_replace_id_reaches_every_seat_and_format(self):
        choice = {"mine": "my_decks/Alpha.txt", "opps": ["my_decks/Alpha.txt", None, "random"], "count": 2,
                  "opp": "my_decks/Alpha.txt", "format": "commander",
                  "formats": {"commander": {"mine": "x", "opps": [None, "my_decks/Alpha.txt"]},
                              "brawl": {"mine": "my_decks/Alpha.txt", "opps": []}}}
        out = lib.replace_id(choice, "my_decks/Alpha.txt", "my_decks/New.txt")
        self.assertNotIn("my_decks/Alpha.txt", json.dumps(out))
        self.assertEqual(out["opps"], ["my_decks/New.txt", None, "random"])
        self.assertEqual(out["formats"]["brawl"]["mine"], "my_decks/New.txt")
        self.assertEqual(out["formats"]["commander"]["mine"], "x")


class StatsRenameTests(RenameBase):
    def write(self, *lines):
        os.makedirs(self.stats_dir, exist_ok=True)
        with open(stats.stats_path(self.stats_dir), "a", encoding="utf-8") as f:
            for obj in lines:
                f.write(json.dumps(obj) + "\n")

    def test_old_games_follow_the_rename(self):
        self.write(start_line("g1", "my_decks/Alpha.txt", "Alpha"), end_line("g1"))
        self.assertTrue(stats.note_rename("my_decks/Alpha.txt", "my_decks/Zed.txt", "Zed", self.stats_dir))
        games = stats.load(self.stats_dir)
        self.assertEqual(stats.deck_key(games[0]["start"]), "my_decks/Zed.txt")
        s = stats.summarize(games, "my_decks/Zed.txt")
        self.assertEqual((s["won"], s["name"]), (1, "Zed"))
        self.assertEqual(stats.summarize(games, "my_decks/Alpha.txt")["games"], 0)

    def test_a_new_deck_that_takes_the_old_name_starts_with_no_history(self):
        self.write(start_line("g1", "my_decks/Alpha.txt", "Alpha"), end_line("g1"))
        stats.note_rename("my_decks/Alpha.txt", "my_decks/Zed.txt", "Zed", self.stats_dir)
        self.write(start_line("g2", "my_decks/Alpha.txt", "Alpha"), end_line("g2", "lost"))
        games = stats.load(self.stats_dir)
        self.assertEqual(stats.summarize(games, "my_decks/Zed.txt")["won"], 1)
        alpha = stats.summarize(games, "my_decks/Alpha.txt")
        self.assertEqual((alpha["games"], alpha["lost"]), (1, 1))

    def test_renames_chain(self):
        self.write(start_line("g1", "my_decks/Alpha.txt", "Alpha"), end_line("g1"))
        stats.note_rename("my_decks/Alpha.txt", "my_decks/B.txt", "B", self.stats_dir)
        stats.note_rename("my_decks/B.txt", "my_decks/C.txt", "C", self.stats_dir)
        self.assertEqual(stats.summarize(stats.load(self.stats_dir), "my_decks/C.txt")["won"], 1)

    def test_an_ai_seats_deck_follows_too(self):
        self.write(start_line("g1", "my_decks/Bravo.txt", "Bravo", opp={"id": "my_decks/Alpha.txt", "name": "Alpha"}),
                   end_line("g1"))
        stats.note_rename("my_decks/Alpha.txt", "my_decks/Zed.txt", "Zed", self.stats_dir)
        s = stats.summarize(stats.load(self.stats_dir), "my_decks/Bravo.txt")
        self.assertEqual(dict(s["opponents"]), {"Zed": [1, 0, 0]})

    def test_a_game_in_progress_when_renamed_ends_under_the_new_name(self):
        self.write(start_line("g1", "my_decks/Alpha.txt", "Alpha"))
        stats.note_rename("my_decks/Alpha.txt", "my_decks/Zed.txt", "Zed", self.stats_dir)
        self.write(end_line("g1"))
        self.assertEqual(stats.summarize(stats.load(self.stats_dir), "my_decks/Zed.txt")["won"], 1)

    def test_an_old_file_without_rename_lines_loads_as_before(self):
        self.write(start_line("g1", "my_decks/Alpha.txt", "Alpha"), end_line("g1"),
                   start_line("g2", "my_decks/Bravo.txt", "Bravo"), end_line("g2", "lost"))
        games = stats.load(self.stats_dir)
        self.assertEqual([stats.deck_key(g["start"]) for g in games], ["my_decks/Alpha.txt", "my_decks/Bravo.txt"])
        self.assertEqual(games[0]["start"], start_line("g1", "my_decks/Alpha.txt", "Alpha"))

    def test_a_rename_line_has_no_id_so_older_copies_skip_it(self):
        stats.note_rename("my_decks/Alpha.txt", "my_decks/Zed.txt", "Zed", self.stats_dir)
        with open(stats.stats_path(self.stats_dir), encoding="utf-8") as f:
            obj = json.loads(f.readline())
        self.assertEqual((obj["t"], obj["from"], obj["to"]), ("rename", "my_decks/Alpha.txt", "my_decks/Zed.txt"))
        self.assertNotIn("id", obj)

    def test_nothing_written_for_no_change(self):
        self.assertFalse(stats.note_rename("a", "a", "A", self.stats_dir))
        self.assertFalse(os.path.exists(stats.stats_path(self.stats_dir)))


class DeckScreenRenameTests(RenameBase):
    def test_rename_through_the_screen_keeps_selection_picks_settings_and_stats(self):
        stats.append(start_line("g1", self.a.id, "Alpha"), self.stats_dir)
        stats.append(end_line("g1"), self.stats_dir)
        choice = {"mine": self.a.id, "opps": [self.a.id, None, None], "count": 1, "format": "commander",
                  "formats": {"commander": {"mine": self.a.id, "opps": [self.a.id], "count": 1}}}
        gui = self.gui(choice=choice)
        gui.menu.opps = [self.a.id, None, None]
        self.focus(gui, self.a)
        self.assertIn("rename", self.names(gui))
        click(gui, self.point(gui, "rename"))
        self.assertIsInstance(gui.modal, fmenu.RenameDialog)
        self.assertEqual(gui.modal.field.text, "Alpha")
        self.type_name(gui, "Zulu Kinnan")
        key(gui, pygame.K_RETURN)
        self.assertIsNone(gui.modal)
        new_id = "my_decks/Zulu Kinnan.txt"
        m = gui.menu
        self.assertEqual((m.focus_id, m.mine_id, m.opps[0]), (new_id, new_id, new_id))
        self.assertEqual([e.name for e in m.visible() if not e.builtin], ["Bravo", "Zulu Kinnan"])     # re-sorted
        with open(self.settings, encoding="utf-8") as f:
            saved = json.load(f)["decks"]
        self.assertNotIn(self.a.id, json.dumps(saved))
        self.assertEqual(saved["mine"], new_id)
        self.assertEqual(saved["formats"]["commander"]["opps"][0], new_id)
        self.assertNotIn(self.a.id, json.dumps(m.choice()))
        page = stats_view.StatsPage(m.entry(new_id), where=self.stats_dir)
        loc = stats.summarize(page.games, new_id)
        self.assertEqual((loc["won"], loc["name"]), (1, "Zulu Kinnan"))
        self.assertIn("Renamed 'Alpha' to 'Zulu Kinnan'", m.message[0])
        frame(gui, 2)
        self.assertTrue(any(e.id == new_id for _r, e in m.rows))           # the renamed deck is drawn in the list

    def test_f2_opens_the_box_and_esc_leaves_the_name(self):
        gui = self.gui()
        self.focus(gui, self.a)
        key(gui, pygame.K_F2)
        self.assertIsInstance(gui.modal, fmenu.RenameDialog)
        self.type_name(gui, "Something else")
        key(gui, pygame.K_ESCAPE)
        self.assertIsNone(gui.modal)
        self.assertTrue(os.path.isfile(self.a.path))
        self.assertEqual(gui.menu.focus_id, self.a.id)

    def test_a_refused_name_keeps_the_box_open_and_says_why(self):
        gui = self.gui()
        self.focus(gui, self.a)
        key(gui, pygame.K_F2)
        d = self.type_name(gui, "LPT3")
        key(gui, pygame.K_RETURN)
        self.assertIs(gui.modal, d)
        self.assertIn("Windows keeps for itself", d.message)
        self.assertTrue(os.path.isfile(self.a.path))
        key(gui, 0, 0, "x")                                              # typing clears the message
        self.assertIsNone(d.message)

    def test_a_sample_deck_offers_a_copy_and_renames_the_copy(self):
        gui = self.gui()
        sample = next(e for e in gui.menu.entries if e.builtin)
        self.focus(gui, sample)
        click(gui, self.point(gui, "rename"))
        self.assertIsInstance(gui.modal, dlg.QuestionDialog)
        gui.modal.answer(True)
        self.assertIsInstance(gui.modal, fmenu.RenameDialog)
        self.assertFalse(gui.modal.entry.builtin)
        self.type_name(gui, "My Kinnan")
        key(gui, pygame.K_RETURN)
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "My Kinnan.txt")))
        self.assertTrue(os.path.isfile(sample.path))                     # the sample itself is untouched
        self.assertEqual(gui.menu.focus_id, "my_decks/My Kinnan.txt")

    def test_a_failed_move_leaves_the_file_settings_and_stats_alone(self):
        choice = {"mine": self.a.id, "opps": [None, None, None], "count": 1, "format": "commander"}
        gui = self.gui(choice=choice)
        gui.save_settings()
        with open(self.settings, encoding="utf-8") as f:
            before = f.read()
        self.focus(gui, self.a)
        key(gui, pygame.K_F2)
        d = self.type_name(gui, "Gamma")
        with mock.patch.object(lib.os, "replace", side_effect=OSError("disk full")):
            key(gui, pygame.K_RETURN)
        self.assertIs(gui.modal, d)
        self.assertIn("disk full", d.message)
        self.assertTrue(os.path.isfile(self.a.path))
        with open(self.settings, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(gui.menu.mine_id, self.a.id)
        self.assertFalse(os.path.exists(stats.stats_path(self.stats_dir)))

    def test_an_online_save_follows_the_rename(self):
        folder = online_save.new_folder(self.saves)
        online_save.start(folder, {"stats_deck": {"id": self.a.id, "name": "Alpha"}}, {})
        gui = self.gui()
        self.focus(gui, self.a)
        key(gui, pygame.K_F2)
        self.type_name(gui, "Online One")
        key(gui, pygame.K_RETURN)
        self.assertEqual(online_save.read_meta(folder)["stats_deck"], {"id": "my_decks/Online One.txt", "name": "Online One"})

    def test_a_search_that_hides_the_new_name_is_cleared(self):
        gui = self.gui()
        gui.menu.set_search("alp")
        self.focus(gui, self.a)
        gui.menu.rename(gui, self.a, "Quebec")
        self.assertEqual(gui.menu.search, "")
        self.assertIn("my_decks/Quebec.txt", [e.id for e in gui.menu.visible()])


class FitTests(RenameBase):
    def test_the_button_and_the_box_fit(self):
        for size, scale in FIT_SIZES:
            with self.subTest(size=size, scale=scale):
                gui = self.gui(size, scale)
                self.focus(gui, self.a)
                rects = {n: r for r, n in gui.menu.btns}
                self.assertIn("rename", rects)
                r = rects["rename"]
                self.assertTrue(gui.screen.get_rect().contains(r), r)
                for other in ("import", "remove", "card_art", "stats"):
                    if other in rects:
                        self.assertFalse(r.colliderect(rects[other]), (other, rects[other]))
                if SHOTS:
                    pygame.image.save(gui.screen, os.path.join(SHOTS, f"deckscreen_{size[0]}x{size[1]}_{int(scale * 100)}.png"))
                key(gui, pygame.K_F2)
                d = gui.modal
                frame(gui, 1)
                self.assertTrue(gui.screen.get_rect().contains(d.rect))
                for rr, name in d.buttons:
                    self.assertTrue(d.rect.contains(rr), (name, rr, d.rect))
                d.message = lib.rename_problem("nul", self.a, self.lib)        # the longest message, drawn too
                frame(gui, 1)
                self.assertTrue(gui.screen.get_rect().contains(d.rect))
                pygame.image.save(gui.screen, os.path.join(SHOTS, f"rename_{size[0]}x{size[1]}_{int(scale * 100)}.png")) \
                    if SHOTS else None
                key(gui, pygame.K_ESCAPE)


    def test_no_button_the_screen_showed_before_is_pushed_out(self):
        """main (0.28.53.17) showed these footer buttons at these sizes; Rename joins them and drops none."""
        four, three = {"import", "remove", "card_art", "stats"}, {"import", "remove", "card_art"}
        before = {((1024, 640), 1.0): four, ((1360, 840), 1.0): four, ((1360, 840), 2.0): three, ((1280, 720), 1.25): four,
                  ((1100, 700), 2.0): three, ((1920, 1080), 1.0): four, ((1920, 1080), 2.0): three, ((4096, 1949), 1.75): four}
        for (size, scale), had in before.items():
            with self.subTest(size=size, scale=scale):
                gui = self.gui(size, scale)
                self.focus(gui, self.a)
                rects = {n: r for r, n in gui.menu.btns if n in four | {"rename"}}
                self.assertLessEqual(had | {"rename"}, set(rects))
                for n, r in rects.items():
                    self.assertTrue(gui.screen.get_rect().contains(r), n)
                    self.assertLessEqual(r.right, gui.menu.search_rect.right + 2, n)       # inside the Deck library card
                ordered = sorted(rects.values(), key=lambda r: r.x)
                for left, right in zip(ordered, ordered[1:]):
                    self.assertLessEqual(left.right, right.x)


SHOTS = os.environ.get("RENAME1_SHOTS")

if __name__ == "__main__":
    unittest.main()
