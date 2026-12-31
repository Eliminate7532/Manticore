# SPDX-License-Identifier: GPL-3.0-or-later
"""Round RANDOM-MINE (Karl Shuh, 6 Nov 2026: "I would like the ability to select a random deck not just for the AI but for myself
as well"): YOUR DECK has a Random button like the AI seats (round 27b). Driven headlessly; one live game with real Forge."""
import json
import os
import random
import shutil
import sys
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame

import deck_library as lib
import forge_menu as fmenu
import tests.live as live
from tests.test_deck_screen import TempDecks
from tests.test_forge_table import click, frame
from tests.test_round27b import deck_text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIZES = (((1024, 640), 1.0), ((1360, 840), 2.0), ((1920, 1080), 1.0), ((4096, 2019), 1.75))


class RandomMineTests(TempDecks):
    def setUp(self):
        super().setUp()
        for name, commander in (("Elves", "Lathril, Blade of the Elves"), ("Tokens", "Adeline, Resplendent Cathar"),
                                ("Sac", "Teysa Karlov")):
            lib.save_text(name, deck_text(commander), self.lib, self.tmp)
        with open(os.path.join(self.lib, "Broken.txt"), "w") as f:      # can't start: no commander (a blocking problem)
            f.write("1 Sol Ring\n1 Forest\n")
        shutil.copy(os.path.join(ROOT, "sample_decks", "standard_red_aggro.txt"), self.samples)   # another format

    def menu(self, **choice):
        return fmenu.DeckMenu(lib.list_decks(*self.dirs), choice or None, dirs=self.dirs)

    def commander_ids(self, m):
        return {e.id for e in m.in_format() if m.playable(e)}

    # ---- the button ----------------------------------------------------------------------
    def test_the_random_button_sets_it_and_a_deck_clicked_replaces_it(self):
        gui = self.idle_gui()
        self.assertFalse(gui.menu.mine_random)
        click(gui, self.button_point(gui, "mine_random"))
        self.assertTrue(gui.menu.mine_random)
        self.assertEqual(gui.menu.active, "mine")
        frame(gui, 1)
        self.assertNotIn("mine_random", [n for _r, n in gui.menu.btns])           # the button goes while Random is chosen
        self.assertNotIn("YOU", [t for e in gui.menu.entries for t, _c in gui.menu.row_tags(e)])
        click(gui, self.row_point(gui, "Sac"))
        self.assertFalse(gui.menu.mine_random)
        self.assertEqual(gui.menu.mine.name, "Sac")

    # ---- resolving ----------------------------------------------------------------------
    def test_random_gives_me_a_playable_deck_of_the_screens_format(self):
        m = self.menu()
        m.mine_random = True
        patched = lib.find(m.entries, "my_decks/Elves.txt")                        # loads fine, but a blocking problem
        patched.problems = lambda runtime=None: [("Can't be a commander: Lathril (test).", True)]
        playable = self.commander_ids(m)
        self.assertEqual(playable, {"my_decks/Tokens.txt", "my_decks/Sac.txt", "sample_decks/kinnan_nbc_moxfield_export.txt"})
        seen = set()
        for seed in range(60):
            m.rng = random.Random(seed)
            e, why = m.resolve_mine()
            self.assertIsNone(why)
            self.assertIn(e.id, playable)                       # never Broken, never the blocked Elves, never the Standard deck
            seen.add(e.id)
        self.assertEqual(seen, playable)                                            # and it is random

    def test_random_avoids_the_decks_the_ai_seats_chose_when_another_exists(self):
        m = self.menu(count=2, opps=["my_decks/Tokens.txt", "my_decks/Sac.txt", None])
        m.mine_random = True
        for seed in range(40):
            m.rng = random.Random(seed)
            e, _ = m.resolve_mine()
            self.assertNotIn(e.id, {"my_decks/Tokens.txt", "my_decks/Sac.txt"})
        m = self.menu(count=3, opps=["my_decks/Tokens.txt", "my_decks/Sac.txt", "my_decks/Elves.txt"])
        m.mine_random = True
        lib.find(m.entries, "sample_decks/kinnan_nbc_moxfield_export.txt").problems = lambda runtime=None: [("x", True)]
        e, why = m.resolve_mine()                               # every playable deck is taken: one is played twice
        self.assertIsNone(why)
        self.assertIn(e.id, {"my_decks/Tokens.txt", "my_decks/Sac.txt", "my_decks/Elves.txt"})

    def test_an_all_random_table_gets_four_different_decks_and_same_as_mine_plays_my_pick(self):
        m = self.menu(count=3, opps=[fmenu.RANDOM] * 3)
        m.mine_random = True
        for seed in range(20):
            m.rng = random.Random(seed)
            mine, _ = m.resolve_mine()
            seats, why = m.resolve_seats()
            self.assertIsNone(why)
            self.assertEqual(len({mine.id} | {e.id for e in seats}), 4, seed)
        m = self.menu(count=2, opps=[None, fmenu.RANDOM, None])
        m.mine_random = True
        m.rng = random.Random(3)
        mine, _ = m.resolve_mine()
        seats, _ = m.resolve_seats()
        self.assertIs(seats[0], mine)                                               # Same as mine = my random pick
        self.assertNotEqual(seats[1].id, mine.id)

    def test_no_playable_deck_says_so(self):
        m = self.menu()
        m.mine_random = True
        for e in m.entries:
            e.problems = lambda runtime=None: [("x", True)]
        e, why = m.resolve_mine()
        self.assertIsNone(e)
        self.assertIn("Your deck is set to Random", why)

    # ---- Start, Restart, Play again, stats ---------------------------------------------
    def start_random(self, gui, seed=5):
        gui.menu.rng = random.Random(seed)
        click(gui, self.button_point(gui, "mine_random"))
        click(gui, self.button_point(gui, "start"))
        self.assertIsNone(gui.menu)
        return self.launcher.calls[-1]

    def test_start_plays_the_pick_names_it_and_keeps_random_in_the_saved_choice(self):
        path = os.path.join(self.tmp, "settings.json")
        gui = self.idle_gui(settings=path)
        mine, _opps = self.start_random(gui)
        names = {e.name: e for e in lib.list_decks(*self.dirs)}
        picked = [e for e in names.values() if e.ok and e.commanders == mine[0]]
        self.assertTrue(picked)
        self.assertIn(f"you play {picked[0].name}", gui.toast[0])
        self.assertEqual(gui.stats_decks[0]["name"], picked[0].name)              # stats name the real deck, never "Random"
        self.assertNotIn("andom", json.dumps(gui.stats_decks))
        with open(path) as f:
            saved = json.load(f)["decks"]
        self.assertIs(saved["mine_random"], True)
        self.assertIs(saved["formats"]["commander"]["mine_random"], True)
        self.assertTrue(lib.find(lib.list_decks(*self.dirs), saved["mine"]))      # "mine" is still a real deck for older copies

    def test_restart_and_play_again_keep_the_resolved_deck(self):
        gui = self.idle_gui()
        mine, opps = self.start_random(gui, seed=11)
        gui.menu = None
        from unittest import mock
        with mock.patch.object(fmenu.DeckMenu, "resolve_mine", side_effect=AssertionError("Random picked again")):
            gui.restart_game()                                                      # Cog > New game > Same decks
            self.assertEqual(self.launcher.calls[-1], (mine, opps))
            extras = dict(gui.end_extras())                                          # Round ANS1: the end dialog's Play again
            self.assertEqual(extras["Play again"], gui.restart_game)
            extras["Play again"]()
            self.assertEqual(self.launcher.calls[-1], (mine, opps))
        self.assertEqual(len(self.launcher.calls), 3)

    def test_random_is_remembered_per_format_and_restored(self):
        path = os.path.join(self.tmp, "settings.json")
        gui = self.idle_gui(settings=path)
        self.start_random(gui)
        gui2 = self.idle_gui(settings=path)
        self.assertTrue(gui2.menu.mine_random)
        gui2.menu.set_format("standard")
        self.assertFalse(gui2.menu.mine_random)                                     # each format keeps its own choice
        gui2.menu.set_format("commander")
        self.assertTrue(gui2.menu.mine_random)

    def test_a_choice_saved_before_this_round_loads_as_a_real_deck(self):
        m = self.menu(mine="my_decks/Sac.txt", opps=[fmenu.RANDOM, None, None], count=1)
        self.assertFalse(m.mine_random)
        self.assertEqual(m.mine.name, "Sac")
        m = self.menu(mine="my_decks/Sac.txt", mine_random="yes")                  # only True counts
        self.assertFalse(m.mine_random)

    def test_online_is_not_offered_with_random(self):
        gui = self.idle_gui(size=(1920, 1080))
        gui.menu.mine_random = True
        gui.menu.press(gui, "host_online")
        self.assertIn("isn't offered online", gui.menu.message[0])
        self.assertIsNone(gui.modal)

    # ---- the box fits ------------------------------------------------------------------
    def test_the_box_and_its_button_fit_at_every_size(self):
        for size, scale in SIZES:
            for count in (1, 3):
                for rand in (False, True):
                    with self.subTest(size=size, scale=scale, count=count, rand=rand):
                        gui = self.idle_gui(size=size, scale=scale)
                        gui.menu.count = count
                        gui.menu.mine_random = rand
                        frame(gui, 1)
                        window = pygame.Rect(0, 0, *size)
                        mine = gui.menu.slots["mine"]
                        self.assertTrue(window.contains(mine))
                        names = {n: r for r, n in gui.menu.btns}
                        self.assertEqual("mine_random" in names, not rand)
                        if not rand:
                            b = names["mine_random"]
                            self.assertTrue(mine.contains(b), (b, mine))
                            for r, n in gui.menu.btns:
                                if n != "mine_random":
                                    self.assertFalse(b.colliderect(r), (n, r, b))


@unittest.skipUnless(live.live_enabled(), "needs Java and forge_runtime")
class LiveRandomMineTests(TempDecks):
    def test_a_game_started_from_random_runs_in_real_forge(self):
        import forge_table as ft
        from tests.test_forge_table import make_gui  # noqa: F401  (the same headless table)
        import forge_client as fc
        from tests.test_deck_screen import StubStore
        for name in ("typal_lathril.txt", "go_wide_adeline.txt"):
            shutil.copy(os.path.join(ROOT, "sample_decks", name), self.samples)
        gui = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), window_size=(1360, 840), launcher=ft.Launcher(),
                            deck_dirs=self.dirs)
        try:
            gui.open_menu()
            frame(gui, 2)
            gui.menu.rng = random.Random(2)
            click(gui, self.button_point(gui, "mine_random"))
            click(gui, self.button_point(gui, "start"))
            self.assertIsNone(gui.menu, gui.menu and gui.menu.message)
            import time
            deadline = time.time() + 180
            while time.time() < deadline and not (gui.state and gui.state.get("players")):
                gui.tick(time.monotonic())
                frame(gui, 1)
                time.sleep(0.2)
            self.assertTrue(gui.state and gui.state.get("players"), "the game never showed a board")
            me = [p for p in gui.state["players"] if p["id"] == gui.state["me"]][0]
            self.assertEqual(me["life"], 40)
            self.assertIn(gui.stats_decks[0]["name"], {e.name for e in lib.list_decks(*self.dirs) if e.ok})
        finally:
            gui.session.close()


if __name__ == "__main__":
    unittest.main()
