# SPDX-License-Identifier: GPL-3.0-or-later
"""Bug 1573870081467748594 (0.28.53.17, 1v1 at 1920x1080): facing "The Wise Mothman", my panel read
"Cmdr dmg: The Wise Moth..." - the commander's long name pushed the damage itself off the line. The name is shortened now,
never the number."""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame

import forge_table as ft
from tests.forge_fake import FakeSession, StubStore, load_log, load_state
from tests.test_forge_table import frame

SIZES = (((1920, 1080), 1.0), ((1920, 1080), 1.5), ((1920, 1080), 2.0), ((1366, 768), 1.0), ((1366, 768), 1.5),
         ((1280, 720), 1.25), ((2560, 1440), 2.0))
LONG = "The Wise Mothman"


def drawn_lines(size, scale, name=LONG, dmg=14):
    st = load_state("main1_lands")
    opp = [p for p in st["players"] if p["id"] != st["me"]][0]
    me = [p for p in st["players"] if p["id"] == st["me"]][0]
    card = opp["zones"]["battlefield"][2]                          # id 155 (a Kinnan) stands in for the Mothman
    card["name"] = name
    me["commanderDamage"] = {str(card["id"]): dmg}
    drawn, real = [], ft.draw_text

    def spy(scr, text, *a, **k):
        drawn.append(text)
        return real(scr, text, *a, **k)
    with mock.patch.object(ft, "draw_text", spy):
        gui = ft.ForgeTable(FakeSession(st, load_log()), StubStore(), settings_path=None, window_size=size)
        gui.text_scale = scale
        gui.animations = False
        frame(gui, 2)
    return [str(t) for t in drawn if str(t).startswith("Cmdr")]


class TableTests(unittest.TestCase):
    def test_the_damage_is_always_shown_with_a_long_commander_name(self):
        for size, scale in SIZES:
            with self.subTest(size=size, scale=scale):
                lines = drawn_lines(size, scale)
                self.assertTrue(lines, "no commander-damage line or chip drawn")
                self.assertTrue(any("14" in t for t in lines), lines)

    def test_a_short_name_is_drawn_whole(self):
        lines = drawn_lines((1920, 1080), 1.0, name="Kinnan", dmg=5)
        self.assertIn("Cmdr dmg: Kinnan 5/21", lines)


class LineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.font = ft.get_font(16)

    def test_fits_and_keeps_the_number(self):
        full = self.font.size(f"Cmdr dmg: {LONG} 14/21")[0]
        for width in range(10, full + 40, 3):
            with self.subTest(width=width):
                line = ft.commander_damage_line(LONG, 14, self.font, width)
                self.assertTrue(line.endswith("14/21"), line)
                if width >= self.font.size("14/21")[0]:
                    self.assertLessEqual(self.font.size(line)[0], width, line)

    def test_whole_when_it_fits(self):
        self.assertEqual(ft.commander_damage_line(LONG, 14, self.font, 2000), f"Cmdr dmg: {LONG} 14/21")

    def test_the_name_is_shortened_first(self):
        width = self.font.size(f"Cmdr dmg: {LONG} 14/21")[0] - 10
        line = ft.commander_damage_line(LONG, 14, self.font, width)
        self.assertTrue(line.startswith("Cmdr dmg: The"), line)
        self.assertIn("...", line)


if __name__ == "__main__":
    unittest.main()
