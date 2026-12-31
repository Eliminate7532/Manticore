# SPDX-License-Identifier: GPL-3.0-or-later
"""Round TOKENS-ART1: tokens get real Scryfall faces and selectable art. Scryfall is mocked from
tests/fixtures/tokens/scryfall.json (trimmed real-shaped objects). No network."""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import pygame

import art_loader
import art_picker
import card_data
import deck_library as lib
import forge_table as ft
import spawn_art
from card_data import ArtKey
from tests.forge_fake import FakeSession, load_state

FIX = json.load(open(os.path.join(HERE, "tests", "fixtures", "tokens", "scryfall.json"), encoding="utf-8"))


def obj(name):
    return copy.deepcopy(FIX[name])


class FakeResponse:
    def __init__(self, status_code=200, content=b"\xff\xd8\xfake", json_data=None):
        self.status_code = status_code
        self.content = content
        self._json = json_data

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


# ---- 1. the matcher (pure) --------------------------------------------------------------------------------------------------
class MatcherTests(unittest.TestCase):
    def goblin(self, **kw):
        c = {"token": True, "name": "Goblin Token", "type": "Creature - Goblin", "power": 1, "toughness": 1,
             "colors": ["R"], "text": "", "isCreature": True}
        c.update(kw)
        return c

    def test_describe_normalises_the_snapshot(self):
        d = spawn_art.describe(self.goblin())
        self.assertEqual((d.name, d.types, d.power, d.toughness, d.colors), ("goblin", ("creature", "goblin"), "1", "1", "R"))
        self.assertIsNone(spawn_art.describe({"token": True, "name": "Face-down card"}))
        self.assertIsNone(spawn_art.describe({"name": "Sol Ring"}))      # not a token

    def test_all_parts_match_prefers_the_right_text(self):
        d = spawn_art.describe(self.goblin())
        faces = spawn_art.faces(obj("goblin_plain")) + spawn_art.faces(obj("goblin_haste"))
        self.assertEqual(spawn_art.best_match(d, faces)["oracle_id"], "goblin-oracle")
        d2 = spawn_art.describe(self.goblin(text="Haste"))
        self.assertEqual(spawn_art.best_match(d2, faces)["oracle_id"], "goblin-haste-oracle")

    def test_search_match(self):
        d = spawn_art.describe(self.goblin())
        self.assertEqual(spawn_art.search_query(d), '!"Goblin" t:token pow=1 tou=1 c=r')
        self.assertEqual(spawn_art.best_match(d, spawn_art.faces(obj("goblin_plain")))["set"], "tc21")

    def test_no_match_when_pt_differs(self):     # a plant target: dropping the P/T check would make this match
        d = spawn_art.describe(self.goblin(power=2, toughness=2))
        self.assertIsNone(spawn_art.best_match(d, spawn_art.faces(obj("goblin_plain"))))

    def test_no_match_when_colour_or_name_differs(self):
        self.assertIsNone(spawn_art.best_match(spawn_art.describe(self.goblin(colors=["G"])), spawn_art.faces(obj("goblin_plain"))))
        self.assertIsNone(spawn_art.best_match(spawn_art.describe(self.goblin(name="Soldier Token")),
                                               spawn_art.faces(obj("goblin_plain"))))

    def test_a_colourless_treasure(self):
        c = {"token": True, "name": "Treasure", "type": "Artifact - Treasure", "colors": [],
             "text": "{T}, Sacrifice this artifact: Add one mana of any color.", "isCreature": False}
        d = spawn_art.describe(c)
        self.assertEqual((d.power, d.toughness, d.colors), (None, None, ""))
        self.assertEqual(spawn_art.search_query(d), '!"Treasure" t:token c=c')
        self.assertEqual(spawn_art.best_match(d, spawn_art.faces(obj("treasure")))["oracle_id"], "treasure-oracle")

    def test_key_names_and_printing_keys(self):
        self.assertEqual(spawn_art.key_name("Goblin"), "Goblin (token)")
        self.assertTrue(spawn_art.is_token_key_name("Goblin (token)"))
        self.assertEqual(spawn_art.face_name_of("Goblin (token)"), "Goblin")
        self.assertTrue(spawn_art.is_token_printing_key(spawn_art.printing_key("TC21", "12")))


# ---- 2. the store -----------------------------------------------------------------------------------------------------------
class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        base = Path(self.tmp)
        for attr, sub in (("IMAGE_CACHE_DIR", "images"), ("IMAGE_CACHE_DIR_LARGE", "images_large"),
                          ("IMAGE_CACHE_DIR_ART", "images_art"), ("IMAGE_CACHE_DIR_SMALL", "images_small"),
                          ("DATA_CACHE_FILE", "card_data.json"), ("CACHE_DIR", "")):
            p = mock.patch.object(card_data, attr, base / sub if sub else base)
            p.start()
            self.addCleanup(p.stop)
        with mock.patch("time.sleep"):
            self.store = card_data.CardDataStore()
        sleep = mock.patch("card_data.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def desc(self, text=""):
        return spawn_art.describe({"token": True, "name": "Goblin Token", "type": "Creature - Goblin", "power": 1,
                                   "toughness": 1, "colors": ["R"], "text": text, "isCreature": True})

    def test_match_token_via_all_parts(self):
        with mock.patch.object(self.store, "_session") as sess:
            sess.get.return_value = FakeResponse(json_data=obj("goblin_plain"))
            face = self.store.match_token(self.desc(), ("goblin-id",))
        self.assertEqual((face["oracle_id"], face["set"], face["cn"]), ("goblin-oracle", "tc21", "12"))
        # cached: no second request
        self.assertEqual(self.store.match_token(self.desc(), ("goblin-id",))["set"], "tc21")
        self.assertEqual(sess.get.call_count, 1)
        self.assertIsNotNone(self.store.peek_token_match(self.desc(), ("goblin-id",)))

    def test_match_token_falls_back_to_a_search(self):
        with mock.patch.object(self.store, "_session") as sess:
            sess.get.side_effect = [FakeResponse(json_data={"data": [obj("goblin_plain"), obj("goblin_haste")]})]
            face = self.store.match_token(self.desc(), ())                 # no creator ids -> search
        self.assertEqual(face["oracle_id"], "goblin-oracle")
        self.assertIn("/cards/search", sess.get.call_args[0][0])

    def test_no_match_is_cached_as_false_not_retry(self):
        with mock.patch.object(self.store, "_session") as sess:
            sess.get.return_value = FakeResponse(json_data={"data": []})
            self.assertIsNone(self.store.match_token(self.desc(), ()))
        self.assertIs(self.store.peek_token_match(self.desc(), ()), False)

    def test_scryfall_down_returns_retry_and_is_not_cached(self):
        import requests
        with mock.patch.object(self.store, "_session") as sess:
            sess.get.side_effect = requests.ConnectionError("offline")
            self.assertIs(self.store.match_token(self.desc(), ()), spawn_art.RETRY)
        self.assertIsNone(self.store.peek_token_match(self.desc(), ()))

    def test_token_printing_downloads_its_own_file_and_never_a_real_card(self):
        with mock.patch.object(self.store, "_session") as sess:
            sess.get.side_effect = [FakeResponse(json_data=obj("goblin_plain")), FakeResponse()]
            key = ArtKey(spawn_art.key_name("Goblin"), "tc21", "12")
            path = self.store.get_image_path(key)
        self.assertTrue(path.endswith("goblin__token___tc21_12.jpg"))
        self.assertEqual(sess.get.call_args[0][0], "https://img/goblin_tc21.jpg")

    def test_a_failed_token_printing_does_not_fall_back_to_a_real_card(self):
        with mock.patch.object(self.store, "_session") as sess:
            sess.get.side_effect = [FakeResponse(404)]
            key = ArtKey(spawn_art.key_name("Goblin"), "zzz", "9")
            self.assertIsNone(self.store.get_image_path(key))             # not a real card named "Goblin (token)"
        self.assertEqual(sess.get.call_count, 1)

    def test_token_printings_list(self):
        page = {"data": [obj("goblin_plain"), obj("goblin_haste"), obj("treasure")]}
        with mock.patch.object(self.store, "_session") as sess:
            sess.get.return_value = FakeResponse(json_data=page)
            got = self.store.token_printings(self.desc())
        # only the matching goblin printings (same name/type/pt/colours), newest kept in list order
        self.assertEqual({(p["set"], p["cn"]) for p in got}, {("tc21", "12"), ("tktk", "5")})


# ---- 3. the deck file -------------------------------------------------------------------------------------------------------
class DeckFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "deck.txt")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("# format: commander\nCommander\n1 Krenko, Mob Boss\n\nDeck\n30 Mountain\n")
        self.entry = lib.DeckEntry(self.path, "deck", False)

    def test_token_art_line_round_trips(self):
        oracle = "a1b2c3d4-e5f6-4788-99aa-bbccddeeff00"
        lib.set_token_art(self.entry, "Goblin", "tc21", "12", oracle)
        text = open(self.path, encoding="utf-8").read()
        self.assertIn("# token-art: Goblin = tc21/12 " + oracle, text)
        self.assertEqual(lib.token_art_lines(text), [("tc21", "12", oracle)])
        e2 = lib.DeckEntry(self.path, "deck", False).load()
        self.assertEqual(e2.printings[spawn_art.printing_key("tc21", "12")], ("tc21", "12", oracle))
        # the card lines are untouched (still Moxfield-pasteable)
        self.assertIn("1 Krenko, Mob Boss", text)
        self.assertEqual(e2.commanders, ["Krenko, Mob Boss"])

    def test_replacing_and_removing(self):
        oracle = "a1b2c3d4-e5f6-4788-99aa-bbccddeeff00"
        lib.set_token_art(self.entry, "Goblin", "tc21", "12", oracle)
        lib.set_token_art(self.entry, "Goblin", "ttsr", "7", oracle)     # same oracle -> replaces, one line
        text = open(self.path, encoding="utf-8").read()
        self.assertEqual(text.count("# token-art:"), 1)
        self.assertIn("ttsr/7", text)
        lib.set_token_art(self.entry, "Goblin", None, None, oracle)      # remove
        self.assertNotIn("# token-art:", open(self.path, encoding="utf-8").read())

    def test_an_old_deck_file_without_a_token_line_loads(self):
        e = lib.DeckEntry(self.path, "deck", False).load()
        self.assertEqual(e.commanders, ["Krenko, Mob Boss"])
        self.assertEqual(len([k for k in e.printings if spawn_art.is_token_printing_key(k)]), 0)

    def test_a_sample_deck_is_refused(self):
        s = lib.DeckEntry(self.path, "deck", True)
        with self.assertRaises(lib.DeckImportError):
            lib.set_token_art(s, "Goblin", "tc21", "12", "a1b2c3d4-e5f6-4788-99aa-bbccddeeff00")


# ---- 4. the table -----------------------------------------------------------------------------------------------------------
class TokenStore:
    """A fake store that already knows the Krenko card and the goblin match (no network)."""
    last_error = None

    def __init__(self, folder):
        self.folder = folder
        self._cards = {"krenko, mob boss": obj("krenko")}
        self._matches = {}
        self._objs = {"goblin-id": obj("goblin_plain")}

    def peek_card(self, name):
        return self._cards.get(name.strip().lower())

    def seed_match(self, desc, ids, face):
        self._matches[(desc, tuple(ids))] = face

    def peek_token_match(self, desc, ids=()):
        return self._matches.get((desc, tuple(ids)))

    def peek_token_object(self, sid):
        return self._objs.get(sid)

    def peek_token_printings(self, desc):
        return [{"set": "tc21", "cn": "12", "oracle_id": "goblin-oracle", "name": "Goblin"}]

    def peek_image_path(self, key, size="normal"):
        return None

    def get_image_path(self, key, size="normal"):
        return None

    def prefetch_cards(self, names):
        return 0


class TableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = TokenStore(self.tmp)
        st = copy.deepcopy(load_state("main1_lands"))
        self.me = st["me"]
        self.gui = ft.ForgeTable(FakeSession(st, None), self.store, settings_path=None, window_size=(1360, 840))
        self.gui.art.custom = {}
        self.gui.set_table_card_names({"Krenko, Mob Boss"})

    def goblin(self, controller=None, **kw):
        c = {"id": 700, "token": True, "name": "Goblin Token", "type": "Creature - Goblin", "power": 1, "toughness": 1,
             "colors": ["R"], "text": "", "isCreature": True, "controller": self.me if controller is None else controller,
             "zone": "Battlefield"}
        c.update(kw)
        return c

    def test_creator_ids_come_from_all_parts(self):
        self.assertEqual(self.gui.creator_token_ids(), ("goblin-id",))

    def test_token_key_uses_the_match(self):
        desc = spawn_art.describe(self.goblin())
        self.store.seed_match(desc, ("goblin-id",), spawn_art.faces(obj("goblin_plain"))[0])
        key = self.gui.token_key(self.goblin())
        self.assertEqual(key, ArtKey("Goblin (token)", "tc21", "12"))
        self.assertIsNotNone(self.gui.art_name(self.goblin()))            # a real picture now
        self.assertEqual(self.gui.art_key(self.goblin()), key)

    def test_no_match_means_a_stand_in(self):
        self.store._matches.clear()                                       # peek returns None -> queued, None for now
        with mock.patch.object(self.gui.art, "token_match", return_value=None):
            self.assertIsNone(self.gui.token_key(self.goblin()))
            self.assertIsNone(self.gui.art_name(self.goblin()))           # a drawn stand-in

    def test_a_token_that_is_a_copy_of_a_real_card_is_unchanged(self):
        self.gui.art.imgs["Consecrated Sphinx"] = pygame.Surface(art_loader.SOURCE_SIZE)
        c = self.goblin(name="Consecrated Sphinx", oracleName="Consecrated Sphinx")
        self.assertEqual(self.gui.art_name(c), "Consecrated Sphinx")
        self.assertEqual(self.gui.art_key(c), "Consecrated Sphinx")      # the real card, not a token key

    def test_the_owner_decks_chosen_token_printing_wins(self):
        desc = spawn_art.describe(self.goblin())
        self.store.seed_match(desc, ("goblin-id",), spawn_art.faces(obj("goblin_plain"))[0])
        self.gui.set_seat_printings([{spawn_art.printing_key("ttsr", "7"): ("ttsr", "7", "goblin-oracle")}])
        self.assertEqual(self.gui.token_key(self.goblin()), ArtKey("Goblin (token)", "ttsr", "7"))


# ---- 5. the Card art window -------------------------------------------------------------------------------------------------
class FakeLauncher:
    runtime = None


class PickerTests(unittest.TestCase):
    def deck(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        path = os.path.join(self.tmp, "deck.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# format: commander\nCommander\n1 Krenko, Mob Boss\n\nDeck\n30 Mountain\n")
        return lib.DeckEntry(path, "deck", False).load()

    def gui(self, size=(1360, 840)):
        store = TokenStore(tempfile.mkdtemp())
        g = ft.ForgeTable(FakeSession(None, None), store, settings_path=None, window_size=size, launcher=FakeLauncher())
        g.art.custom = {}
        return g

    def test_the_grid_shows_a_token_tile_and_opening_it_lists_printings(self):
        entry = self.deck()
        g = self.gui()
        picker = art_picker.ArtPicker(type("M", (), {"library_dir": self.tmp, "base_dir": HERE})(), entry)
        g.modal = picker
        g.render()
        self.assertEqual(picker.tokens(g), [("goblin-id", "Goblin", "Token Creature — Goblin")])
        values = [v for _r, v in picker.tiles]
        self.assertIn(("token", "goblin-id"), values)
        picker.open_token("goblin-id")
        g.render()
        self.assertEqual(picker.token_label(g), "Goblin")
        self.assertIn(None, [v for _r, v in picker.tiles])               # a Default tile

    def test_picking_a_token_printing_writes_the_line(self):
        g = self.gui()
        entry = self.deck()
        picker = art_picker.ArtPicker(type("M", (), {"library_dir": self.tmp, "base_dir": HERE})(), entry)
        g.modal = picker
        picker.open_token("goblin-id")
        picker.pick_token(g, ("tc21", "12"))
        text = open(entry.path, encoding="utf-8").read()
        self.assertIn("# token-art: Goblin = tc21/12 goblin-oracle", text)

    def test_the_window_fits_at_five_sizes_with_token_tiles(self):
        for size in [(900, 600), (1100, 700), (1360, 840), (1920, 1080), (4096, 2019)]:
            with self.subTest(size=size):
                entry = self.deck()
                g = self.gui(size)
                picker = art_picker.ArtPicker(type("M", (), {"library_dir": self.tmp, "base_dir": HERE})(), entry)
                g.modal = picker
                g.render()
                picker.open_token("goblin-id")
                g.render()
                for rect, _v in picker.tiles:
                    self.assertTrue(picker.area.colliderect(rect))


if __name__ == "__main__":
    unittest.main()
