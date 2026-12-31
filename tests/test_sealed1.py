# SPDX-License-Identifier: GPL-3.0-or-later
"""Round SEALED1: Sealed - open six packs (a set or a stock cube), build 40, play the AI players' sealed decks (Karl, 12 Nov 2026:
"build: More formats: Two-Headed Giant and Sealed").

Offline: the sources (16 sets newest first, the stock cubes); a set card read from its Forge script; six packs from a seed are the
same every time (and 24 different packs); a cube dealt as packs of 15 (and one too small says so); a sealed pod saved and read back
(an unfinished one is offered by Sealed, never by the cube draft); pool -> CD4's builder -> a 40-card deck; the AI decks legal over
20 seeds (40 cards, two colours mostly); the deck files; the window through the real table (Draft -> Sealed, open, the reveal, the
decks, the gauntlet, Save and leave and Continue it); the window fits at the brief's sizes; the gauntlet's Next opponent; the stats'
"source"; the remembered source.
Live (real Forge): a sealed game played through the real table to game over."""
import hashlib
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
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame

import cube_source as cs
import draft_builder as db
import draft_deck as dd
import draft_pod as dp
import draft_screens as ds
import forge_client as fc
import forge_table as ft
import formats
import sealed as sl
import sealed_screens as ss
import stats as gstats
from tests import live
from tests.forge_fake import StubStore
from tests.test_cd2 import every_card_known
from tests.test_cd3 import RulesLauncher
from tests.test_deck_screen import FakeLauncher
from tests.test_forge_table import click, frame

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIEF_SIZES = (((1024, 640), 1.0), ((1360, 840), 2.0), ((1920, 1080), 1.0), ((4096, 2019), 1.75))
TYPES = ("Creature Elf", "Creature Soldier", "Instant", "Sorcery", "Enchantment", "Creature Beast", "Artifact")


def fake_script(name):
    """A stand-in Forge script for any card name: a colour, a cost and a type from the name's hash (the same every run)."""
    if name in ("Plains", "Island", "Swamp", "Mountain", "Forest"):
        return f"Name:{name}\nManaCost:no cost\nTypes:Basic Land {name}\nOracle:"
    h = int(hashlib.sha1(name.encode("utf-8")).hexdigest(), 16)
    col = "WUBRG"[h % 5]
    generic = (h >> 3) % 5
    types = TYPES[(h >> 6) % len(TYPES)]
    pt = "\nPT:2/2" if types.startswith("Creature") else ""
    return f"Name:{name}\nManaCost:{generic} {col}\nTypes:{types}{pt}\nOracle:A card."


def forge_lookup():
    """The real Forge scripts when forge_runtime is installed (the card checks of the AI decks), else the stand-in."""
    if os.path.isdir(os.path.join(fc.DEFAULT_RUNTIME, "res", "cardsfolder")):
        return cs.forge_script_lookup()
    return fake_script


class SourceTests(unittest.TestCase):
    def test_sixteen_sets_newest_first_and_every_pack_file_listed(self):
        files = {f[:-5].upper() for f in os.listdir(os.path.join(HERE, "rpg", "data", "packs")) if f.endswith(".json")}
        self.assertEqual(set(sl.SET_ORDER), files)
        keys = [s.key for s in sl.set_sources()]
        self.assertEqual(keys, list(sl.SET_ORDER))
        self.assertEqual(keys[:2], ["FDN", "M21"])
        self.assertEqual(keys[-1], "6ED")
        self.assertEqual(sl.find_source("set", "m21").name, "Core Set 2021")

    def test_the_stock_cubes_are_sources(self):
        self.assertEqual([s.key for s in sl.cube_sources()], [st.key for st in cs.STOCK_CUBES])
        self.assertEqual(sl.find_source("cube", "turbo").name, "Turbo Cube")
        self.assertIsNone(sl.find_source("cube", "nothing"))


class ScriptTests(unittest.TestCase):
    def test_a_double_faced_card_is_read_by_its_front(self):
        text = ("Name:Delver of Secrets\nManaCost:U\nTypes:Creature Human Wizard\nPT:1/1\nOracle:At the beginning of your "
                "upkeep, look.\n\nALTERNATE\n\nName:Insectile Aberration\nManaCost:no cost\nColors:blue\nTypes:Creature Human "
                "Insect\nPT:3/2\nK:Flying\nOracle:Flying")
        c = sl.card_from_script("Delver of Secrets", text, "C")
        self.assertEqual((c.type_line, c.cost, c.cmc, c.colors, c.identity, c.power, c.toughness, c.keywords),
                         ("Creature — Human Wizard", ("u",), 1.0, ("U",), ("U",), "1", "1", ()))
        self.assertTrue(cs.is_land(sl.card_from_script("X", "Name:X\nManaCost:no cost\nTypes:Land\nOracle:{T}: Add {U} or "
                                                             "{B}.", "C")))
        land = sl.card_from_script("X", "Name:X\nManaCost:no cost\nTypes:Land\nOracle:{T}: Add {U} or {B}.", "C")
        self.assertEqual((land.colors, land.identity), ((), ("U", "B")))
        hy = sl.card_from_script("H", "Name:H\nManaCost:2 W/U W/P\nTypes:Instant\nOracle:x", "C")
        self.assertEqual((hy.cmc, hy.identity), (4.0, ("W", "U")))
        self.assertEqual(dd.pips(hy), {"W": 1.0, "U": 0.5})

    def test_a_set_cards_value_counts_rarity_removal_and_creatures(self):
        base = sl.card_from_script("Nobody's Card", "Name:Nobody's Card\nManaCost:1 W\nTypes:Sorcery\nOracle:x", "C")
        self.assertEqual(sl.set_elo(base, "C"), 1200.0)
        self.assertEqual(sl.set_elo(base, "R") - sl.set_elo(base, "C"), 100.0)
        bear = sl.card_from_script("Nobody's Bear", "Name:Nobody's Bear\nManaCost:1 G\nTypes:Creature Bear\nPT:2/2\nK:Flying",
                                   "C")
        self.assertEqual(sl.set_elo(bear, "C"), 1260.0)
        bolt = base._replace(name="Lightning Bolt")
        self.assertGreaterEqual(sl.set_elo(bolt, "C"), 1320.0)              # removal (and a constructed tier)


class OpenTests(unittest.TestCase):
    def test_six_packs_from_a_seed_are_the_same_every_time(self):
        a = sl.open_set("M21", 4242, fake_script)
        b = sl.open_set("M21", 4242, fake_script)
        self.assertEqual([[[x.name for x in (a[0][i] for i in p)] for p in seat] for seat in a[1]],
                         [[[x.name for x in (b[0][i] for i in p)] for p in seat] for seat in b[1]])
        c = sl.open_set("M21", 4243, fake_script)
        self.assertNotEqual([a[0][i].name for i in a[1][0][0]], [c[0][i].name for i in c[1][0][0]])

    def test_the_24_packs_are_different_packs_of_the_set(self):
        cards, packs, _f, missing = sl.open_set("FDN", 7, fake_script)
        self.assertEqual((len(packs), [len(p) for p in packs[0]]), (4, [14] * 6))
        self.assertEqual(missing, ())
        import random
        from rpg import products
        chosen = random.Random(7).sample(range(len(products.read_pool("FDN")["packs"])), 24)
        self.assertEqual(len(set(chosen)), 24)
        first = [r[0] for r in products.read_pool("FDN")["packs"][chosen[0]]]
        self.assertEqual([cards[i].name for i in packs[0][0]], first)

    def test_a_cube_is_dealt_as_packs_of_15_and_a_small_one_says_so(self):
        cube, _n = cs.load("turbo")
        check = cs.check_forge(cube.cards, every_card_known)
        packs = sl.open_cube(list(check.playable), 9)
        self.assertEqual(packs, sl.open_cube(list(check.playable), 9))
        flat = [i for s in packs for p in s for i in p]
        self.assertEqual((len(flat), len(set(flat))), (360, 360))
        small, _n = cs.load("2edc8e87-440c-4e63-8c93-1d2842de4909")
        with self.assertRaises(sl.SealedError) as e:
            sl.open_cube(list(cs.check_forge(small.cards, every_card_known).playable), 1)
        self.assertIn("needs 360 cards", str(e.exception))

    def test_the_reveal_shows_rares_first(self):
        cards, packs, _f, _m = sl.open_set("M21", 11, fake_script)
        order = [sl.rarity_of(cards[i]) for i in sl.reveal_order(cards, packs[0][0])]
        rank = [sl.RARITY_ORDER[r] for r in order]
        self.assertEqual(rank, sorted(rank))
        self.assertIn(order[0], "MR")


class PodTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sealed1_pod_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "pods")

    def test_an_unfinished_sealed_pool_is_saved_and_read_back(self):
        pod = dp.Pod.new_sealed(sl.find_source("set", "M20"), seed=31, root=self.root, lookup=fake_script)
        self.assertTrue(pod.sealed and pod.classic and pod.done)
        back = dp.Pod.load(pod.folder)
        self.assertTrue(back.sealed)
        self.assertEqual([back.pool(s) for s in range(4)], [pod.pool(s) for s in range(4)])
        self.assertEqual([c.name for c in back.cards], [c.name for c in pod.cards])
        self.assertEqual(back.draft.opened(0), pod.draft.opened(0))
        self.assertEqual(back.source, {"kind": "set", "key": "M20", "name": "Core Set 2020"})
        self.assertEqual(dp.unfinished(self.root, kind="sealed").id, pod.id)
        self.assertIsNone(dp.unfinished(self.root))                       # the cube draft's window never offers it
        self.assertIn("sealed - packs opened", back.progress_text())
        pod.save_decks(pod.build_all(), os.path.join(self.tmp, "lib"), self.tmp)
        self.assertIsNone(dp.unfinished(self.root, kind="sealed"))         # saved: no longer offered

    def test_a_cube_pool_keeps_the_cubes_rule_and_basics(self):
        cube, _n = cs.load("turbo")
        check = cs.check_forge(cube.cards, every_card_known)
        pod = dp.Pod.new_sealed(sl.find_source("cube", "turbo"), seed=3, root=self.root, cube=cube, check=check)
        self.assertEqual((pod.rules, len(pod.pool(0)), pod.source["kind"]), (("turbo",), 90, "cube"))
        text = pod.deck_text(1, pod.build(1))
        self.assertIn("# rules: turbo", text)
        self.assertIn("# sealed: turbo", text)

    def test_pool_to_builder_to_a_40_card_deck(self):
        pod = dp.Pod.new_sealed(sl.find_source("set", "M21"), seed=8, root=self.root, lookup=fake_script)
        deck = pod.build(0)
        b = db.Builder(pod, deck)
        self.assertEqual((b.size, b.total()), (40, 40))
        first = b.deck().spells[0]
        b.remove(first)
        self.assertEqual(b.total(), 39)
        self.assertTrue(b.blocking() == [] and b.problems())               # 39: said, not blocking
        b.suggest_lands()
        self.assertEqual(b.total(), 40)
        self.assertTrue(b.auto_build())
        main = list(b.deck().spells + b.deck().lands) + [n for n, k in b.deck().basics.items() for _ in range(k)]
        self.assertEqual(dd.check_classic(pod.cards, pod.pool(0), main, pod.station), [])
        self.assertNotIn("Wastes", pod.station.values())                   # a set's five basics

    def test_the_ai_decks_are_legal_over_20_seeds(self):
        lookup = forge_lookup()
        sizes, colours, problems = [], {}, []
        for seed in range(1, 21):
            pod = dp.Pod.new_sealed(sl.find_source("set", sl.SET_ORDER[seed % len(sl.SET_ORDER)]), seed=seed, root=self.root,
                                    lookup=lookup)
            for s in (1, 2, 3):
                deck = pod.build(s)
                sizes.append(dd.deck_size(deck))
                colours[len(deck.identity)] = colours.get(len(deck.identity), 0) + 1
                problems += pod.problems(s, deck)
        self.assertEqual(problems, [])
        self.assertGreaterEqual(min(sizes), 40)
        self.assertGreaterEqual(colours.get(2, 0), 45, colours)            # two colours mostly (of 60)
        print(f"\nSEALED1 AI decks over 20 seeds: sizes {min(sizes)}-{max(sizes)}, colours {dict(sorted(colours.items()))}")

    def test_the_deck_files(self):
        pod = dp.Pod.new_sealed(sl.find_source("set", "M21"), seed=8, root=self.root, lookup=fake_script)
        decks = pod.build_all()
        entries = pod.save_decks(decks, os.path.join(self.tmp, "lib"), self.tmp, by_hand=(0,))
        self.assertTrue(all(e.ok and e.format == "draft" and len(e.deck) >= 40 for e in entries))
        self.assertIn(" sealed - You - ", entries[0].name)
        with open(entries[0].path, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("# format: draft\n# draft: "))
        self.assertIn("# sealed: M21\n", text)
        self.assertIn("Sealed of Core Set 2021 (M21)", text)
        self.assertIn("opened by you, built by hand", text)
        self.assertEqual(ft.draft_of(entries[0])["sealed"], "M21")


class ScreenTests(unittest.TestCase):
    """The Sealed window through the real table (headless)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sealed1_screens_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pods = os.path.join(self.tmp, "pods")
        self.lib = os.path.join(self.tmp, "my_decks")
        self.samples = os.path.join(self.tmp, "sample_decks")
        os.makedirs(self.samples)
        shutil.copy(os.path.join(HERE, "sample_decks", "standard_red_aggro.txt"), self.samples)
        self.dirs = (self.lib, self.samples, self.tmp)
        self.enterContext(mock.patch.object(cs, "forge_script_lookup", lambda runtime=None: fake_script))
        self.enterContext(mock.patch.object(dp, "pods_dir", lambda: self.pods))

    def gui(self, size=(1360, 840), scale=None):
        self.launcher = FakeLauncher()
        g = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), settings_path=None, window_size=size, launcher=self.launcher,
                          deck_dirs=self.dirs)
        if scale is not None:
            g.text_scale = scale
        self.addCleanup(self.close, g)
        g.open_boot(splash=False)
        frame(g, 2)
        return g

    @staticmethod
    def close(g):
        with mock.patch.object(ft.pygame, "quit"):
            g.shutdown()

    @staticmethod
    def btn(flow, name):
        return next(r for r, n in flow.buttons if n == name).center

    def open_sealed(self, g):
        click(g, next(r for r, n in g.boot.buttons if n == "draft").center)
        flow = g.modal
        self.assertIsInstance(flow, ds.DraftFlow)
        if flow.job is not None:
            flow.job.thread.join(20)
        frame(g)
        click(g, self.btn(flow, "mode_sealed"))
        flow = g.modal
        self.assertIsInstance(flow, ss.SealedFlow)
        frame(g)
        return flow

    def open_packs(self, g, flow):
        click(g, self.btn(flow, "start"))
        if flow.opening is not None:
            flow.opening.join(30)
        frame(g, 2)

    def test_draft_then_sealed_open_reveal_decks_and_play_one_ai(self):
        g = self.gui()
        flow = self.open_sealed(g)
        self.assertEqual(flow.chosen, ("set", "FDN"))
        click(g, self.btn(flow, "src_set:M21"))
        self.assertEqual(flow.chosen, ("set", "M21"))
        self.open_packs(g, flow)
        self.assertEqual((flow.stage, flow.reveal), ("open", 0))
        self.assertEqual(len(flow.tiles), len(flow.pod.draft.opened(0)[0]))
        for k in range(1, 6):
            click(g, self.btn(flow, "next_pack"))
            self.assertEqual(flow.reveal, k)
        click(g, self.btn(flow, "next_pack"))                             # "Build the decks" on the sixth
        self.assertEqual(flow.stage, "decks")
        frame(g)
        click(g, self.btn(flow, "versus_3"))
        self.assertEqual(flow.opponent, 3)
        click(g, self.btn(flow, "save"))
        self.assertTrue(flow.done)
        self.assertIsNone(g.sealed_gauntlet)
        self.assertEqual(g.sealed_source, {"kind": "set", "key": "M21"})
        mine = next(e for e in g.menu.in_format() if e.id == g.menu.mine_id)
        opp = next(e for e in g.menu.in_format() if e.id == g.menu.opps[0])
        self.assertTrue(mine.name.endswith(mine.name.split(" - ")[-1]) and " sealed - You - " in mine.name)
        self.assertIn(" sealed - AI 3 - ", opp.name)
        self.assertEqual(g.menu.count, 1)

    def test_the_gauntlet_chooses_ai_1_first_and_remembers_all_three(self):
        g = self.gui()
        flow = self.open_sealed(g)
        self.open_packs(g, flow)
        click(g, self.btn(flow, "skip"))
        frame(g)
        click(g, self.btn(flow, "gauntlet"))
        self.assertTrue(flow.gauntlet and all(flow.is_versus(s) for s in (1, 2, 3)))
        click(g, self.btn(flow, "save"))
        gt = g.sealed_gauntlet
        self.assertEqual((len(gt["opps"]), gt["names"]), (3, ["AI 1", "AI 2", "AI 3"]))
        opp = next(e for e in g.menu.in_format() if e.id == g.menu.opps[0])
        self.assertEqual(opp.path, gt["opps"][0])

    def test_save_and_leave_keeps_the_pool_and_sealed_continues_it(self):
        g = self.gui()
        flow = self.open_sealed(g)
        self.open_packs(g, flow)
        pool = flow.pod.pool(0)
        g.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode=""))
        frame(g)
        self.assertTrue(flow.done)
        again = self.open_sealed(g)
        self.assertIsNotNone(again.resume)
        self.assertFalse(again.ready())
        click(g, self.btn(again, "continue"))
        self.assertEqual((again.stage, again.pod.pool(0)), ("open", pool))
        draft = g.modal
        g.modal = None
        g.open_draft()
        self.assertIsNone(g.modal.resume)                                  # the cube draft's window doesn't offer it

    def test_a_too_small_cube_cannot_be_opened(self):
        g = self.gui()
        flow = self.open_sealed(g)
        click(g, self.btn(flow, "src_cube:2edc8e87-440c-4e63-8c93-1d2842de4909"))
        flow.job.thread.join(20)
        frame(g)
        self.assertFalse(flow.ready())
        self.assertTrue(any("needs 360 cards" in t for t, _c in flow.status_lines()))

    def test_the_window_fits_at_the_briefs_sizes(self):
        for size, scale in BRIEF_SIZES:
            with self.subTest(size=size, scale=scale):
                g = self.gui(size, scale)
                flow = self.open_sealed(g)
                self.check_fit(g, flow, "setup")
                self.open_packs(g, flow)
                self.check_fit(g, flow, "open")
                click(g, self.btn(flow, "skip"))
                frame(g)
                self.check_fit(g, flow, "decks")
                click(g, self.btn(flow, "save"))
                g.modal = None

    def check_fit(self, g, flow, stage):
        self.assertEqual(flow.stage, stage)
        win = g.screen.get_rect()
        rects = [(r, n) for r, n in flow.buttons if not n.startswith("versus_")]
        self.assertTrue(rects)
        for r, n in rects:
            self.assertTrue(win.contains(r), (stage, n, r, win))
        for i, (a, na) in enumerate(rects):
            for b, nb in rects[i + 1:]:
                self.assertFalse(a.colliderect(b), (stage, na, nb, a, b))


class GauntletTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sealed1_gauntlet_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lib = os.path.join(self.tmp, "my_decks")
        pod = dp.Pod.new_sealed(sl.find_source("set", "M21"), seed=8, root=os.path.join(self.tmp, "pods"), lookup=fake_script)
        self.entries = pod.save_decks(pod.build_all(), self.lib, self.tmp)
        self.g = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), settings_path=None, window_size=(1360, 840),
                               launcher=RulesLauncher(), deck_dirs=(self.lib, self.lib, self.tmp))
        self.addCleanup(ScreenTests.close, self.g)
        self.g.sealed_gauntlet = {"mine": self.entries[0].path, "opps": [e.path for e in self.entries[1:]],
                                  "names": ["AI 1", "AI 2", "AI 3"]}

    def test_each_game_offers_the_next_ai_until_the_third(self):
        g = self.g
        self.assertIsNone(g.start_game(self.entries[0], self.entries[1], 1, fmt="draft"))
        self.assertEqual(g.stats_source, "sealed")
        labels = [label for label, _f in g.end_extras()]
        self.assertEqual(labels[0], "Next opponent: AI 2")
        dict(g.end_extras())["Next opponent: AI 2"]()
        self.assertEqual(g.current_opponent_path, self.entries[2].path)
        self.assertIn("Next opponent: AI 3", [label for label, _f in g.end_extras()])
        g.gauntlet_next()
        self.assertEqual(g.current_opponent_path, self.entries[3].path)
        self.assertFalse([label for label, _f in g.end_extras() if label.startswith("Next opponent")])

    def test_another_deck_gets_no_next_opponent(self):
        g = self.g
        self.assertIsNone(g.start_game(self.entries[1], self.entries[2], 1, fmt="draft"))
        self.assertFalse([label for label, _f in g.end_extras() if label.startswith("Next opponent")])


class StatsAndSettingsTests(unittest.TestCase):
    def test_a_sealed_game_is_recorded_with_source_sealed(self):
        g = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), settings_path=None, window_size=(1360, 840),
                          launcher=FakeLauncher())
        self.addCleanup(ScreenTests.close, g)
        g.stats_source = "sealed"
        info = g.local_stats_info(("mine", ["theirs"]), "draft")
        self.assertEqual((info["format"], info["source"]), ("draft", "sealed"))
        g.stats_source = None
        self.assertNotIn("source", g.local_stats_info(("mine", ["theirs"]), "draft"))
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        rec = gstats.Recorder(dict(info, source="sealed", folder=tmp))
        rec.note_state({"turn": 1, "players": [{"id": 1, "name": "Karl", "me": True}, {"id": 2, "name": "AI 1", "ai": True}]})
        self.assertEqual(rec.start.get("source"), "sealed")

    def test_the_source_is_remembered(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "settings.json")
        g = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), settings_path=path, window_size=(1360, 840),
                          launcher=FakeLauncher())
        g.sealed_source = {"kind": "cube", "key": "turbo"}
        g.save_settings()
        ScreenTests.close(g)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["sealed_source"], {"kind": "cube", "key": "turbo"})
        g2 = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), settings_path=path, window_size=(1360, 840),
                           launcher=FakeLauncher())
        self.addCleanup(ScreenTests.close, g2)
        self.assertEqual(g2.sealed_source, {"kind": "cube", "key": "turbo"})


@unittest.skipUnless(live.live_enabled(), "needs Forge and Java (tests/live.py)")
class LiveTableTests(unittest.TestCase):
    """A sealed pool's decks (Core Set 2021) played through the real table to game over: 1v1, 20 life, 40 cards each."""

    def setUp(self):
        fc.sync_bridge()
        self.tmp = tempfile.mkdtemp(prefix="sealed1_table_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(mock.patch.object(ft, "DECK_DIR", os.path.join(self.tmp, "decks")))

    def test_a_sealed_game_plays_to_game_over(self):
        from tests.forge_bot import Bot
        pod = dp.Pod.new_sealed(sl.find_source("set", "M21"), seed=21, root=os.path.join(self.tmp, "pods"))
        lib_dir, samples = os.path.join(self.tmp, "my_decks"), os.path.join(self.tmp, "samples")
        os.makedirs(samples)
        entries = pod.save_decks(pod.build_all(), lib_dir, self.tmp)
        settings = os.path.join(self.tmp, "settings.json")
        with open(settings, "w", encoding="utf-8") as f:
            json.dump({"passing_version": 43, "tour_done": 99}, f)
        gui = ft.ForgeTable(fc.ForgeSession("", []), StubStore(), window_size=(1360, 840), settings_path=settings,
                            launcher=ft.Launcher(None, "Karl", seed=2121), saves_dir=os.path.join(self.tmp, "saves"),
                            deck_dirs=(lib_dir, samples, self.tmp))
        self.addCleanup(lambda: ScreenTests.close(gui))
        gui.open_menu()
        self.assertTrue(gui.menu.choose_draft(entries[0].id, [entries[1].id], fmt="draft"))
        gui.menu.start(gui)
        self.assertIsNone(gui.menu, gui.toast)
        self.assertEqual((gui.current_format, gui.stats_source), ("draft", "sealed"))
        # The soak bot plays my seat (tests/forge_bot.py stops at the London mulligan's put-back and some target prompts);
        # it is asked once per question as it stands, as tools/soak.py asks it (soak._question_key).
        from soak_bot import SoakBot
        from tools import soak
        bot, mem, s = SoakBot(seed=2121), {}, gui.session
        t0, seen, turns, modals, last_key, last_at = time.time(), None, set(), set(), None, 0.0
        while time.time() - t0 < 900:
            gui.tick(time.monotonic())
            gui.vs = None
            if gui.modal is not None:
                modals.add(type(gui.modal).__name__)
                gui.modal = None
            st = s.state or {}
            if s.exited or s.fatal or s.game_over:
                break
            if st.get("players") and seen is None and st.get("prompt", {}).get("message"):
                seen = [(p["life"], p.get("handCount", 0) + p.get("libraryCount", 0)) for p in st["players"]]
            if st.get("turn"):
                turns.add(st["turn"])
            while s.infos:
                info = dict(s.infos.popleft())
                info["_seq"] = st.get("inputSeq")
                mem.setdefault("infos", []).append(info)
            if st and (st.get("asking") is not False or s.requests):
                key = soak._question_key(st, s.requests)
                if key != last_key or time.monotonic() - last_at > soak.MOVE_WAIT_SECONDS:
                    last_key, last_at = key, time.monotonic()
                    move = bot.next_action(st, list(s.requests), mem)
                    if move is not None:
                        soak._do(s, move)
            time.sleep(0.02)
        self.assertFalse(s.fatal, s.fatal)
        self.assertTrue(s.game_over, f"no game over after {time.time() - t0:.0f} s, turns {sorted(turns)}, "
                                               f"dialogs {sorted(modals)}, prompt {(gui.state or {}).get('prompt')}")
        self.assertEqual(gui.session.format_used, "constructed")
        self.assertEqual(seen, [(20, 40)] * 2)
        self.assertEqual(gui.session.checks, [])
        print(f"\nSEALED1 live: game over after {len(turns)} turns, {time.time() - t0:.0f} s")


if __name__ == "__main__":
    unittest.main()
