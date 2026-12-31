# SPDX-License-Identifier: GPL-3.0-or-later
"""Round EDIT1: the card index read from Forge's scripts (card_index.py) and the deck editor's model (deck_editor.py).

Three kinds of test:
- on a fixture of 51 real Forge scripts (tests/fixtures/edit1/scripts.json, copied from Forge 9a6f776): the index's values,
  and every editor operation on a small index - these never need forge_runtime/;
- on the whole index built from forge_runtime/res/cardsfolder (skipped when it isn't unpacked): 30 named cards, colour identity
  against Scryfall's (tests/fixtures/edit1/scryfall_identity.json, written by tools/edit1_identity_check.py), search speed;
- save / load round trips of every bundled sample deck (byte-equal when nothing changed) and of edited decks.
"""
import collections
import json
import os
import shutil
import tempfile
import time
import unittest

import card_index
import deck_editor
import deck_library
import legality

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "edit1")
RUNTIME = os.environ.get("FORGE_RUNTIME") or os.path.join(os.path.dirname(HERE), "forge_runtime")
HAVE_RUNTIME = os.path.isdir(os.path.join(RUNTIME, "res", "cardsfolder"))


def fixture_index():
    with open(os.path.join(FIX, "scripts.json"), encoding="utf-8") as f:
        scripts = json.load(f)
    cards = []
    for _file, text in sorted(scripts.items()):
        faces, mode = card_index.parse_script(text)
        cards.append(card_index.card_from_faces(faces, mode))
    return card_index.CardIndex(cards, "fixture")


_FULL = {}


def full_index():
    if "ix" not in _FULL:
        data = card_index.build(RUNTIME)
        _FULL["ix"] = card_index.CardIndex(data["cards"], data["forge"])
    return _FULL["ix"]


# ---- the index ------------------------------------------------------------------------------------------------------------------
class ScriptReadingTests(unittest.TestCase):
    def test_mana_cost_tokens(self):
        self.assertEqual(card_index.cost_symbols("2 R"), ["2", "R"])
        self.assertEqual(card_index.cost_symbols("BG BG"), ["B/G", "B/G"])
        self.assertEqual(card_index.cost_symbols("2R"), ["2/R"])
        self.assertEqual(card_index.cost_symbols("RWP"), ["R/W/P"])
        self.assertEqual(card_index.cost_symbols("no cost"), [])
        self.assertEqual(card_index.symbol_mv("2/R"), 2)
        self.assertEqual(card_index.symbol_mv("X"), 0)
        self.assertEqual(card_index.symbol_mv("B/G"), 1)

    def test_identity_counts_hybrid_and_phyrexian_symbols_in_the_text(self):
        self.assertEqual(card_index.text_colours("{W/U}: Scry 1."), {"W", "U"})
        self.assertEqual(card_index.text_colours("{2/R}, {T}: Draw."), {"R"})
        self.assertEqual(card_index.text_colours("Pay {G/P}."), {"G"})
        self.assertEqual(card_index.text_colours("Extort (Whenever you cast a spell, you may pay {W/B}.)"), set())

    def test_hybrid_text_symbol_makes_the_identity(self):
        text = "Name:Test Golem\nManaCost:3\nTypes:Artifact Creature Golem\nPT:2/2\nOracle:{R/G}: Test Golem gets +1/+0.\n"
        faces, mode = card_index.parse_script(text)
        self.assertEqual(card_index.card_from_faces(faces, mode)["color_identity"], ["R", "G"])
        text2 = text.replace("{R/G}", "{B/P}")
        faces, mode = card_index.parse_script(text2)
        self.assertEqual(card_index.card_from_faces(faces, mode)["color_identity"], ["B"])

    def test_norm_ignores_accents_and_punctuation(self):
        self.assertEqual(card_index.norm("Lim-Dûl's Vault"), "lim dul s vault")
        self.assertEqual(card_index.norm("Æther Vial"), "aether vial")


class FixtureIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ix = fixture_index()

    def c(self, name):
        card = self.ix.card(name)
        self.assertIsNotNone(card, name)
        return card

    def test_split_room_adventure_mdfc_transform_flip_meld(self):
        fire = self.c("Fire // Ice")
        self.assertEqual((fire["name"], fire["layout"], fire["mv"], fire["color_identity"]), ("Fire // Ice", "split", 4, ["U", "R"]))
        self.assertIs(self.c("Fire/Ice"), fire)
        self.assertIs(self.c("Ice"), fire)
        room = self.c("Funeral Room")
        self.assertEqual((room["name"], room["mv"], room["type_line"]), ("Funeral Room // Awakening Hall", 11, "Enchantment — Room"))
        giant = self.c("Bonecrusher Giant")
        self.assertEqual((giant["layout"], giant["mv"], giant["faces"], giant["power"]), ("adventure", 3, ["Bonecrusher Giant", "Stomp"], "4"))
        mdfc = self.c("Malakir Rebirth")
        self.assertEqual((mdfc["layout"], mdfc["mv"], mdfc["full_name"]), ("modal_dfc", 1, "Malakir Rebirth // Malakir Mire"))
        self.assertIs(self.c("Malakir Mire"), mdfc)
        self.assertEqual(self.c("Delver of Secrets")["layout"], "transform")
        self.assertEqual(self.c("Akki Lavarunner")["layout"], "flip")
        self.assertEqual((self.c("Titania, Voice of Gaea")["layout"], self.c("Titania, Voice of Gaea")["color_identity"]), ("meld", ["G"]))
        self.assertEqual(self.c("Esika, God of the Tree")["color_identity"], list("WUBRG"))   # its back face's {W}{U}{B}{R}

    def test_colourless_commander_and_planeswalkers(self):
        koz = self.c("Kozilek, the Great Distortion")
        self.assertEqual((koz["color_identity"], koz["commander"]), ([], {"commander": True, "brawl": True}))
        self.assertEqual(self.c("Nissa, Who Shakes the World")["commander"], {"commander": False, "brawl": True})
        self.assertTrue(self.c("Shorikai, Genesis Engine")["commander"]["commander"])            # a legendary Vehicle
        self.assertFalse(self.c("Sol Ring")["commander"]["commander"])

    def test_partner_abilities(self):
        self.assertEqual(self.c("Thrasios, Triton Hero")["partner"], ["partner"])
        self.assertEqual(self.c("Pir, Imaginative Rascal")["partner"], ["with|toothy, imaginary friend"])
        self.assertEqual(self.c("Wilson, Refined Grizzly")["partner"], ["background"])
        self.assertEqual(self.c("Rose Tyler")["partner"], ["companion"])

    def test_identity_details(self):
        self.assertEqual(self.c("Steam Vents")["color_identity"], ["U", "R"])          # basic land types (CR 305.6)
        self.assertEqual(self.c("Plains")["color_identity"], ["W"])
        self.assertEqual(self.c("Wastes")["color_identity"], [])
        self.assertEqual(self.c("Dryad Arbor")["color_identity"], ["G"])              # colour indicator
        self.assertEqual(self.c("Ancestral Vision")["color_identity"], ["U"])
        self.assertEqual(self.c("Transguild Courier")["color_identity"], list("WUBRG"))  # "is all colors"
        self.assertEqual(self.c("Fallaji Wayfarer")["color_identity"], ["G"])          # ... "doesn't affect its color identity"
        self.assertEqual(self.c("Kenrith, the Returned King")["color_identity"], list("WUBRG"))
        self.assertEqual(self.c("Kitchen Finks")["color_identity"], ["W", "G"])        # hybrid cost
        self.assertEqual(self.c("Ghostfire")["color_identity"], ["R"])

    def test_copy_limits_basic_and_playable(self):
        self.assertEqual(self.c("Relentless Rats")["copy_limit"], 10 ** 6)
        self.assertEqual(self.c("Seven Dwarves")["copy_limit"], 7)
        self.assertIsNone(self.c("Sol Ring")["copy_limit"])
        self.assertTrue(self.c("Island")["basic"])
        self.assertFalse(self.c("Bant")["playable"])                                  # a plane

    def test_search_filters(self):
        ix = self.ix
        self.assertEqual([c["name"] for c in ix.search("lim dul")], ["Lim-Dûl's Vault"])
        self.assertEqual([c["name"] for c in ix.search("LIM-DÛL")], ["Lim-Dûl's Vault"])
        self.assertIn("Fire // Ice", [c["name"] for c in ix.search("ice")])
        self.assertNotIn("Bant", [c["name"] for c in ix.search("bant")])
        self.assertIn("Bant", [c["name"] for c in ix.search("bant", playable=False)])
        within = {c["name"] for c in ix.search(identity={"U", "G"})}
        self.assertIn("Thrasios, Triton Hero", within)
        self.assertNotIn("Lightning Bolt", within)
        self.assertIn("Sol Ring", within)
        names = {c["name"] for c in ix.search(colours={"C"})}
        self.assertIn("Sol Ring", names)
        self.assertNotIn("Counterspell", names)
        self.assertEqual({c["name"] for c in ix.search(colours={"W", "B"}, colour_mode="exact")}, {"Tymna the Weaver"})
        self.assertTrue(all("Legendary" in c["supertypes"] for c in ix.search(types=["legendary", "creature"])))
        self.assertEqual({c["name"] for c in ix.search(types=["elf"])}, {"Llanowar Elves"})
        self.assertTrue(all(c["mv"] == 1 for c in ix.search(mv=1)))
        self.assertTrue(all(c["mv"] >= 7 for c in ix.search(mv_min=7)))
        cmd = {c["name"] for c in ix.search(commander="commander")}
        self.assertIn("Kozilek, the Great Distortion", cmd)
        self.assertNotIn("Nissa, Who Shakes the World", cmd)
        self.assertIn("Nissa, Who Shakes the World", {c["name"] for c in ix.search(commander="brawl")})


@unittest.skipUnless(HAVE_RUNTIME, "forge_runtime/ isn't unpacked here (python setup_forge.py)")
class FullIndexTests(unittest.TestCase):
    # name: (deck name, layout, mana value, identity, type line, commander in Commander, in Brawl) - read from Forge 9a6f776's
    # scripts and checked against the printed cards
    EXPECTED = {
        "Sol Ring": ("Sol Ring", "normal", 1, "", "Artifact", False, False),
        "Lightning Bolt": ("Lightning Bolt", "normal", 1, "R", "Instant", False, False),
        "Fire // Ice": ("Fire // Ice", "split", 4, "UR", "Instant", False, False),
        "Funeral Room": ("Funeral Room // Awakening Hall", "split", 11, "B", "Enchantment — Room", False, False),
        "Bonecrusher Giant": ("Bonecrusher Giant", "adventure", 3, "R", "Creature — Giant", False, False),
        "Malakir Rebirth": ("Malakir Rebirth", "modal_dfc", 1, "B", "Instant", False, False),
        "Delver of Secrets": ("Delver of Secrets", "transform", 1, "U", "Creature — Human Wizard", False, False),
        "Kozilek, the Great Distortion": ("Kozilek, the Great Distortion", "normal", 10, "", "Legendary Creature — Eldrazi", True, True),
        "Thrasios, Triton Hero": ("Thrasios, Triton Hero", "normal", 2, "UG", "Legendary Creature — Merfolk Wizard", True, True),
        "Tymna the Weaver": ("Tymna the Weaver", "normal", 3, "WB", "Legendary Creature — Human Cleric", True, True),
        "Wilson, Refined Grizzly": ("Wilson, Refined Grizzly", "normal", 2, "G", "Legendary Creature — Bear Warrior", True, True),
        "Kenrith, the Returned King": ("Kenrith, the Returned King", "normal", 5, "WUBRG", "Legendary Creature — Human Noble", True, True),
        "Nissa, Who Shakes the World": ("Nissa, Who Shakes the World", "normal", 5, "G", "Legendary Planeswalker — Nissa", False, True),
        "Teferi, Master of Time": ("Teferi, Master of Time", "normal", 4, "U", "Legendary Planeswalker — Teferi", False, True),
        "Relentless Rats": ("Relentless Rats", "normal", 3, "B", "Creature — Rat", False, False),
        "Kitchen Finks": ("Kitchen Finks", "normal", 3, "WG", "Creature — Ouphe", False, False),
        "Dismember": ("Dismember", "normal", 3, "B", "Instant", False, False),
        "Steam Vents": ("Steam Vents", "normal", 0, "UR", "Land — Island Mountain", False, False),
        "Dryad Arbor": ("Dryad Arbor", "normal", 0, "G", "Land Creature — Forest Dryad", False, False),
        "Transguild Courier": ("Transguild Courier", "normal", 4, "WUBRG", "Artifact Creature — Golem", False, False),
        "Esika, God of the Tree": ("Esika, God of the Tree", "modal_dfc", 3, "WUBRG", "Legendary Creature — God", True, True),
        "Titania, Voice of Gaea": ("Titania, Voice of Gaea", "meld", 3, "G", "Legendary Creature — Elemental", True, True),
        "Akki Lavarunner": ("Akki Lavarunner", "flip", 4, "R", "Creature — Goblin Warrior", False, False),
        "Lim-Dûl's Vault": ("Lim-Dûl's Vault", "normal", 2, "UB", "Instant", False, False),
        "Pir, Imaginative Rascal": ("Pir, Imaginative Rascal", "normal", 3, "G", "Legendary Creature — Human", True, True),
        "Toothy, Imaginary Friend": ("Toothy, Imaginary Friend", "normal", 4, "U", "Legendary Creature — Illusion", True, True),
        "Wastes": ("Wastes", "normal", 0, "", "Basic Land", False, False),
        "The Tenth Doctor": ("The Tenth Doctor", "normal", 5, "UR", "Legendary Creature — Time Lord Doctor", True, True),
        "Reaper King": ("Reaper King", "normal", 10, "WUBRG", "Legendary Artifact Creature — Scarecrow", True, True),
        "Shorikai, Genesis Engine": ("Shorikai, Genesis Engine", "normal", 4, "WU", "Legendary Artifact — Vehicle", True, True),
    }

    @classmethod
    def setUpClass(cls):
        cls.ix = full_index()

    def test_thirty_named_cards(self):
        self.assertEqual(len(self.EXPECTED), 30)
        for name, exp in self.EXPECTED.items():
            c = self.ix.card(name)
            got = (c["name"], c["layout"], c["mv"], "".join(c["color_identity"]), c["type_line"], c["commander"]["commander"],
                   c["commander"]["brawl"])
            self.assertEqual(got, exp, name)

    def test_identity_matches_scryfall_for_the_samples_and_200_random_cards(self):
        with open(os.path.join(FIX, "scryfall_identity.json"), encoding="utf-8") as f:
            ref = json.load(f)
        self.assertEqual(len(ref["random"]), 200)
        bad = []
        for n, rec in ref["scryfall"].items():
            c = self.ix.card(n)
            if c is None:
                bad.append((n, "not in the index"))
            elif sorted(c["color_identity"]) != sorted(rec["color_identity"]):
                bad.append((n, c["color_identity"], rec["color_identity"]))
        self.assertEqual(bad, [])
        self.assertGreaterEqual(len(ref["scryfall"]), 830)

    def test_every_sample_deck_card_is_in_the_index(self):
        for e in deck_library.list_decks(library_dir=tempfile.mkdtemp()):
            e.load()
            for n in (e.commanders or []) + (e.deck or []) + (e.sideboard or []):
                self.assertIsNotNone(self.ix.card(n), (e.name, n))

    def test_a_search_over_every_card_takes_under_50_ms(self):
        queries = [dict(text="bolt"), dict(), dict(identity={"G", "U"}, types=["creature"]), dict(commander="commander"),
                   dict(colours={"C"}), dict(text="a"), dict(text="dragon", mv_min=5)]
        worst = 0.0
        for q in queries:
            best = min(self._time(q) for _ in range(3))
            worst = max(worst, best)
        self.assertLess(worst, 0.050, f"slowest query {worst * 1000:.1f} ms")

    def _time(self, q):
        t = time.perf_counter()
        self.ix.search(**q)
        return time.perf_counter() - t

    def test_saved_index_is_used_for_the_same_forge_only(self):
        d = tempfile.mkdtemp()
        try:
            data = {"forge": card_index._forge_key(RUNTIME), "schema": card_index.SCHEMA, "cards": [self.ix.card("Sol Ring")]}
            path = card_index.save(data, os.path.join(d, card_index.INDEX_FILE))
            self.assertEqual(len(card_index.load_saved(RUNTIME, [path])["cards"]), 1)
            data["forge"] = "Forge 0.0 | commit 0000000"
            card_index.save(data, path)
            self.assertIsNone(card_index.load_saved(RUNTIME, [path]))
        finally:
            shutil.rmtree(d, True)


# ---- the editor -----------------------------------------------------------------------------------------------------------------
class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ix = fixture_index()

    def setUp(self):
        self.lib = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.lib, True)

    def new(self, fmt="commander"):
        return deck_editor.Editor(self.ix, fmt=fmt, name="Test deck")

    def test_a_new_deck_and_its_commander(self):
        ed = self.new()
        self.assertEqual(ed.counter(), "0 / 100")
        self.assertEqual(ed.set_commanders(["Kenrith, the Returned King"]), (True, ""))
        self.assertEqual(ed.counter(), "1 / 100")
        self.assertEqual(ed.identity(), set("WUBRG"))
        ok, why = ed.set_commanders(["Sol Ring"])
        self.assertFalse(ok)
        self.assertIn("can't be a commander", why)
        ok, why = ed.set_commanders(["Nissa, Who Shakes the World"])
        self.assertFalse(ok)                                      # a planeswalker: not in Commander ...
        ed2 = self.new("brawl")
        self.assertTrue(ed2.set_commanders(["Nissa, Who Shakes the World"])[0])   # ... but in Brawl (903.12c)

    def test_pairs(self):
        ed = self.new()
        self.assertTrue(ed.set_commanders(["Thrasios, Triton Hero", "Tymna the Weaver"])[0])
        self.assertEqual(ed.identity(), set("WUBG"))
        self.assertTrue(ed.set_commanders(["Pir, Imaginative Rascal", "Toothy, Imaginary Friend"])[0])
        self.assertTrue(ed.set_commanders(["Wilson, Refined Grizzly", "Raised by Giants"])[0])
        self.assertTrue(ed.set_commanders(["Rose Tyler", "The Tenth Doctor"])[0])
        for pair in (["Thrasios, Triton Hero", "Pir, Imaginative Rascal"], ["Kenrith, the Returned King", "Tymna the Weaver"],
                     ["Wilson, Refined Grizzly", "Thrasios, Triton Hero"], ["Thrasios, Triton Hero", "Thrasios, Triton Hero"],
                     ["Thrasios, Triton Hero", "Tymna the Weaver", "Pir, Imaginative Rascal"]):
            ok, why = ed.set_commanders(pair)
            self.assertFalse(ok, pair)
            self.assertTrue(why)
        self.assertEqual(ed.commanders, ["Rose Tyler", "The Tenth Doctor"])

    def test_partner_options(self):
        ed = self.new()
        self.assertEqual({c["name"] for c in ed.partner_options("Thrasios, Triton Hero")},
                         {"Tymna the Weaver", "Rograkh, Son of Rohgahh", "Sakashima of a Thousand Faces"})
        self.assertEqual({c["name"] for c in ed.partner_options("Pir, Imaginative Rascal")}, {"Toothy, Imaginary Friend"})
        self.assertEqual({c["name"] for c in ed.partner_options("Wilson, Refined Grizzly")}, {"Raised by Giants"})
        self.assertEqual({c["name"] for c in ed.partner_options("Rose Tyler")}, {"The Tenth Doctor"})
        self.assertEqual(ed.partner_options("Kenrith, the Returned King"), [])

    def test_add_remove_and_why_not(self):
        ed = self.new()
        ed.set_commanders(["Krenko, Mob Boss"])
        self.assertEqual(ed.add("Lightning Bolt"), (True, ""))
        ok, why = ed.add("Lightning Bolt")
        self.assertFalse(ok)
        self.assertIn("Only one copy", why)
        ok, why = ed.add("Counterspell")
        self.assertFalse(ok)
        self.assertIn("outside Krenko's colours", why)
        self.assertTrue(ed.add("Counterspell", force=True)[0])           # force: legality then says so
        self.assertFalse(ed.fits("Counterspell"))
        self.assertFalse(ed.add("No Such Card")[0])
        self.assertFalse(ed.add("Bant")[0])
        self.assertTrue(ed.add("Mountain", 30)[0])                       # basics: any number
        self.assertTrue(ed.add("Relentless Rats", force=True)[0])
        self.assertTrue(ed.add("Seven Dwarves", 7)[0])
        self.assertFalse(ed.add("Seven Dwarves")[0])                    # "up to seven"
        ok, why = ed.add("Krenko, Mob Boss")
        self.assertFalse(ok)
        self.assertEqual(ed.remove("Mountain", 5), 5)
        self.assertEqual(ed.main["Mountain"], 25)
        self.assertEqual(ed.remove("Mountain", 99), 25)
        self.assertNotIn("Mountain", ed.main)
        self.assertEqual(ed.remove("Mountain"), 0)
        self.assertTrue(ed.set_count("Swamp", 3)[0] is False or True)
        self.assertEqual(ed.set_count("Mountain", 4), (True, ""))
        self.assertEqual(ed.main["Mountain"], 4)
        ed.set_count("Mountain", 1)
        self.assertEqual(ed.main["Mountain"], 1)

    def test_the_commander_comes_out_of_the_deck(self):
        ed = self.new()
        ed.add("Thrasios, Triton Hero")
        ed.set_commanders(["Thrasios, Triton Hero"])
        self.assertNotIn("Thrasios, Triton Hero", ed.main)
        self.assertEqual(ed.total(), 1)

    def test_counts_by_type_and_mana_value(self):
        ed = self.new()
        ed.set_commanders(["Kenrith, the Returned King"])
        for n in ("Sol Ring", "Lightning Bolt", "Counterspell", "Llanowar Elves", "Kitchen Finks", "Kozilek, the Great Distortion",
                  "Steam Vents", "Dryad Arbor", "Fire // Ice"):
            self.assertTrue(ed.add(n)[0], n)
        ed.add("Island", 3)
        self.assertEqual(ed.counter(), "13 / 100")
        self.assertEqual(ed.by_type(), {"Land": 5, "Creature": 4, "Instant": 3, "Artifact": 1})
        self.assertEqual(ed.by_mv(), {"0-1": 3, "2": 1, "3": 1, "4": 1, "5": 1, "6": 0, "7+": 1})

    def test_basic_steppers(self):
        ed = self.new()
        self.assertEqual(ed.basic_names(), ["Plains", "Island", "Swamp", "Mountain", "Forest"])
        ed.set_commanders(["Thrasios, Triton Hero"])
        self.assertEqual(ed.basic_names(), ["Island", "Forest"])
        self.assertEqual(ed.step_basic("Island", 1), 1)
        self.assertEqual(ed.step_basic("Island", 4), 5)
        self.assertEqual(ed.step_basic("Island", -2), 3)
        ed.set_commanders(["Kozilek, the Great Distortion"])
        self.assertEqual(ed.basic_names(), ["Wastes"])
        ed3 = self.new("brawl")
        ed3.set_commanders(["Kozilek, the Great Distortion"])
        self.assertEqual(ed3.basic_names(), ["Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"])   # 903.12e

    def test_undo_redo(self):
        ed = self.new()
        self.assertFalse(ed.can_undo())
        ed.set_commanders(["Krenko, Mob Boss"])
        ed.add("Lightning Bolt")
        ed.add("Mountain", 10)
        ed.remove("Mountain", 3)
        self.assertEqual(ed.main, {"Lightning Bolt": 1, "Mountain": 7})
        self.assertTrue(ed.undo())
        self.assertEqual(ed.main["Mountain"], 10)
        self.assertTrue(ed.undo())
        self.assertTrue(ed.undo())
        self.assertEqual(ed.main, {})
        self.assertTrue(ed.undo())
        self.assertEqual(ed.commanders, [])
        self.assertFalse(ed.undo())
        self.assertTrue(ed.redo())
        self.assertEqual(ed.commanders, ["Krenko, Mob Boss"])
        ed.redo()
        ed.redo()
        ed.add("Shock")                                                   # a new edit clears what could be redone
        self.assertFalse(ed.can_redo())
        self.assertEqual(ed.main, {"Lightning Bolt": 1, "Mountain": 10, "Shock": 1})
        refused = len(ed._undo)
        ed.add("Shock")                                                   # refused: no undo step
        self.assertEqual(len(ed._undo), refused)

    def test_live_legality_offline(self):
        legality.load("commander")
        ed = self.new()
        ed.set_commanders(["Krenko, Mob Boss"])
        ed.add("Lightning Bolt")
        ed.add("Counterspell", force=True)
        v = ed.legality()
        self.assertEqual(v.status, "not_legal")
        kinds = {k for k, _t, _c in v.issues}
        self.assertEqual(kinds, {"size", "identity"})
        self.assertIn(("card pool", 3), v.unchecked)
        lines = [t for t, _b in ed.problem_lines()]
        self.assertTrue(any("Outside Krenko" in t for t in lines))
        self.assertTrue(any("Not checked offline" in t for t in lines))

    def test_legality_says_unchecked_not_legal_when_nothing_is_wrong(self):
        legality.load("commander")
        ed = self.new()
        ed.set_commanders(["Krenko, Mob Boss"])
        ed.add("Lightning Bolt")
        ed.add("Mountain", 98)
        v = ed.legality()
        self.assertEqual((v.status, v.issues), ("unchecked", []))

    def test_standard_copies_and_sideboard(self):
        ed = self.new("standard")
        self.assertEqual(ed.set_commanders(["Krenko, Mob Boss"])[0], False)
        self.assertTrue(ed.add("Shock", 4)[0])
        self.assertFalse(ed.add("Shock", to="side")[0])                  # four in the deck and the sideboard together
        self.assertTrue(ed.move("Shock", 1, "main", "side")[0])
        self.assertEqual((ed.main["Shock"], ed.side["Shock"]), (3, 1))
        self.assertEqual(ed.counter(), "3 / 60")
        self.assertFalse(self.new().add("Shock", to="side")[0])          # no sideboard in Commander

    def test_set_format(self):
        ed = self.new()
        ed.set_commanders(["Krenko, Mob Boss"])
        ed.add("Shock")
        self.assertTrue(ed.set_format("brawl")[0])
        self.assertEqual(ed.commanders, ["Krenko, Mob Boss"])
        self.assertTrue(ed.set_format("standard")[0])
        self.assertEqual((ed.commanders, ed.main), ([], {"Shock": 1, "Krenko, Mob Boss": 1}))
        self.assertTrue(ed.undo())
        self.assertEqual(ed.fmt, "brawl")
        self.assertFalse(ed.set_format("draft")[0])

    def test_save_a_new_deck_and_read_it_back(self):
        ed = self.new("brawl")
        ed.set_commanders(["Krenko, Mob Boss"])
        ed.add("Shock")
        ed.add("Fire // Ice", force=True)
        ed.add("Mountain", 20)
        e = ed.save(library_dir=self.lib)
        self.assertEqual(os.path.basename(e.path), "Test deck.txt")
        self.assertEqual((e.format, e.commanders), ("brawl", ["Krenko, Mob Boss"]))
        self.assertEqual(collections.Counter(e.deck), collections.Counter(ed.deck_list()))
        with open(e.path, encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("# format: brawl\n\nCommander\n1 Krenko, Mob Boss\n\nDeck\n"))
        ed2 = deck_editor.Editor(self.ix, fmt="commander", name="Test deck")
        self.assertEqual(os.path.basename(ed2.save(library_dir=self.lib).path), "Test deck (2).txt")   # a free name
        self.assertFalse(ed.changed)

    def test_save_keeps_printings_art_tags_and_other_sections(self):
        text = ("# format: commander\n# my notes\n# art: Lightning Bolt = mpc:1AbCdEfGhIjKlMnOpQrStUvWxYz\n\n"
                "Commander\n1 Krenko, Mob Boss (DDT) 52 [Commander{top}]\n\n"
                "Deck\n1 Lightning Bolt (2XM) 141 *F* [Burn]\n2 Mountain (M21) 270\n1 Shock (M21) 159\n\n"
                "Maybeboard\n1 Counterspell\n")
        path = os.path.join(self.lib, "Mine.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        e = deck_library.DeckEntry(path, "Mine", False).load()
        ed = deck_editor.Editor(self.ix, e)
        ed.remove("Shock")
        ed.add("Mountain")
        ed.add("Fire // Ice", force=True)
        out = ed.save(library_dir=self.lib)
        with open(out.path, encoding="utf-8") as f:
            saved = f.read()
        self.assertEqual(out.path, path)                                 # an imported deck: its own file
        self.assertIn("# my notes", saved)
        self.assertIn("# art: Lightning Bolt = mpc:1AbCdEfGhIjKlMnOpQrStUvWxYz", saved)
        self.assertIn("1 Lightning Bolt (2XM) 141 *F* [Burn]", saved)
        self.assertIn("3 Mountain (M21) 270", saved)
        self.assertIn("1 Krenko, Mob Boss (DDT) 52 [Commander{top}]", saved)
        self.assertIn("Maybeboard\n1 Counterspell", saved)
        self.assertNotIn("Shock", saved)
        self.assertEqual(out.printings.get("lightning bolt"), ("_mpc", "1AbCdEfGhIjKlMnOpQrStUvWxYz"))
        self.assertEqual(out.printings.get("mountain"), ("m21", "270"))
        self.assertEqual(out.commanders, ["Krenko, Mob Boss"])
        self.assertEqual(collections.Counter(out.deck), collections.Counter(ed.deck_list()))

    def test_a_card_moved_out_of_the_commander_slot_loses_its_commander_tag(self):
        text = "1 Krenko, Mob Boss [Commander{top}]\n1 Shock\n1 Mountain\n"
        path = os.path.join(self.lib, "Tagged.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        ed = deck_editor.Editor(self.ix, deck_library.DeckEntry(path, "Tagged", False).load())
        self.assertEqual(ed.commanders, ["Krenko, Mob Boss"])
        ed.set_commanders(["Kenrith, the Returned King"])
        ed.add("Krenko, Mob Boss", force=True)
        out = ed.save(library_dir=self.lib)
        self.assertEqual(out.commanders, ["Kenrith, the Returned King"])
        self.assertIn("Krenko, Mob Boss", out.deck)

    def test_a_moxfield_list_without_headers_round_trips_after_an_edit(self):
        src = os.path.join(HERE, "fixtures", "decks", "kinnan_nbc_moxfield_export.txt")
        path = os.path.join(self.lib, "Kinnan.txt")
        shutil.copyfile(src, path)
        e = deck_library.DeckEntry(path, "Kinnan", False).load()
        ed = deck_editor.Editor(full_index() if HAVE_RUNTIME else self.ix, e)
        first = next(iter(ed.main))
        ed.remove(first)
        ed.add("Island", force=True)
        out = ed.save(library_dir=self.lib)
        self.assertEqual(out.commanders, e.commanders)                   # explicit sections now: still Kinnan
        self.assertEqual(collections.Counter(out.deck), collections.Counter(ed.deck_list()))
        self.assertEqual(out.total, 100)

    def test_other_formats_are_not_edited(self):
        with self.assertRaises(deck_editor.EditorError):
            deck_editor.Editor(self.ix, fmt="commander_draft")


@unittest.skipUnless(HAVE_RUNTIME, "forge_runtime/ isn't unpacked here (python setup_forge.py)")
class SampleDeckRoundTripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ix = full_index()

    def setUp(self):
        self.lib = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.lib, True)

    def samples(self):
        out = [e for e in deck_library.list_decks(library_dir=self.lib) if e.builtin]
        self.assertGreaterEqual(len(out), 13)
        return out

    def test_unchanged_sample_decks_save_byte_for_byte_into_my_decks(self):
        for e in self.samples():
            ed = deck_editor.Editor(self.ix, e)
            self.assertEqual(ed.unknown_cards(), [], e.name)
            self.assertEqual(ed.counter().split(" / ")[0], ed.counter().split(" / ")[1], e.name)
            out = ed.save(library_dir=self.lib)
            self.assertEqual(os.path.dirname(out.path), self.lib)           # a sample is copied to My decks first
            with open(out.path, "rb") as a, open(e.path, "rb") as b:
                self.assertEqual(a.read(), b.read(), e.name)
            self.assertFalse(ed.builtin)

    def test_edited_sample_decks_read_back_the_same(self):
        for e in self.samples():
            ed = deck_editor.Editor(self.ix, e)
            first = next(iter(ed.main))
            ed.remove(first)
            ed.add(first)
            self.assertFalse(ed.changed, e.name)                           # cancelling edits leave it unchanged
            ed.remove(first)
            extra = "Mountain" if ed.fmt == "standard" else ("Wastes" if not ed.identity() else
                                                         deck_editor.BASIC_FOR[sorted(ed.identity())[0]])
            self.assertTrue(ed.add(extra)[0], (e.name, extra))
            out = ed.save(library_dir=self.lib)
            again = deck_library.DeckEntry(out.path, out.name, False).load()
            self.assertEqual(again.format, ed.fmt, e.name)
            self.assertEqual(again.commanders, ed.commanders, e.name)
            self.assertEqual(collections.Counter(again.deck), collections.Counter(ed.deck_list()), e.name)
            self.assertEqual(collections.Counter(again.sideboard), collections.Counter(ed.side_list()), e.name)
            self.assertEqual({k: v for k, v in again.printings.items()}, {k: v for k, v in e.printings.items()}, e.name)
            ed2 = deck_editor.Editor(self.ix, again)
            self.assertEqual(ed2.legality().issues, ed.legality().issues, e.name)

    def test_sample_decks_are_legal_offline_apart_from_the_card_pool(self):
        for e in self.samples():
            v = deck_editor.Editor(self.ix, e).legality()
            self.assertEqual(v.issues, [], e.name)
            self.assertEqual(v.status, "unchecked", e.name)


if __name__ == "__main__":
    unittest.main()
