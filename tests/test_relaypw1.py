# SPDX-License-Identifier: GPL-3.0-or-later
"""Round RELAYPW1 (7 Nov 2026), after Round RLY3b removed passwords: the online soak's host lets everyone in by itself, so its game
is never on the relay's public list and its room comes from the system's secure source, not from the game's seed; and a relay
game's line in the summary prints no seed (ORS1). No Forge needed: the host session is a stand-in that notes what it was given."""
import argparse
import os
import random
import tempfile
import unittest
from unittest import mock

from tools import online_soak as osk


class _Host:
    """Stands in for forge_client.HostSession: notes its options and fails at once, so run_game returns without Forge."""
    seen = []

    def __init__(self, deck, name, port, *a, **k):
        _Host.seen.append(k)
        self.hosting, self.exited, self.host_failed = None, False, "stand-in host"
        self.stderr_path = None

    def start(self):
        return self

    def poll(self):
        pass

    def close(self):
        pass


class RelaySoakTests(unittest.TestCase):
    def setUp(self):
        osk._load_modules()
        _Host.seen = []

    def run_once(self, relay, seed=1000):
        sample = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sample_decks")
        pool = sorted(os.path.join(sample, f) for f in os.listdir(sample)
                      if f.endswith(".txt") and osk.soak._file_format(os.path.join(sample, f)) == "commander")[:2]
        args = argparse.Namespace(seed=seed, relay_addr=("127.0.0.1", 9) if relay else None, pool=pool, format="commander",
                                  pods=0.0, concede=0.0, leave=0.0, drops=0.0, resume=0.0)
        with tempfile.TemporaryDirectory() as out, mock.patch.object(osk.fc, "HostSession", _Host):
            r = osk.run_game(0, random.Random(seed), out, cert=None, args=args)
        self.assertEqual(r.ended, "host_failed")
        return r

    def test_the_soaks_host_lets_everyone_in_and_never_asks_to_be_listed(self):
        for relay in (True, False):
            self.run_once(relay)
        for k in _Host.seen:
            self.assertTrue(k["auto_admit"])
            self.assertFalse(k.get("listed"))

    def test_a_game_that_lets_everyone_in_is_not_listed(self):
        import types
        import forge_client as fc
        cert = types.SimpleNamespace(path="host.p12", password="x", fingerprint="ab" * 32)
        with tempfile.TemporaryDirectory() as d:
            dck = os.path.join(d, "host.dck")
            with open(dck, "w", encoding="utf-8") as f:
                f.write("[metadata]\nName=x\n[Main]\n1 Island\n")

            def host(**k):
                return fc.HostSession(dck, "Karl", 36800, cert, os.path.join(d, "in.dck"), relay=("127.0.0.1", 9), **k)
            self.assertIsNone(host(auto_admit=True).listing())
            self.assertEqual(host().listing()["name"], "Karl")                       # a person's game is
            self.assertEqual(host(auto_admit=True, listed=True).listing()["name"], "Karl")      # only when a test asks

    def test_the_room_owes_nothing_to_the_seed(self):
        import relay_agent
        random.seed(1000)
        a = relay_agent.make_room()
        random.seed(1000)
        self.assertNotEqual(a, relay_agent.make_room())

    def test_no_relay_game_line_contains_seed(self):
        r = self.run_once(True)
        self.assertTrue(r.relay)
        self.assertNotIn("seed=", r.line())
        self.assertNotIn("1000", r.line())
        self.assertTrue(r.line().startswith("game 0: decks="))
        self.assertNotIn("seed=", osk.summary_text([r], "2026-11-07 12:00", None, False))

    def test_a_direct_game_line_still_prints_its_seed(self):
        r = self.run_once(False)
        self.assertIn("seed=1000 ", r.line())


class LineTests(unittest.TestCase):
    def test_a_game_that_joined_through_the_relay_prints_no_seed(self):
        r = osk.OnlineResult(3, 4242, ["a.txt", "b.txt"])
        r.via, r.ended, r.turns = "relay", "game_over", 9
        self.assertEqual(r.line().split(" turns=")[0], "game 3: decks=a+b")
        self.assertTrue(r.line().endswith(" via=relay"))

    def test_a_relay_game_that_failed_before_joining_prints_no_seed_either(self):
        r = osk.OnlineResult(3, 4242, ["a.txt", "b.txt"])
        r.relay, r.ended = True, "relay_failed"
        self.assertNotIn("4242", r.line())


if __name__ == "__main__":
    unittest.main()
