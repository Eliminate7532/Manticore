# SPDX-License-Identifier: GPL-3.0-or-later
"""Round FB3 (13 Nov 2026, Star Trek's release day): Forge 9a6f776 -> a2643644 (master of 13 Nov).

  SourceTests  every copied Forge class names a2643644 and keeps its Manticore changes; InputPayMana keeps only the change
               Forge has no fix of its own for (Auto's task); Snapshot reads Forge's renamed actionable strength
  FlatMcTests  Forge's new flat Monte Carlo AI is off unless asked for (its time budget made replays drift: the live
               bug-report replay test differed 4 runs in 4 with it on); --flat-mc on (dev) turns it on; Duels does the same
  CardTests    the Star Trek test deck (tests/fixtures/decks/star_trek_fb3.txt: 30 TRK cards 9a6f776 had no script for) and a
               few more Star Trek cards are known to the bundled Forge (needs forge_runtime/)
"""
import os
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import forge_client as fc
import tests.live as live

SRC = os.path.join(BASE, "java_bridge", "src", "forge")
COMMIT = "0d5b72f9"                 # round FB4 (was a2643644): the copies were made again

# Each copied Forge file, and how many times "Manticore" appears in it (header and marked changes) - a change lost in a
# future re-copy lowers the count.
COPIES = {
    "ai/AiAttackController.java": 9,
    "ai/ComputerUtil.java": 8,
    "ai/ComputerUtilCard.java": 4,
    "ai/ComputerUtilMana.java": 6,
    "ai/ability/PumpAllAi.java": 4,
    "game/card/CardCopyService.java": 5,
}

TREK_DECK = os.path.join(BASE, "tests", "fixtures", "decks", "star_trek_fb3.txt")
# Star Trek Commander (TRC) cards with a script at a2643644 and none at 9a6f776 (checked 13 Nov in Forge's tree).
MORE_TREK = ["The Borg Queen", "Worf, Defiant Commander", "Optimization Annex", "Troi, Winging It"]


def read(rel):
    with open(os.path.join(SRC, rel), encoding="utf-8") as f:
        return f.read().replace("\r\n", "\n")


class SourceTests(unittest.TestCase):
    def test_each_copy_names_the_bundled_forge_and_keeps_its_changes(self):
        for rel, count in COPIES.items():
            with self.subTest(copy=rel):
                text = read(rel)
                self.assertIn(f"at Forge {COMMIT}", text[:600])
                self.assertIn("Round FB3", text[:3000])
                self.assertEqual(text.count("Manticore"), count)
                self.assertNotIn("<<<<<<<", text)
                self.assertNotIn(">>>>>>>", text)

    def test_the_merged_lines_keep_both_sides(self):
        mana = read("ai/ComputerUtilMana.java")
        i = mana.index("if (!ManaSacrifice.canUseAgainInTest(ai, saPayment)) {")     # Forge's (#12516)
        self.assertIn("sacrificesCreature(s) && !s.getPayCosts().hasTapCost()", mana[i:i + 500])   # ours, inside it
        self.assertIn("private static Collection<SpellAbility> sparingSourcesFirst(", mana)       # Forge's new method
        self.assertIn("private static boolean sacrificesCreature(", mana)                          # ours
        pump = read("ai/ability/PumpAllAi.java")
        self.assertLess(pump.index("forge.bridge.PlanCache.endPump(source);"), pump.index("Keyword.CASCADE"))
        copy = read("game/card/CardCopyService.java")
        self.assertIn("forgetLastStates(newCopy);", copy)
        self.assertNotIn("newCopy.setMayPlay(copyFrom.getMayPlay());", copy)                     # Forge removed it (#12770)

    def test_input_pay_mana_keeps_only_the_auto_unlock(self):
        text = read("gamemodes/match/input/InputPayMana.java")
        self.assertIn(f"at Forge {COMMIT}", text[:600])
        self.assertEqual(text.count("unlockAfterError();"), 1)
        self.assertNotIn("if (locked) {", text.split("public void showMessage() {", 1)[1].split("\n    }\n", 1)[0])

    def test_mulligan_service_is_still_forges_file_plus_its_change(self):
        text = read("game/mulligan/MulliganService.java")
        self.assertIn("firstMullFree", text)

    def test_the_snapshot_reads_forges_renamed_actionable_strength(self):
        text = read("bridge/Snapshot.java")
        self.assertIn("gui.getActionableStrength(c)", text)
        self.assertNotIn("gui.getWeakSelectableStrength(c)", text)


class FlatMcSourceTests(unittest.TestCase):
    def test_off_unless_asked_and_said_in_ready(self):
        main = read("bridge/Main.java")
        self.assertIn("static boolean flatMc = false;", main)
        self.assertIn('case "--flat-mc":', main)
        self.assertIn('ready.addProperty("flatMc", flatMc);', main)
        self.assertLess(main.index("setFlatMc(flatMc);"), main.index("MyRandom.setRandom(new java.util.Random(seed));"))
        self.assertIn('case "--flat-mc":', read("bridge/NetHost.java"))
        self.assertNotIn('println("bridge: flat', main)          # "bridge:" lines are problems to card_check and the soak

    def test_the_balance_duels_turn_it_off_too(self):
        with open(os.path.join(BASE, "java_rpg", "src", "forge", "rpgtools", "Duels.java"), encoding="utf-8") as f:
            text = f.read()
        self.assertLess(text.index("FModel.initialize(null, null);"), text.index("        flatMcOff();"))
        self.assertIn('props.put(forge.ai.AiProps.FLAT_MC_ENABLED, "false");', text)

    def test_the_session_passes_it_only_in_dev(self):
        on = fc.ForgeSession("a.dck", ["b.dck"], dev=True, flat_mc=True)._bridge_args()
        self.assertEqual(on[on.index("--flat-mc") + 1], "on")
        self.assertNotIn("--flat-mc", fc.ForgeSession("a.dck", ["b.dck"])._bridge_args())             # the bridge's default: off
        self.assertNotIn("--flat-mc", fc.ForgeSession("a.dck", ["b.dck"], flat_mc=True)._bridge_args())  # dev only


@unittest.skipUnless(live.live_enabled(), "needs Forge (tests/live.py)")
class FlatMcLiveTests(unittest.TestCase):
    def run_until_ready(self, **kw):
        import tempfile
        import time
        from tests.test_forge_live import write_decks
        tmp = tempfile.mkdtemp()
        kinnan, _gems = write_decks(tmp)
        s = fc.ForgeSession(kinnan, [kinnan], name="Tester", seed=5, **kw)
        s.stderr_path = os.path.join(tmp, "engine.log")
        s.start()
        self.addCleanup(s.close)
        end = time.time() + 120
        while time.time() < end and s.flat_mc_used is None and not (s.exited or s.fatal):
            s.poll()
            time.sleep(0.05)
        with open(s.stderr_path, encoding="utf-8", errors="replace") as f:
            log = f.read()
        return s, log

    def test_off_by_default(self):
        s, log = self.run_until_ready()
        self.assertIs(s.flat_mc_used, False)
        self.assertRegex(log, r"flatmc: Forge's flat Monte Carlo AI off in [1-9]\d* AI profiles")

    def test_on_when_asked(self):
        s, log = self.run_until_ready(dev=True, flat_mc=True)
        self.assertIs(s.flat_mc_used, True)
        self.assertRegex(log, r"flatmc: Forge's flat Monte Carlo AI on in [1-9]\d* AI profiles")


@unittest.skipUnless(os.path.isfile(os.path.join(fc.DEFAULT_RUNTIME, "forge.jar")), "needs forge_runtime/")
class CardTests(unittest.TestCase):
    def test_the_bundled_forge_is_the_copies_build(self):
        self.assertEqual(fc.runtime_commit(fc.DEFAULT_RUNTIME)[:7], COMMIT[:7])

    def test_forge_knows_the_star_trek_cards(self):
        from deck_loader import load_deck
        commanders, deck = load_deck(TREK_DECK)
        self.assertEqual(len(deck), 30)
        names = commanders + deck + MORE_TREK
        self.assertEqual([n for n in names if not fc.forge_knows(n)], [])


if __name__ == "__main__":
    unittest.main()
