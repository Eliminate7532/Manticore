# SPDX-License-Identifier: GPL-3.0-or-later
"""Release candidate 0.28.53.18 (task rc18, 13 Nov 2026; Karl, 12 Nov: "build all, send to workers", then "Go with option 2"): the
places the merged branches met, one check per merged change, and the version.

  1  MergeTests    Where the branches met (TOKENS-ART1's token_art.py renamed spawn_art.py: backup.py's "*token*" rule). The deck screen's buttons from three branches (RENAME1's Rename in the footer,
                   EDIT2's Edit / New deck in the Deck library heading, RANDOM-MINE's Random in YOUR DECK) all inside the window
                   and never on top of each other; RENAME1 x RANDOM-MINE (hand-merged): my Random pick follows a rename like the
                   AI seats' picks do; Snapshot.java keeps FOCUS-PT1's basePT beside FB3's renamed actionable strength; the
                   bridge jar rebuilt once from every merged source; INTAKE2's tasks_patch/ (for claude/tasks) is not shipped.
  2  ChangeTests   One check per merged change: TESTLEAK1, CHIPS-PT1, FOCUS-PT1, RANDOM-MINE, RENAME1, HOST-DECK1, TOKENS-ART1,
                   EDIT1/EDIT2, SEALED1, INTAKE2, FB3.
  3  VersionTests  0.28.53.18 with its history line.
"""
import json
import os
import re  # noqa: F401
import sys
import unittest
import zipfile

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from tests.test_rename1 import RenameBase          # noqa: E402  (a temp deck library, the real table, headless)


def read(*parts):
    with open(os.path.join(BASE, *parts), encoding="utf-8") as f:
        return f.read()


DECK_BUTTONS = ("import", "remove", "rename", "card_art", "stats", "edit_deck", "new_deck", "mine_random")
SIZES = (((1024, 640), 1.0), ((1360, 840), 1.0), ((1360, 840), 2.0), ((1280, 720), 1.25), ((1100, 700), 2.0),
         ((1920, 1080), 1.0), ((1920, 1080), 2.0), ((4096, 1949), 1.75))


class MergeTests(RenameBase):
    def test_my_random_pick_follows_a_rename(self):
        gui = self.gui()
        m = gui.menu
        m.mine_random = True
        m.picked_mine = self.a
        m.picked = {0: self.a}
        self.assertIsNone(m.rename(gui, self.a, "Zulu"))
        new_id = "my_decks/Zulu.txt"
        self.assertEqual(m.picked[0].id, new_id)
        self.assertEqual(m.picked_mine.id, new_id)

    def test_the_deck_screens_buttons_from_three_branches_fit_together(self):
        for size, scale in SIZES:
            with self.subTest(size=size, scale=scale):
                gui = self.gui(size, scale)
                self.focus(gui, self.a)
                rects = {n: r for r, n in gui.menu.btns if n in DECK_BUTTONS}
                for must in ("import", "rename", "mine_random"):
                    self.assertIn(must, rects)
                screen = gui.screen.get_rect()
                for n, r in rects.items():
                    self.assertTrue(screen.contains(r), (n, r))
                names = sorted(rects)
                for i, a in enumerate(names):
                    for b in names[i + 1:]:
                        self.assertFalse(rects[a].colliderect(rects[b]), (a, rects[a], b, rects[b]))
                if size[0] >= 1360 and scale == 1.0:
                    self.assertIn("edit_deck", rects)
                    self.assertIn("new_deck", rects)


class SourceMergeTests(unittest.TestCase):
    def test_snapshot_keeps_base_pt_and_the_renamed_strength(self):
        src = read("java_bridge", "src", "forge", "bridge", "Snapshot.java")
        self.assertIn("static void basePT(CardView v, JsonObject o)", src)
        self.assertRegex(src, r"(?m)^\s+basePT\(c, o\);")                    # called, not commented out
        self.assertIn("gui.getActionableStrength(c)", src)
        self.assertNotIn("getWeakSelectableStrength(c)", src.replace("was getWeakSelectableStrength", ""))

    def test_the_bridge_jar_is_built_from_these_sources(self):
        import setup_forge
        with zipfile.ZipFile(os.path.join(BASE, "java_bridge", "forge_bridge.jar")) as z:
            stamp = z.read("bridge_source.sha256").decode().strip()
        self.assertEqual(stamp, setup_forge.bridge_source_hash())

    def test_intake2s_task_list_patch_is_not_shipped(self):
        self.assertFalse(os.path.exists(os.path.join(BASE, "tasks_patch")))
        self.assertFalse(os.path.exists(os.path.join(BASE, "checkpoint")))


class ChangeTests(unittest.TestCase):
    def test_testleak1(self):
        import backup_banner
        import reporting
        from unittest import mock
        with mock.patch.dict(os.environ, {"MANTICORE_DATA_DIR": "/elsewhere"}):
            self.assertEqual(backup_banner.status_folder(backup_banner.PROGRAM_DIR), "/elsewhere")
        with mock.patch.dict(os.environ, {"MANTICORE_OFFLINE": "1"}):
            self.assertTrue(reporting.offline_blocks("https://discord.com/api/webhooks/1/x"))

    def test_chips_pt1_keeps_chips_off_the_badge(self):
        import forge_table as ft
        self.assertGreater(ft.CHIP_GAP, 0)

    def test_focus_pt1_starting_power_toughness(self):
        self.assertIn('"basePower"', read("forge_table.py"))

    def test_random_mine_is_remembered(self):
        self.assertIn('"mine_random"', read("forge_menu.py"))

    def test_rename1(self):
        import deck_library as lib
        self.assertTrue(callable(lib.rename) and callable(lib.replace_id))

    def test_host_deck1_change_deck_and_no_you_play(self):
        src = read("online_screens.py")
        self.assertIn('"change_deck"', src)
        self.assertNotIn('f"You play:', src)

    def test_tokens_art1_under_a_name_backup_keeps(self):
        # TOKENS-ART1 wrote token_art.py; backup.py's SECRET_NAMES ("*token*") would leave it (and its test) out of every backup
        import fnmatch
        import backup
        import spawn_art
        self.assertTrue(hasattr(spawn_art, "TokenDesc"))
        for root, dirs, names in os.walk(BASE):
            dirs[:] = [d for d in dirs if d not in (".git", "forge_runtime", "cache", "__pycache__", "docs")]
            for n in names:
                if n.endswith((".py", ".json", ".txt")) and "fixtures" not in root:
                    self.assertFalse(any(fnmatch.fnmatch(n.lower(), p) for p in backup.SECRET_NAMES), os.path.join(root, n))

    def test_deck_editor(self):
        import deck_editor
        self.assertEqual(tuple(deck_editor.EDITABLE), ("commander", "brawl", "standard"))
        import forge_menu
        self.assertEqual(tuple(forge_menu.EDITOR_FORMATS), tuple(deck_editor.EDITABLE))

    def test_sealed1(self):
        import sealed
        self.assertTrue(sealed.sources())

    def test_intake2_reads_threads(self):
        src = read("tools", "report_intake.py")
        self.assertIn("threads/archived/public", src)
        self.assertIn("reply_to", src)

    def test_fb3_forge_and_flat_mc_off(self):
        with open(os.path.join(BASE, "forge_bundle", "forge_runtime.manifest.json"), encoding="utf-8") as f:
            self.assertTrue(json.load(f)["forge_commit"].startswith("0d5b72f9"))
        self.assertIn("static boolean flatMc = false;", read("java_bridge", "src", "forge", "bridge", "Main.java"))


class VersionTests(unittest.TestCase):
    def test_version(self):
        import version
        self.assertGreaterEqual(tuple(map(int, version.VERSION.split("."))), (0, 28, 53, 18))   # expected change, 0.28.53.19
        src = read("version.py")
        self.assertIn('0.28.53.18 Release candidate (Karl, 12 Nov 2026: "build all, send to workers"', src)
        self.assertIn("Forge updated to a2643644 for Star Trek", src)
        self.assertIn("Forge updated to 0d5b72f9 (FB4)", src)


if __name__ == "__main__":
    unittest.main()
