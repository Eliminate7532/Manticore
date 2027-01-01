# SPDX-License-Identifier: GPL-3.0-or-later
"""Release candidate 0.28.53.19 (31 Dec 2026): simpler online play (rounds RLY3 and RLY3b) on 0.28.53.18."""
import os
import re
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(HERE, *parts), encoding="utf-8") as f:
        return f.read()


class Rel19Tests(unittest.TestCase):
    def test_version(self):
        import version
        self.assertGreaterEqual(tuple(map(int, version.VERSION.split("."))), (0, 28, 53, 19))
        self.assertIn('0.28.53.19 Release candidate (Karl, 31 Dec 2026: "yes prepare for simplified online play"', read("version.py"))

    def test_both_sides_speak_game_protocol_4(self):
        import forge_net
        self.assertEqual(forge_net.PROTOCOL_V, 4)
        java = read("java_bridge", "src", "forge", "bridge", "NetHost.java")
        self.assertEqual(re.findall(r"int PROTOCOL_V = (\d+);", java), ["4"])

    def test_no_code_or_password_is_asked_for_online(self):
        import forge_net
        for gone in ("make_invite", "read_invite", "make_password"):
            self.assertFalse(hasattr(forge_net, gone), gone)
        self.assertNotIn('fields["password"]', read("online_screens.py"))

    def test_what_testers_read_says_how_it_works_now(self):
        for name in ("START_HERE.txt", "README.txt"):
            self.assertNotRegex(read(name), r"(?i)(copy|paste|send)[^.]{0,40}invite code", name)

    def test_the_relay_address_and_program_are_the_free_servers(self):
        self.assertIn("64.181.210.14:36900", read("relay_config.json"))
        self.assertIn('"list"', read("relay", "manticore_relay.py"))


if __name__ == "__main__":
    unittest.main()
