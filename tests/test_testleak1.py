# SPDX-License-Identifier: GPL-3.0-or-later
"""
Round TESTLEAK1 (12 Nov 2026): a test run must never post to Discord or touch the real backup_status.json.

On Karl's PC a test opened the deck screen with the default folders; DeckMenu read the program folder's backup_status.json
(backups off since 11 Nov: "nothing backed up since ..."), started backup_banner.maybe_alert_discord on it, which read Karl's real
bug_report_config.json, posted a real message through his webhook and rewrote backup_status.json (alerted_at) - and quick_tests'
hygiene check failed. These tests rebuild that case in a temp folder that stands in for the program folder, with the network
blocked at the transport (requests' adapter and socket.connect raise and record), so any real attempt fails the test.
"""
import datetime
import json
import os
import shutil
import socket
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import requests                                   # noqa: E402

import backup_banner                              # noqa: E402
import deck_library as lib                        # noqa: E402
import reporting                                  # noqa: E402


def real_shaped_webhook():
    """Built at run time, never written into the repository (export_public refuses a real-shaped webhook in a file)."""
    return "https://discord.com/api/webhooks/" + "1" * 18 + "/" + "Ab9_-" * 14


class BlockedNetwork:
    """Patches requests' transport and socket.connect: any attempt is recorded and raises."""

    def __init__(self, case):
        self.attempts = []
        attempts = self.attempts

        def send(adapter, request, *a, **k):
            attempts.append(("requests", getattr(request, "url", "?")))
            raise requests.exceptions.ConnectionError("blocked by the test")

        def connect(sock, address, *a, **k):
            attempts.append(("socket", address))
            raise OSError("blocked by the test")

        for p in (mock.patch.object(requests.adapters.HTTPAdapter, "send", send),
                  mock.patch.object(socket.socket, "connect", connect)):
            p.start()
            case.addCleanup(p.stop)


class KarlsCase(unittest.TestCase):
    """A stand-in program folder holding Karl's shape of backup_status.json (last_ok over 2 h old, no alerted_at) and a
    bug_report_config.json with a real-shaped webhook."""

    def setUp(self):
        self.prog = tempfile.mkdtemp(prefix="testleak1_prog_")
        self.addCleanup(shutil.rmtree, self.prog, True)
        old = (datetime.datetime.now() - datetime.timedelta(days=2)).isoformat(timespec="seconds")
        self.status = os.path.join(self.prog, backup_banner.STATUS_FILE)
        with open(self.status, "w", encoding="utf-8") as f:
            json.dump({"last_ok": old, "last_error": "2026-10-31T12:36:06", "error": None, "commit": "abc"}, f, indent=2)
        with open(os.path.join(self.prog, reporting.CONFIG_NAME), "w", encoding="utf-8") as f:
            json.dump({"discord_webhook": real_shaped_webhook(), "owner_name": "Karl"}, f)
        self.before = (os.path.getmtime(self.status), self.status_bytes())
        self.net = BlockedNetwork(self)
        reporting._last_send[0] = 0.0
        self.assertTrue(os.environ.get("MANTICORE_OFFLINE"), "tests/__init__.py sets MANTICORE_OFFLINE")
        self.assertTrue(os.environ.get("MANTICORE_DATA_DIR"), "tests/__init__.py sets MANTICORE_DATA_DIR")

    def status_bytes(self):
        with open(self.status, "rb") as f:
            return f.read()

    def assert_untouched(self):
        time.sleep(0.3)                                                     # DeckMenu starts the alert on a thread
        self.assertEqual(self.net.attempts, [], "a test reached the network")
        self.assertEqual((os.path.getmtime(self.status), self.status_bytes()), self.before,
                         "backup_status.json was rewritten")


class DeckScreenTests(KarlsCase):
    def test_the_deck_screen_with_default_folders_never_alerts_from_the_program_folder(self):
        """Karl's case: DeckMenu built as tests build it (no dirs), the program folder holding his files."""
        import forge_menu as fmenu
        with mock.patch.object(backup_banner, "PROGRAM_DIR", self.prog, create=True), mock.patch.object(lib, "BASE_DIR", self.prog), \
                mock.patch.object(reporting, "post_to_discord", wraps=reporting.post_to_discord) as post:
            menu = fmenu.DeckMenu(entries=[], choice=None, has_game=False)
            self.assertEqual(os.path.realpath(menu.base_dir), os.path.realpath(self.prog))
            self.assertIsNone(menu.backup_banner)                           # the program folder's file was not read
            time.sleep(0.3)
        post.assert_not_called()
        self.assert_untouched()

    def test_the_status_folder_is_the_data_dir_only_for_the_program_folder(self):
        with mock.patch.object(backup_banner, "PROGRAM_DIR", self.prog, create=True):
            self.assertEqual(backup_banner.status_folder(self.prog), os.environ["MANTICORE_DATA_DIR"])
            other = tempfile.mkdtemp(prefix="testleak1_other_")
            self.addCleanup(shutil.rmtree, other, True)
            self.assertEqual(backup_banner.status_folder(other), other)
            with mock.patch.dict(os.environ, {"MANTICORE_DATA_DIR": ""}):
                self.assertEqual(backup_banner.status_folder(self.prog), self.prog)     # a player: unchanged

    def test_a_player_still_gets_the_banner_and_one_alert_per_streak(self):
        """Without the test variables (a player), the program folder's file is read and the alert goes out once."""
        with mock.patch.object(backup_banner, "PROGRAM_DIR", self.prog, create=True), \
                mock.patch.dict(os.environ, {"MANTICORE_DATA_DIR": "", "MANTICORE_OFFLINE": ""}), \
                mock.patch.object(reporting, "post_to_discord", return_value=(True, "sent", "")) as post:
            self.assertIn("nothing backed up since", backup_banner.banner_text(self.prog))
            backup_banner.maybe_alert_discord(self.prog)
            backup_banner.maybe_alert_discord(self.prog)
        self.assertEqual(post.call_count, 1)
        with open(self.status, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["alerted_at"], "2026-10-31T12:36:06")


class SendGuardTests(KarlsCase):
    def test_the_backup_alert_from_any_folder_sends_nothing_while_offline(self):
        """The bottom guard: even with a folder the redirect doesn't cover, post_to_discord refuses while MANTICORE_OFFLINE."""
        backup_banner.maybe_alert_discord(self.prog)
        self.assert_untouched()

    def test_post_to_discord_refuses_a_real_address_while_offline(self):
        ok, kind, message = reporting.post_to_discord(real_shaped_webhook(), "hello")
        self.assertEqual((ok, kind), (False, "offline"))
        self.assertIn("offline", message)
        self.assertEqual(self.net.attempts, [])

    def test_the_send_job_sends_nothing_while_offline(self):
        job = reporting.SendJob(real_shaped_webhook(), "hello", None)
        job.start()
        job.join(10)
        self.assertTrue(job.finished)
        self.assertEqual(job.result[:2], (False, "offline"))
        self.assertEqual(reporting._last_send[0], 0.0)
        self.assertEqual(self.net.attempts, [])

    def test_a_real_requests_session_is_refused_too(self):
        ok, kind, _ = reporting.post_to_discord(real_shaped_webhook(), "hello", session=requests.Session())
        self.assertEqual((ok, kind), (False, "offline"))
        self.assertEqual(self.net.attempts, [])

    def test_what_the_guard_lets_through(self):
        self.assertFalse(reporting.offline_blocks("http://127.0.0.1:5000/api/webhooks/1/x"))      # a test's own local server
        self.assertFalse(reporting.offline_blocks("http://localhost:5000/api/webhooks/1/x"))
        self.assertFalse(reporting.offline_blocks(real_shaped_webhook(), session=object()))     # a stand-in session
        self.assertTrue(reporting.offline_blocks(real_shaped_webhook()))
        with mock.patch.dict(os.environ, {"MANTICORE_OFFLINE": ""}):
            self.assertFalse(reporting.offline_blocks(real_shaped_webhook()))                  # a player: unchanged


if __name__ == "__main__":
    unittest.main()
