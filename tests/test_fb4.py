# SPDX-License-Identifier: GPL-3.0-or-later
"""Round FB4 (30 Dec 2026, Karl: "include any other updates to forge since my last update"): Forge a2643644 -> 0d5b72f9.

  CopyTests    ComputerUtilMana keeps Manticore's order beside Forge's new color fixers
  SoakTests    a refused attack is a question now (OK / Show legal attacks): the soak bot reads it as the old refusal and the
               loop rule still counts it
  CardTests    new cards are known to the bundled Forge
  LiveTests    what Forge changed around the bridge: scry still asks with Forge's own question (never the unanswered pile
               dialog), a refused attack reaches the table as that question, a "you may" trigger asks and both answers work
"""
import os
import random
import sys
import time
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import bridge_rules
import forge_client as fc
import soak_bot
import tests.live as live

REFUSED = {"t": "request", "id": 7, "kind": "choose", "title": "Goblin must attack", "min": 1, "max": 1,
           "items": [{"kind": "text", "label": "OK"}, {"kind": "text", "label": "Show legal attacks"}]}
DECK = os.path.join(BASE, "sample_decks", "spellslinger_veyran.txt")


class CopyTests(unittest.TestCase):
    def test_a_creature_is_still_sacrificed_for_mana_last_of_all(self):
        with open(os.path.join(BASE, "java_bridge", "src", "forge", "ai", "ComputerUtilMana.java"), encoding="utf-8") as f:
            src = f.read()
        self.assertLess(src.index("newAbilities.addAll(fixers);"), src.index("newAbilities.addAll(sacrifices);"))
        self.assertIn("if (amount < 2 || onlyFixesColor(ma) || sacrificesCreature(ma)) {", src)


class SoakTests(unittest.TestCase):
    def test_the_bot_answers_ok_and_counts_one_refusal(self):
        bot, mem = soak_bot.SoakBot(1), {}
        for _ in range(3):                                          # polled again before the answer lands
            self.assertEqual(bot.next_action(None, [REFUSED], mem), ("answer", REFUSED, [0]))
        self.assertTrue(bot._attack_refused(mem))
        self.assertFalse(bot._attack_refused(mem))
        bot.next_action(None, [dict(REFUSED, id=8)], mem)
        self.assertTrue(bot._attack_refused(mem))

    def test_another_question_with_ok_is_not_a_refusal(self):
        self.assertIsNone(soak_bot.refused_attack_question(dict(REFUSED, items=[{"kind": "text", "label": "OK"}, {"kind": "text", "label": "Cancel"}])))

    def test_the_loop_rule_counts_the_question(self):
        def found(n):
            return [f for f in bridge_rules.check_stream([{"t": "state", "turn": 3}] + [dict(REFUSED, id=i) for i in range(n)]
                                                         + [{"t": "_sent", "cmd": {"c": "reply", "id": i}} for i in range(n)])
                    if f["rule"] == "attack_refused_loop"]
        self.assertEqual(found(bridge_rules.ATTACK_REFUSED_LIMIT), [])
        self.assertEqual(len(found(bridge_rules.ATTACK_REFUSED_LIMIT + 1)), 1)


@unittest.skipUnless(os.path.isfile(os.path.join(fc.DEFAULT_RUNTIME, "forge.jar")), "needs forge_runtime/")
class CardTests(unittest.TestCase):
    def test_forge_knows_the_new_cards(self):
        names = ["Paul Atreides, Ducal Heir", "Muad'Dib, Prophet Foretold", "Shai-Hulud", "Abyssal Lotus", "Wall of Fortune"]
        self.assertEqual([n for n in names if not fc.forge_knows(n)], [])


@unittest.skipUnless(live.live_enabled(), "needs Forge (tests/live.py)")
class LiveTests(unittest.TestCase):
    def board(self, lines):
        import card_check as cc
        chk = cc.Checker(DECK, say=lambda *a: None, classic_stops=True)
        chk.start()
        self.addCleanup(chk.stop)
        self.chk, self.s = chk, chk.s
        n = self.s.setups_done
        self.s.setup(["activeplayer=human", "activephase=MAIN1", "humanlife=40", "ailife=40", "ailibrary=Forest;Forest;Forest"]
                     + lines)
        self.until(lambda: self.s.setups_done > n, 60)
        chk.pump(1.0)

    def until(self, pred, secs=30):
        end = time.time() + secs
        while time.time() < end:
            self.chk.pump(0.1)
            if pred():
                return
        prompt = (self.s.state or {}).get("prompt")
        self.fail(f"not in {secs} s; prompt {prompt!r}, requests {[(r.get('kind'), r.get('title')) for r in self.s.requests]}")

    def me(self):
        st = self.s.state
        return next(p for p in st["players"] if p["id"] == st["me"])

    def zone(self, name):
        return [c.get("name") for c in (self.me()["zones"].get(name) or [])]

    def message(self):
        return ((self.s.state or {}).get("prompt") or {}).get("message") or ""

    def input(self):
        return (self.s.state or {}).get("input") or ""

    def cast(self, name):
        self.s.click_card(next(c["id"] for c in self.me()["zones"]["hand"] if c.get("name") == name))
        self.until(lambda: self.input().startswith("InputPayMana"))
        self.s.ok()                                                   # Auto
        self.until(lambda: self.s.state.get("stack") and not self.input().startswith("InputPayMana"))
        self.chk.pump(0.5)
        self.s.ok()                                                   # let it resolve

    def test_scry_still_asks_and_the_answer_counts(self):
        for keep in (True, False):
            with self.subTest(keep=keep):
                self.board(["humanlibrary=Island;Shock;Forest;Forest", "humanbattlefield=Island;Island", "humanhand=Opt"])
                self.cast("Opt")
                self.until(lambda: self.input() == "InputConfirm" or self.s.requests)
                self.assertEqual(self.input(), "InputConfirm", self.s.requests)
                top = self.s.state["prompt"].get("source") or {}
                (self.s.ok if keep else self.s.cancel)()
                self.until(lambda: "Opt" in self.zone("graveyard"))
                drawn = self.zone("hand")
                self.assertEqual(len(drawn), 1)
                self.assertEqual(drawn[0] == top.get("name"), keep, (top.get("name"), drawn))
                self.assertFalse([c for c in self.s.checks if c.get("rule") == "auto_answered"], self.s.checks)

    def test_a_refused_attack_reaches_the_table_as_a_question(self):
        self.board(["humanlibrary=Island;Island;Island", "humanbattlefield=Mountain;Berserkers of Blood Ridge"])
        end = time.time() + 30
        while self.input() != "InputAttack" and time.time() < end:
            if self.message().startswith("Priority"):
                self.s.ok()
            self.chk.pump(0.4)
        self.assertEqual(self.input(), "InputAttack", self.message())
        self.s.ok()                                                   # no attackers: it must attack
        self.until(lambda: self.s.requests)
        req = self.s.requests[0]
        self.assertEqual(soak_bot.refused_attack_question(req), 0, req)
        self.assertIn("Berserkers of Blood Ridge", req.get("title") or "")
        self.s.answer(req, [0])
        self.chk.pump(1.0)
        self.assertEqual(self.input(), "InputAttack")

    def test_a_fetch_land_asks_once(self):
        self.board(["humanlibrary=Mountain;Plains;Island", "humanbattlefield=Island;Arid Mesa"])
        self.s.click_card(next(c["id"] for c in self.me()["zones"]["battlefield"] if c["name"] == "Arid Mesa"))
        asked, end = [], time.time() + 30
        while time.time() < end and not self.s.requests:
            if self.input() == "InputConfirm":
                asked.append(self.message())
                self.s.ok()
            elif self.s.state.get("stack") and self.input() == "InputPassPriority":
                self.s.ok()
            self.chk.pump(0.5)
        self.assertEqual(len(asked), 1, asked)
        self.assertIn("1 life", asked[0])
        self.assertIn("library", self.s.requests[0].get("title") or "")

    def test_a_sacrifice_on_its_own_is_still_asked(self):
        self.board(["humanlibrary=Mountain;Plains;Island", "humanbattlefield=Evolving Wilds"])
        self.s.click_card(next(c["id"] for c in self.me()["zones"]["battlefield"] if c["name"] == "Evolving Wilds"))
        self.until(lambda: self.input() == "InputConfirm")
        self.assertIn("Sacrifice", self.message())
        self.s.cancel()
        self.chk.pump(1.0)
        self.assertIn("Evolving Wilds", self.zone("battlefield"))

    def test_a_you_may_trigger_asks_and_both_answers_work(self):
        for yes in (True, False):
            with self.subTest(yes=yes):
                self.board(["humanlibrary=Forest;Shock;Shock", "humanbattlefield=Island;Island;Island;Island",
                            "humanhand=Solemn Simulacrum"])
                self.cast("Solemn Simulacrum")
                asked, end = 0, time.time() + 30
                while time.time() < end and not (asked and self.input() == "InputPassPriority" and not self.s.state.get("stack")):
                    if self.s.requests:
                        r = self.s.requests[0]
                        if r.get("kind") == "confirm":
                            asked += 1
                            self.s.answer(r, yes)
                        else:
                            self.s.answer(r, [0])
                    elif self.input() == "InputConfirm":
                        asked += 1
                        (self.s.ok if yes else self.s.cancel)()
                    elif self.s.state.get("stack") and self.input() == "InputPassPriority":
                        self.s.ok()
                    self.chk.pump(0.5)
                self.assertGreaterEqual(asked, 1)
                self.assertEqual("Forest" in self.zone("battlefield"), yes, self.zone("battlefield"))


if __name__ == "__main__":
    unittest.main()
