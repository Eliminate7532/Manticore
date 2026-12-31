# SPDX-License-Identifier: GPL-3.0-or-later
"""Round FOCUS-PT1 - Karl, 8 Nov 2026 16:18 CST: "The focus card should indicate current power/toughness as well as starting
power/toughness and indicate every currently active keyword."

The focus card's strip (under the picture, never over it): "5/7  (starting 3/3)  ·  2 damage" with power and toughness green above
starting, red below, white when equal; then every keyword the permanent has right now, printed ones plain and gained ones "+Flying"
in gold; then what is imprinted. The starting P/T comes from the bridge (Snapshot.basePT: Forge's base P/T with the card's own
characteristic-defining ability applied)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame                                                    # noqa: E402

import forge_table as ft                                         # noqa: E402
from gfx import GOLD, GREEN, RED, TEXT, WHITE                    # noqa: E402
from tests import live                                           # noqa: E402
from tests.test_forge_table import frame, make_gui, move, point_for_card   # noqa: E402
from tests.test_round11 import state_with                        # noqa: E402
from tests.test_round13 import creature                          # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pumped(**extra):
    """A Grizzly Bears with two +1/+1 counters and Rancor (+2/+0, trample) under a Glorious Anthem, as the bridge sends it (live
    probe 9 Nov 2026: power 7, toughness 5, basePower 2, baseToughness 2, keywords ["Trample"])."""
    card = creature(["Trample"], "", name="Grizzly Bears", oracleName="Grizzly Bears", power=7, toughness=5, basePower=2,
                    baseToughness=2, counters={"P1P1": 2})
    card.update(extra)
    return card


def text_of(row):
    return "".join(t for t, _c in row)


class RowTests(unittest.TestCase):
    def setUp(self):
        self.gui = make_gui(state_with(pumped()))

    def rows(self, card, width=400):
        return self.gui.caption_rows(card, width)

    def test_counters_and_an_anthem_show_current_and_starting(self):
        rows = self.rows(pumped())
        self.assertEqual(text_of(rows[0]), "7/5  (starting 2/2)")
        self.assertEqual(rows[0][0], ("7", GREEN))
        self.assertEqual(rows[0][2], ("5", GREEN))

    def test_a_minus_x_minus_x_is_red(self):
        row = self.rows(creature([], power=0, toughness=1, basePower=2, baseToughness=3))[0]
        self.assertEqual(text_of(row), "0/1  (starting 2/3)")
        self.assertEqual((row[0][1], row[2][1]), (RED, RED))

    def test_higher_and_lower_are_coloured_apart_and_equal_is_white(self):
        row = self.rows(creature([], power=4, toughness=1, basePower=2, baseToughness=2))[0]
        self.assertEqual((row[0][1], row[2][1]), (GREEN, RED))
        row = self.rows(creature([], power=2, toughness=2, basePower=2, baseToughness=2))[0]
        self.assertEqual((row[0][1], row[2][1]), (WHITE, WHITE))
        self.assertEqual(row[3], ("  (starting 2/2)", TEXT))

    def test_a_token_a_copy_and_a_face_down_card_use_the_bridges_starting_values(self):
        token = creature([], name="Soldier", token=True, power=2, toughness=2, basePower=1, baseToughness=1)
        self.assertEqual(text_of(self.rows(token)[0]), "2/2  (starting 1/1)")
        copy_ = creature([], name="Clone", power=5, toughness=5, basePower=5, baseToughness=5, text="")   # a Clone copying a 5/5
        self.assertEqual(text_of(self.rows(copy_)[0]), "5/5  (starting 5/5)")
        face_down = creature(["Ward:2"], name="", text="", faceDown=True, power=3, toughness=3, basePower=2, baseToughness=2)
        rows = self.rows(face_down)
        self.assertEqual(text_of(rows[0]), "3/3  (starting 2/2)")
        self.assertEqual(rows[1], [("Ward:2", WHITE)], "a face-down card's keywords aren't marked as gained")

    def test_a_star_card_shows_its_ability_value_or_a_star(self):
        goyf = creature([], name="Tarmogoyf", power=4, toughness=5, basePower=3, baseToughness=4)
        self.assertEqual(text_of(self.rows(goyf)[0]), "4/5  (starting 3/4)")
        unknown = creature([], name="Tarmogoyf", power=1, toughness=2, basePower="*", baseToughness="*")
        row = self.rows(unknown)[0]
        self.assertEqual(text_of(row), "1/2  (starting */*)")
        self.assertEqual((row[0][1], row[2][1]), (WHITE, WHITE))

    def test_damage_is_shown_in_red(self):
        row = self.rows(creature([], power=2, toughness=2, basePower=2, baseToughness=2, damage=1))[0]
        self.assertEqual(row[-1], ("  ·  1 damage", RED))

    def test_every_current_keyword_printed_plain_and_gained_gold(self):
        card = creature(["Flying", "First Strike", "Haste", "Protection from from red", "Ward {2}"],
                        "Flying, first strike\nWard {2}", power=3, toughness=3, basePower=3, baseToughness=3)
        kw = [r for r in self.rows(card, 2000)[1:]]
        self.assertEqual(len(kw), 1)
        self.assertEqual(kw[0], [("Flying,", WHITE), (" First Strike,", WHITE), (" +Haste,", GOLD),
                                 (" +Protection from red,", GOLD), (" Ward {2}", WHITE)])
        self.assertEqual(self.gui.keyword_caption(card), "Flying, First Strike, +Haste, +Protection from red, Ward {2}")

    def test_a_keyword_lost_to_humility_is_not_listed(self):
        angel = creature([], "Flying, vigilance", name="Serra Angel", power=1, toughness=1, basePower=4, baseToughness=4)
        angel.pop("keywords")
        rows = self.rows(angel)
        self.assertEqual([text_of(r) for r in rows], ["1/1  (starting 4/4)"])
        self.assertEqual(rows[0][0][1], RED)

    def test_a_card_in_hand_on_the_stack_or_in_a_graveyard_shows_no_line(self):
        for zone in ("Hand", "Stack", "Graveyard"):
            card = creature(None, zone=zone, power=2, toughness=2)
            self.assertEqual(self.rows(card), [], zone)

    def test_an_older_bridge_without_starting_values_shows_the_current_ones(self):
        card = creature([], power=5, toughness=7)
        self.assertEqual([text_of(r) for r in self.rows(card)], ["5/7"])

    def test_a_hidden_card_says_nothing(self):
        self.assertEqual(self.rows(dict(pumped(), hidden=True)), [])

    def test_keywords_wrap_between_keywords_and_the_strip_has_a_cap(self):
        many = ["Flying", "First Strike", "Vigilance", "Trample", "Haste", "Protection from from red", "Protection from from black",
                "Lifelink", "Deathtouch", "Reach", "Menace", "Hexproof", "Indestructible", "Ward {2}", "Toxic 2"]
        rows = self.rows(creature(many, "", power=6, toughness=6, basePower=6, baseToughness=6), 200)
        self.assertEqual(len(rows), ft.CAPTION_MAX_LINES)
        self.assertRegex(text_of(rows[-1]), r"^\+\d+ more( keywords?)?$", "what doesn't fit is counted, not dropped silently")
        n = int(text_of(rows[-1]).split()[0][1:])
        listed = sum(text_of(r).count(",") for r in rows[1:-1]) + (0 if text_of(rows[-2]).endswith(",") else 1)
        self.assertEqual(listed + n, len(many))
        rows = rows[:-1]
        f = self.gui.font("small", True)
        for r in rows:
            self.assertLessEqual(sum(f.size(t)[0] for t, _c in r), 200 - 16)
        for r in rows[1:]:                                       # the keyword rows (the first is the P/T)
            for t, _c in r[1:]:
                self.assertTrue(t.startswith(" "), "a row breaks between keywords, never inside one")


SIZES = (((1360, 840), 2.0), ((1920, 1080), 1.0), ((2880, 1920), 1.5))
MANY = ["Trample", "Flying", "Haste", "Lifelink", "Protection from from red", "Ward {2}"]


class DrawTests(unittest.TestCase):
    def card(self):
        return pumped(keywords=list(MANY), text="Trample")

    def test_the_strip_fits_under_the_focus_picture_at_three_sizes(self):
        for size, scale in SIZES:
            card = self.card()
            gui = make_gui(state_with(card), size=size, scale=scale)
            move(gui, point_for_card(gui, 70))
            frame(gui, 2)
            L = gui.L
            with self.subTest(size=size, scale=scale):
                rows = gui.caption_rows(card, L.caption.w)
                self.assertGreaterEqual(len(rows), 2)
                f = gui.font("small", True)
                for r in rows:                                   # nothing cut off at the strip's sides
                    self.assertLessEqual(sum(f.size(t)[0] for t, _c in r), L.caption.w - 16, r)
                self.assertTrue(any("starting 2/2" in text_of(r) for r in rows), "the starting P/T is shown at every size")
                self.assertGreaterEqual(L.caption.top, L.preview.bottom, "the strip is below the picture")
                self.assertGreaterEqual(L.caption.h, gui.caption_height(card, L.caption.w), "every row has room")
                strip = gui.draw_imprint_caption(card, L.caption)
                self.assertFalse(strip.colliderect(L.preview), "never over the picture (its artist line stays visible)")
                self.assertTrue(pygame.Rect(0, 0, *size).contains(strip))
                self.assertTrue(L.right.contains(strip))

    def test_the_power_is_drawn_green_and_a_gained_keyword_gold(self):
        card = self.card()
        gui = make_gui(state_with(card), size=(1920, 1080), scale=1.0)
        move(gui, point_for_card(gui, 70))
        frame(gui, 2)
        strip = gui.draw_imprint_caption(card, gui.L.caption)
        pix = set()
        inner = strip.inflate(-6, -6)                            # inside the gold border
        for x in range(inner.x, inner.right):
            for y in range(inner.y, inner.bottom):
                pix.add(tuple(gui.screen.get_at((x, y))[:3]))
        self.assertIn(GREEN, pix)
        self.assertIn(GOLD, pix)

    def test_the_strip_shows_in_over_card_mode_below_the_picture(self):
        from tests.test_ui6 import Clock, rest_on
        for size, scale in SIZES:
            card = self.card()
            gui = make_gui(state_with(card), size=size, scale=scale)
            gui.preview_mode = "over_card"
            gui.ui_clock = Clock()
            frame(gui, 2)
            drawn = []
            real = gui.draw_imprint_caption
            gui.draw_imprint_caption = lambda c, r: drawn.append((c.get("id"), pygame.Rect(r))) or real(c, r)
            rest_on(gui, point_for_card(gui, 70))
            with self.subTest(size=size, scale=scale):
                self.assertIsNotNone(gui.over_rect)
                self.assertTrue(drawn, "the strip is drawn with the over-card picture")
                cid, r = drawn[-1]
                self.assertEqual(cid, 70)
                self.assertGreaterEqual(r.top, gui.over_rect.bottom)
                self.assertTrue(pygame.Rect(0, 0, *size).contains(r))
                self.assertGreaterEqual(r.h, gui.caption_height(card, gui.over_rect.w))

    def test_the_card_slot_under_the_stack_draws_the_strip_inside_the_slot(self):
        card = self.card()
        gui = make_gui(state_with(card), size=(1920, 1080), scale=1.0)
        gui.preview_mode = "hidden"
        frame(gui, 2)
        if gui.L.aux is None:
            self.skipTest("no card slot at this size")
        drawn = []
        real = gui.draw_imprint_caption
        gui.draw_imprint_caption = lambda c, r: drawn.append(pygame.Rect(r)) or real(c, r)
        with mock.patch.object(gui, "aux_forced", return_value=card):
            gui.draw_aux_card()
        self.assertTrue(drawn)
        self.assertTrue(gui.L.aux.contains(drawn[0]), (drawn[0], gui.L.aux))


class BridgeSourceTests(unittest.TestCase):
    def test_the_snapshot_sends_the_starting_values_on_the_battlefield(self):
        with open(os.path.join(ROOT, "java_bridge", "src", "forge", "bridge", "Snapshot.java"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('o.addProperty("basePower"', src)
        self.assertIn("getSetPTCharacterDefiningTable", src)
        self.assertIn("getBasePower()", src)
        self.assertNotIn("getNetPower", src[src.index("static void basePT"):src.index("static boolean numeric")])


@unittest.skipUnless(live.live_enabled(), "needs Java and forge_runtime/")
class LiveTests(unittest.TestCase):
    """The bridge's starting values from a real Forge game (9a6f776)."""

    def setUp(self):
        from tests import test_patch43 as p43

        class _T(p43.LiveTests):
            def runTest(self):
                pass
        self.t = _T()
        self.t.setUp()
        self.addCleanup(self.t.chk.stop)

    def board(self, *extra):
        self.t.setup(*extra)
        bf = self.t.s.me()["zones"]["battlefield"]
        return {c.get("name") or ("face-down" if c.get("faceDown") else "?"): c for c in bf}

    def test_counters_an_aura_an_anthem_and_a_cda(self):
        b = self.board("humanbattlefield=Grizzly Bears|Id:9001|Counters:P1P1=2;Rancor|AttachedTo:9001;Glorious Anthem;Tarmogoyf;"
                       "Grizzly Bears|FaceDown|Damage:1",
                       "humangraveyard=Lightning Bolt;Forest;Grizzly Bears", "humanhand=Grizzly Bears")
        bears = b["Grizzly Bears"]
        self.assertEqual((bears["power"], bears["toughness"]), (7, 5))
        self.assertEqual((bears["basePower"], bears["baseToughness"]), (2, 2))
        self.assertIn("Trample", bears["keywords"])
        goyf = b["Tarmogoyf"]                                    # instant, land, creature in the graveyard: 3/4, +1/+1
        self.assertEqual((goyf["basePower"], goyf["baseToughness"]), (3, 4))
        self.assertEqual((goyf["power"], goyf["toughness"]), (4, 5))
        fd = b["face-down"]
        self.assertEqual((fd["basePower"], fd["baseToughness"]), (2, 2))
        self.assertEqual(fd["damage"], 1)
        for c in self.t.s.me()["zones"]["hand"]:
            self.assertNotIn("basePower", c, "only on the battlefield")
        self.assertNotIn("basePower", b["Glorious Anthem"])

    def test_humility_keeps_the_printed_starting_values_and_takes_the_keywords(self):
        b = self.board("humanbattlefield=Humility;Serra Angel")
        angel = b["Serra Angel"]
        self.assertEqual((angel["power"], angel["toughness"]), (1, 1))
        self.assertEqual((angel["basePower"], angel["baseToughness"]), (4, 4))
        self.assertFalse(angel.get("keywords"))


if __name__ == "__main__":
    unittest.main()
