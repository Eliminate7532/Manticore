# SPDX-License-Identifier: GPL-3.0-or-later
"""Round HOST-DECK1 (rage_237's report, bug-1567737375520727192: "There should be a very clear selection of your deck for
multiplayer"): the Host dialog shows "Your deck" - the deck's name, its commander(s) and, when it isn't Commander, its format -
with a Change deck button back to the deck screen, as the Join dialog does (bug-1567732410072956951). Its intro no longer says
"You play: X". What the dialog holds comes back when Host online opens it again after Change deck (memory only). A saved game
being continued shows the saved game's own deck and no Change deck (its seats are fixed)."""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import online_save
import online_screens as onl
from tests.test_forge_table import frame
from tests.test_mp1 import PanelTests, press_button

# the brief's sizes: 1024x640, 1360x840 @200%, 1920x1080, 4096x2019 @175%
BRIEF_SIZES = (((1024, 640), 1.0), ((1360, 840), 2.0), ((1920, 1080), 1.0), ((4096, 2019), 1.75))
KEY = {"forge": "f", "bridge": "b"}


class _Entry:
    def __init__(self, name, commanders, fmt="commander"):
        self.name, self.commanders, self.format = name, commanders, fmt


def write(path, text="[metadata]\nName=x\n"):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


class LineTests(unittest.TestCase):
    def test_commander_shows_name_and_commanders_and_no_format(self):
        self.assertEqual(onl.deck_line(_Entry("Slivers", ["The First Sliver"]), with_format=True),
                         "Slivers  -  The First Sliver")

    def test_another_format_is_named(self):
        self.assertEqual(onl.deck_line(_Entry("Red Aggro", ["Monastery Swiftspear"], "standard"), with_format=True),
                         "Red Aggro  (Standard)")
        self.assertEqual(onl.deck_line(_Entry("Nissa", ["Nissa, Who Shakes the World"], "brawl"), with_format=True),
                         "Nissa  -  Nissa, Who Shakes the World  (Brawl)")

    def test_join_line_unchanged(self):
        self.assertEqual(onl.deck_line(_Entry("Red Aggro", ["X"], "standard")), "Red Aggro")

    def test_saved_deck_line_reads_the_saved_dck(self):
        import tempfile
        import shutil
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        write(os.path.join(tmp, "host.dck"), "[metadata]\nName=Old\n[Commander]\n1 Kinnan, Bonder Prodigy|IKO\n[Main]\n1 Island\n")
        line = onl.saved_deck_line(tmp, {"mine": "host.dck", "labels": {"mine": "Old Kinnan"}, "format": "brawl"})
        self.assertEqual(line, "Old Kinnan  -  Kinnan, Bonder Prodigy  (Brawl)  -  from the saved game")
        # nothing readable: still a line, never an exception
        self.assertIn("saved game", onl.saved_deck_line(os.path.join(tmp, "gone"), {}))


class HostDialogDeckTests(PanelTests):
    def setUp(self):
        super().setUp()
        import forge_table
        self.saves = os.path.join(self.tmp, "saves")
        for p in (mock.patch.object(forge_table, "SAVES_DIR", self.saves),
                  mock.patch.object(forge_table.ForgeTable, "replay_key", lambda self: dict(KEY))):
            p.start()
            self.addCleanup(p.stop)

    def open_host(self, size=(1360, 840), scale=1.0, gui=None):
        gui = gui or self.idle_gui(size=size, scale=scale)
        gui.menu.press(gui, "host_online")
        self.assertIsInstance(gui.modal, onl.HostDialog)
        frame(gui, 1)
        return gui

    def test_the_row_names_the_deck_and_its_commanders_with_change_deck(self):
        gui = self.open_host()
        d = gui.modal
        self.assertIn("change_deck", [n for _r, n in d.buttons])
        self.assertEqual(d.deck_line, onl.deck_line(d.entry, with_format=True))
        self.assertTrue(d.entry.commanders)
        for c in d.entry.commanders:
            self.assertIn(c, d.deck_line)
        self.assertIn(d.entry.name, d.deck_line)

    def test_the_intro_no_longer_says_you_play(self):
        gui = self.open_host()
        d = gui.modal
        with mock.patch.object(onl, "wrap_text", wraps=onl.wrap_text) as w:
            frame(gui, 1)
        texts = " ".join(str(c.args[0]) for c in w.call_args_list)
        self.assertNotIn("You play", texts)
        self.assertIn("each with their own deck", texts)
        self.assertIsInstance(d, onl.HostDialog)

    def test_change_deck_goes_back_and_reopening_keeps_the_settings(self):
        gui = self.open_host()
        d = gui.modal
        d.fields["name"].set("Rage")
        d.fields["port"].set("37011")
        pw = d.fields["password"].text
        press_button(gui, d, "guests_plus")
        press_button(gui, d, "ai_plus")
        relay_was = d.use_relay
        press_button(gui, d, "use_relay")
        frame(gui, 1)
        press_button(gui, d, "change_deck")
        self.assertTrue(d.done)
        frame(gui, 2)
        self.assertIsNone(gui.modal)
        self.assertIsNotNone(gui.menu)                       # the deck screen, where YOUR DECK is chosen
        d2 = self.open_host(gui=gui).modal
        self.assertIsNot(d2, d)
        self.assertEqual((d2.fields["name"].text, d2.fields["port"].text, d2.fields["password"].text),
                         ("Rage", "37011", pw))
        self.assertEqual((d2.guests, d2.ai, d2.use_relay), (2, 1, not relay_was))
        # nothing of it reached settings.json
        self.assertNotIn("password", gui.online_prefs)
        self.assertNotEqual(gui.online_prefs.get("port"), 37011)

    def test_cancel_forgets_the_kept_settings(self):
        gui = self.open_host()
        d = gui.modal
        d.fields["name"].set("Rage")
        press_button(gui, d, "change_deck")
        frame(gui, 2)
        d = self.open_host(gui=gui).modal
        self.assertEqual(d.fields["name"].text, "Rage")
        press_button(gui, d, "cancel")
        frame(gui, 2)
        self.assertIsNone(gui.host_dialog_kept)
        d = self.open_host(gui=gui).modal
        self.assertNotEqual(d.fields["name"].text, "Rage")

    def test_continue_it_shows_the_saved_deck_without_change_deck(self):
        gui = self.idle_gui()
        folder = online_save.new_folder(self.saves)
        dck = write(os.path.join(self.tmp, "h.dck"), "[metadata]\nName=Saved\n[Commander]\n1 Atraxa, Praetors' Voice\n[Main]\n")
        online_save.start(folder, {"seed": 7, "host": "Karl", "guests": [{"seat": 2, "name": "Sam", "deck": "guest_2.dck"}],
                                   "ai": [], "mine": "host.dck", "replay": dict(KEY), "turn": 9,
                                   "labels": {"mine": "Superfriends"}},
                          {"host.dck": dck, "guest_2.dck": write(os.path.join(self.tmp, "g.dck"))})
        write(online_save.journal_path(folder), '{"s":1,"c":{"c":"ok","at":1}}\n')
        d = self.open_host(gui=gui).modal
        self.assertIn("change_deck", [n for _r, n in d.buttons])          # a new game: the chosen deck
        press_button(gui, d, "toggle_resume")
        frame(gui, 1)
        self.assertTrue(d.resume)
        self.assertNotIn("change_deck", [n for _r, n in d.buttons])
        self.assertIn("Superfriends", d.deck_line)
        self.assertIn("Atraxa, Praetors' Voice", d.deck_line)
        self.assertNotIn(gui.menu.mine.name, d.deck_line)

    def test_fits_with_every_option_at_the_briefs_sizes(self):
        for size, scale in BRIEF_SIZES:
            for relay in (True, False):
                with self.subTest(size=size, scale=scale, relay=relay):
                    gui = self.open_host(size, scale)
                    d = gui.modal
                    d.use_relay = relay
                    d.guests, d.ai = 2, 1                 # friends and AI players, so the AI note shows too
                    d.message = ("Port 36800 is already in use on this PC. Close the other program, or choose another "
                                 "port.", onl.RED)
                    frame(gui, 1)
                    self.check_dialog_fits(gui)
                    rects = [r for r, _n in d.buttons]
                    for i, a in enumerate(rects):
                        for b in rects[i + 1:]:
                            self.assertFalse(a.colliderect(b), (a, b))
                    d.guests, d.ai = 3, 0
                    frame(gui, 1)
                    self.check_dialog_fits(gui)


if __name__ == "__main__":
    unittest.main()
