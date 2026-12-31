# SPDX-License-Identifier: GPL-3.0-or-later
"""Round CHIPS-PT1 (Karl Shuh, 6 Nov 2026: "The info on the card is a bit cluttered, unable to see power/toughness").

A board card's keyword chips ("+First Strike", "+Hexproof", "+2 more"), counter chips and Chrome Mox's imprint pill are stacked from
the bottom-left corner; the P/T (or loyalty) badge sits bottom-right with the damage badge above it. Nothing kept a chip clear of the
badge, so a chip wider than about half the card covered the P/T. Now a chip beside a badge is shortened to end CHIP_GAP before it,
and when not even a few letters fit there the chip moves up above the badges.

The rects are recorded from pygame.draw.rect itself (by colour), so the checks don't depend on the new code's own bookkeeping and
were red on the old code.
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame

import forge_table as ft
import gfx
from tests.test_forge_table import make_gui
from tests.test_round13 import creature

LIGHT_PAWS_TEXT = ("Whenever you cast an Aura spell that targets a creature you control, you may search your library for an Aura card "
                   "with the same mana value as that spell, put it onto the battlefield attached to that creature, then shuffle.")
CHIP_COLOURS = (gfx.STATUS_PURPLE_BG, gfx.STATUS_TEAL_BG)

# Card heights the table draws a board card at: compact frames / pod rows (~60-90 px) up to Card size 200% on a big window.
HEIGHTS = (56, 70, 90, 120, 160, 220, 300, 420)


def light_paws(**extra):
    """The screenshot's case: Light-Paws wearing Auras - five gained keywords (2 chips + "+3 more"), counters, 6/6."""
    card = creature(["Vigilance", "First Strike", "Hexproof", "Lifelink", "Trample"], LIGHT_PAWS_TEXT, cid=88,
                    name="Light-Paws, Emperor's Voice", oracleName="Light-Paws, Emperor's Voice",
                    type="Legendary Creature - Fox Advisor", power=6, toughness=6,
                    counters={"P1P1": 2, "SHIELD": 1, "INDESTRUCTIBLE": 1})
    card.update(extra)
    return card


def record(gui, card, w, h, real=False):
    """Draw the badges and return (badges, chips) as drawn: badges = the P/T / loyalty plate (BADGE_DARK, radius 6) and the damage
    badge (RED, radius 5); chips = keyword and counter chips and the imprint pill."""
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    drawn = []
    real_rect = pygame.draw.rect

    def spy(s, colour, rect, width=0, **kw):
        if s is surf and width == 0:
            drawn.append((tuple(colour), pygame.Rect(rect), kw.get("border_radius", 0)))
        return real_rect(s, colour, rect, width, **kw)

    with mock.patch.object(pygame.draw, "rect", spy):
        gui._badges(surf, card, w, h, real=real)
    badges, chips = [], []
    for colour, r, radius in drawn:
        if colour == tuple(gfx.BADGE_DARK) and radius == 6:
            badges.append(r)
        elif colour == tuple(ft.RED) and radius == 5:
            badges.append(r)
        elif colour in [tuple(c) for c in CHIP_COLOURS] or (colour == tuple(gfx.BADGE_DARK) and radius == r.h // 2):
            chips.append(r)
    return badges, chips


class ChipsClearOfBadgesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui = make_gui()

    def assert_clear(self, card, real=False, widths=None):
        for h in HEIGHTS:
            w = int(h * 63 / 88) if widths is None else widths(h)
            badges, chips = record(self.gui, card, w, h, real)
            self.assertTrue(badges, f"no badge drawn at {w}x{h}")
            self.assertTrue(chips, f"no chip drawn at {w}x{h}")
            for b in badges:
                for c in chips:
                    self.assertFalse(c.colliderect(b), f"{w}x{h}: chip {c} covers badge {b}")
                    self.assertGreaterEqual(c.left, 0)

    def test_the_screenshot_case_never_covers_the_pt(self):
        self.assert_clear(light_paws())

    def test_with_a_real_picture_and_its_copyright_band(self):
        self.assert_clear(light_paws(), real=True)

    def test_the_damage_badge_too(self):
        self.assert_clear(light_paws(damage=3))
        badges, _ = record(self.gui, light_paws(damage=3), 150, 210)
        self.assertEqual(len(badges), 2)

    def test_planeswalker_loyalty(self):
        pw = light_paws(isPlaneswalker=True, isCreature=False, loyalty=5, power=None, toughness=None,
                        counters={"LOYALTY": 5, "P1P1": 1, "OIL": 2})
        self.assert_clear(pw)

    def test_long_counter_names(self):
        self.assert_clear(light_paws(counters={"ACQUIRED_TASTE": 3, "DREAM": 2, "INCARNATION": 1}))

    def test_wide_board_frames_too(self):
        self.assert_clear(light_paws(damage=1), widths=lambda h: int(h * 1.3))

    def test_chrome_mox_imprint_pill(self):
        mox = light_paws(name="Chrome Mox", oracleName="Chrome Mox", text="Imprint - When Chrome Mox enters, you may exile a "
                         "nonartifact, nonland card from your hand.\n{T}: Add one mana of any of the exiled card's colors.",
                         imprinted=[{"name": "Lightning Bolt", "colors": ["R"]}, {"name": "Dovin's Veto", "colors": ["W", "U"]}])
        if not ft.makes_imprinted_colours(mox):
            self.skipTest("this card isn't read as a Chrome Mox")
        self.assert_clear(mox)

    def test_a_chip_that_must_shorten_shortens_its_text_not_the_badge(self):
        gui = self.gui
        card = light_paws(counters={})
        layout = gui._badges(pygame.Surface((150, 210), pygame.SRCALPHA), card, 150, 210)
        pt = layout["badges"][0]
        self.assertEqual(pt.size, (int(150 * 0.46), int(210 * 0.15)))
        self.assertEqual(pt.bottomright, (147, 207))

    def test_the_layout_it_returns_matches_what_it_drew(self):
        for h in HEIGHTS:
            w = int(h * 63 / 88)
            badges, chips = record(self.gui, light_paws(damage=2), w, h)
            layout = self.gui._badges(pygame.Surface((w, h), pygame.SRCALPHA), light_paws(damage=2), w, h)
            self.assertEqual(layout["badges"], badges)
            self.assertEqual(layout["chips"], chips)


class NothingElseMovedTests(unittest.TestCase):
    """A card whose chips never reached the badge draws exactly as before (pixels recorded from main b226803's _badges)."""

    def test_a_short_chip_is_not_shortened(self):
        gui = make_gui()
        card = creature(["Flying"], "", power=2, toughness=2)
        _, chips = record(gui, card, 300, 420)
        small = ft.get_font(max(8, 420 * 0.085), True)
        tw, th = small.size("+Flying")
        self.assertEqual(chips, [pygame.Rect(3, 420 - 3 - th - 4, tw + 10, th + 4)])

    def test_no_chips_pixels_unchanged(self):
        gui = make_gui()
        card = creature([], "", power=3, toughness=4)
        surf = pygame.Surface((200, 280), pygame.SRCALPHA)
        gui._badges(surf, card, 200, 280)
        old = pygame.Surface((200, 280), pygame.SRCALPHA)
        _old_badges_without_chips(old, card, 200, 280)
        self.assertEqual(pygame.image.tobytes(surf, "RGBA"), pygame.image.tobytes(old, "RGBA"))


def _old_badges_without_chips(surf, card, w, h):
    """main b226803's _badges for a card with no chips (the P/T badge only)."""
    f = ft.get_font(max(9, h * 0.13), True)
    r = pygame.Rect(0, 0, int(w * 0.46), int(h * 0.15))
    r.bottomright = (w - 3, h - 3)
    pygame.draw.rect(surf, gfx.BADGE_DARK, r, border_radius=6)
    pygame.draw.rect(surf, ft.GOLD, r, 2, border_radius=6)
    ft.draw_text(surf, f"{card['power']}/{card['toughness']}", r.centerx, r.centery, f, ft.WHITE, "center")


if __name__ == "__main__":
    unittest.main()
