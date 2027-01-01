# SPDX-License-Identifier: GPL-3.0-or-later
"""Round RLY3 (Karl, 2 Nov 2026: "I want to remove invite codes and passwords entirely if possible"; "I approve each person"):
no invite codes, no game passwords. The relay lists the games hosted through it; a friend picks one in Join online; the host's
table shows a card - Let in / No - for everyone who asks to join or watch.

Fast tests need no Java: the relay's list (what a host may say about itself, how it is kept, cut to size and taken off the
list), the host's agent keeping its listing up to date, the guest's side waiting for the host's answer (and giving up when its
window is closed), HostSession's join requests and listing, the Let in / No cards on every screen, the Join window's list, the
Host screen without an invite code, and the bridge's source. Live tests (skipped without Java and forge_runtime/) run the real
NetHost behind a relay on 127.0.0.1: the list, a friend let in, a friend turned away, nobody answering, a friend who closes the
window while waiting, too many waiting at once, and someone let in to watch.
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import forge_client as fc
import forge_net as fn
import online_screens as onl
import relay_agent as ra
import tests.live as live
from tests.net_fake import FakeHost, plain_connect
from tests.test_deck_screen import TempDecks
from tests.test_forge_table import click, frame
from tests.test_mp1 import FakeHostSession, deck_file, free_port, press_button, wait_for
from tests.test_mp2d import EchoEngine, RelayThread, mr

FP = "ab" * 32
JAVA_SRC = os.path.join(ROOT, "java_bridge", "src", "forge", "bridge")
SIZES = (((900, 600), 1.0), ((1360, 840), 1.0), ((1360, 840), 2.0), ((1920, 1080), 1.5), ((4096, 1949), 1.75))


def listing(name="Karl", **kw):
    d = fn.game_listing(name, FP, "c0de", **kw)
    return d


def ask(port, msg):
    """One line to the relay, its one answer."""
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        ra.send_line(s, msg)
        return ra.read_line(s, ra.LIST_LINE_MAX)
    finally:
        s.close()


# ---------------------------------------------------------------------------------------------------------------------
# 1. the relay's list
# ---------------------------------------------------------------------------------------------------------------------
class RelayListTests(unittest.TestCase):
    def setUp(self):
        self.relay = RelayThread()
        self.addCleanup(self.relay.stop)
        self.engine = EchoEngine()
        self.addCleanup(self.engine.stop)

    def agent(self, **kw):
        a = ra.RelayAgent("127.0.0.1", self.relay.port, self.engine.port, **kw).start()
        self.addCleanup(a.close)
        self.assertTrue(wait_for(lambda: a.status == "ready", 5), a.status)
        return a

    def test_a_listed_game_is_on_the_list_and_an_unlisted_one_is_not(self):
        a = self.agent(listing=listing())
        self.agent()                                                    # an old copy: a room with no listing
        games = fn.list_games("127.0.0.1", self.relay.port)
        self.assertEqual(len(games), 1)
        g = games[0]
        self.assertEqual((g["room"], g["name"], g["game"], g["state"], g["free"], g["fp"], g["proto"]),
                         (a.room, "Karl", "Commander - 2 players", "open", 1, FP, fn.PROTOCOL_V))
        self.assertNotIn("key", json.dumps(games))
        self.assertNotIn(a._key, json.dumps(games))

    def test_a_change_reaches_the_list_at_once_and_none_takes_it_off(self):
        a = self.agent(listing=listing())
        a.set_listing(listing(playing=True, free=0))
        self.assertTrue(wait_for(lambda: fn.list_games("127.0.0.1", self.relay.port)[0]["state"] == "playing", 5))
        a.set_listing(None)
        self.assertTrue(wait_for(lambda: fn.list_games("127.0.0.1", self.relay.port) == [], 5))

    def test_a_relay_that_restarts_lists_the_game_again(self):
        a = self.agent(listing=listing())
        port = self.relay.port
        self.relay.stop()
        self.assertTrue(wait_for(lambda: a.status in ("lost", "connecting"), 5), a.status)
        self.relay = RelayThread(port)
        self.addCleanup(self.relay.stop)
        self.assertTrue(wait_for(lambda: a.status == "ready", 15), a.status)
        self.assertEqual([g["room"] for g in fn.list_games("127.0.0.1", port)], [a.room])

    def test_a_listing_changed_before_the_relay_answered_still_arrives(self):
        a = ra.RelayAgent("127.0.0.1", self.relay.port, self.engine.port, listing=listing())
        self.addCleanup(a.close)
        real = ra.send_line
        sent = []

        def slow_send(sock, msg):                                      # the listing changes while the host line travels
            real(sock, msg)
            if msg.get("c") == "host":
                a.listing = listing(name="Karl2")
            sent.append(msg.get("c"))
        with mock.patch.object(ra, "send_line", slow_send):
            a.start()
            self.assertTrue(wait_for(lambda: a.status == "ready", 5))
        self.assertTrue(wait_for(lambda: [g["name"] for g in fn.list_games("127.0.0.1", self.relay.port)] == ["Karl2"], 5))

    def test_what_a_host_says_is_checked_and_cut_to_size(self):
        clean = mr.clean_listing
        self.assertIsNone(clean(None))
        self.assertIsNone(clean({"name": "", "fp": FP, "state": "open"}))            # no name
        self.assertIsNone(clean({"name": "K", "fp": "xyz", "state": "open"}))         # no usable fingerprint
        self.assertIsNone(clean({"name": "K", "fp": FP, "state": "hacked"}))          # an unknown state
        c = clean({"name": "Ka\nrl\x00" + "x" * 50, "game": "G" * 200, "fp": FP, "state": "open", "free": 99, "proto": True,
                   "rules": ["turbo", "<b>", 3] * 3, "fmt": "../etc", "code": "abc!", "extra": "dropped", "draft": "yes"})
        self.assertEqual(len(c["name"]), 24)
        self.assertNotIn("\n", c["name"])
        self.assertEqual(len(c["game"]), 60)
        self.assertEqual((c["free"], c["proto"], c["draft"], c["code"]), (0, 0, False, ""))
        self.assertEqual(c["rules"], ["turbo"] * 3)
        self.assertNotIn("fmt", c)
        self.assertNotIn("extra", c)

    def test_the_newest_hundred_and_the_answer_fits_the_reader(self):
        with mock.patch.object(mr, "LIST_MAX", 5):
            agents = [self.agent(listing=listing(name="H%d" % i)) for i in range(7)]
            games = fn.list_games("127.0.0.1", self.relay.port)
        self.assertEqual(len(games), 5)
        self.assertEqual(games[0]["name"], "H6")                                    # newest first
        self.assertEqual(mr.LIST_MAX, 100)
        big = [dict(listing(name="x" * 24, rules=["turbo"] * 4), game="g" * 60, room="r" * 40, age=99999)] * 100
        self.assertLess(len(json.dumps({"t": "games", "games": big})), ra.LIST_LINE_MAX)
        self.assertEqual(len(agents), 7)

    def test_an_old_relay_and_no_relay_say_so_in_plain_words(self):
        with mock.patch.object(ra, "read_line", return_value={"t": "refused", "reason": "bad"}):
            with self.assertRaises(fn.ListError) as cm:
                fn.list_games("127.0.0.1", self.relay.port)
        self.assertEqual(cm.exception.reason, "old_relay")
        self.assertIn("older version", str(cm.exception))
        with self.assertRaises(fn.ListError) as cm:
            fn.list_games("127.0.0.1", free_port(), timeout=2)
        self.assertEqual(cm.exception.reason, "unreachable")
        self.assertIn("Can't reach the relay", str(cm.exception))

    def test_old_copies_still_host_and_join_here(self):
        a = self.agent()                                                # host line without a listing (relay protocol 1)
        self.assertEqual(ask(self.relay.port, {"c": "list", "v": 1}), {"t": "games", "games": []})
        raw = socket.create_connection(("127.0.0.1", self.relay.port), timeout=5)
        fn.relay_join(raw, a.room)
        raw.sendall(b"old")
        raw.settimeout(5)
        self.assertEqual(raw.recv(3), b"OLD")
        raw.close()

    def test_a_list_entry_the_game_cant_use_is_left_out(self):
        good = dict(listing(), room="k3x9q2m7pa")
        with mock.patch.object(ra, "list_games", return_value=[good, dict(good, fp="nope"), dict(good, room="x y"), {"room": 3}]):
            self.assertEqual(fn.list_games("relay", 1), [good])


# ---------------------------------------------------------------------------------------------------------------------
# 2. what the list says, and what this copy can do with each game
# ---------------------------------------------------------------------------------------------------------------------
class ListingWordsTests(unittest.TestCase):
    def test_game_words(self):
        self.assertEqual(listing()["game"], "Commander - 2 players")
        self.assertEqual(listing(fmt="brawl", players=4, ai=1)["game"], "Brawl - 4 players (1 AI)")
        self.assertEqual(listing(fmt="commander_draft", draft=True, players=4)["game"], "Commander Draft - up to 4 players")
        self.assertIn("Turbo Cube emblem", listing(rules=("turbo",))["game"])
        for g in (listing(), listing(fmt="brawl", players=4, ai=2, rules=("turbo",))):
            self.assertLessEqual(len(g["game"]), 60)
            self.assertIsNotNone(mr.clean_listing(g))                  # what the game sends, the relay keeps

    def test_join_watch_or_neither(self):
        self.assertEqual(fn.joinable(listing(free=1)), (True, False, ""))
        self.assertEqual(fn.joinable(listing(free=0)), (False, False, "full"))
        self.assertEqual(fn.joinable(listing(playing=True)), (False, True, ""))
        self.assertEqual(fn.joinable(listing(playing=True, watchers=4)), (False, False, "playing"))
        self.assertEqual(fn.joinable(listing(draft=True, playing=True)), (False, False, "playing"))   # no watching a draft
        self.assertEqual(fn.joinable(dict(listing(), proto=3))[2], "a different version of the game")

    def test_the_lines_carry_no_password(self):
        for line in (fn.hello_line("Sam", "c", "d", "x"), fn.draft_hello_line("Sam", "c"), fn.watch_line("Sam", "c")):
            self.assertNotIn("password", json.loads(line))
            self.assertEqual(json.loads(line)["v"], 4)


# ---------------------------------------------------------------------------------------------------------------------
# 3. the guest's side: waiting for the host's answer
# ---------------------------------------------------------------------------------------------------------------------
class WaitingTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(fc.NetSession, "_connect", staticmethod(plain_connect))
        patcher.start()
        self.addCleanup(patcher.stop)

    def host(self, mode):
        h = FakeHost(mode, after=[{"t": "ready", "protocol": 2}]).start()
        self.addCleanup(h.stop)
        return h

    def session(self, port):
        return fc.NetSession("127.0.0.1", port, "Sam", "Veyran", "[metadata]\nName=Veyran\n", code="c", welcome_timeout=2)

    def start_in_thread(self, s):
        out = {}

        def run():
            try:
                s.start()
                out["ok"] = True
            except Exception as e:                                     # noqa: BLE001
                out["error"] = e
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t, out

    def test_the_host_lets_me_in_after_a_while(self):
        h = self.host("wait:welcome")
        s = self.session(h.port)
        t, out = self.start_in_thread(s)
        self.assertTrue(wait_for(lambda: s.waiting_host is not None, 5))
        self.assertEqual((s.waiting_host["host"], s.waiting_host["seconds"]), ("Karl", 60))
        time.sleep(2.5)                                                 # longer than welcome_timeout: the wait is the host's
        h.decide.set()
        t.join(10)
        self.assertTrue(out.get("ok"), out)
        self.assertIsNone(s.waiting_host)
        self.addCleanup(s.close)
        self.assertTrue(wait_for(lambda: s.ready, 5, pump=[s]))

    def test_the_host_says_no(self):
        h = self.host("wait:refused:declined:Karl")
        s = self.session(h.port)
        t, out = self.start_in_thread(s)
        self.assertTrue(wait_for(lambda: s.waiting_host is not None, 5))
        h.decide.set()
        t.join(10)
        self.assertEqual(out["error"].reason, "declined")
        self.assertEqual(str(out["error"]), "Karl said no.")

    def test_closing_the_window_while_waiting_withdraws_the_request(self):
        h = self.host("wait:welcome")
        s = self.session(h.port)
        t, out = self.start_in_thread(s)
        self.assertTrue(wait_for(lambda: s.waiting_host is not None, 5))
        s.abort()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(out["error"].reason, "closed")
        self.assertTrue(wait_for(lambda: h.gone_while_waiting, 5))
        self.assertIsNone(s.waiting_host)

    def windows_like_close(self):
        """Windows: shutdown() on this side doesn't wake another thread that is waiting on the socket with a timeout (Karl's PC,
        31 Dec 2026 and 1 Jan 2027: the waiting thread was still alive 5 s after Cancel). Linux wakes it, which hid the bug.
        Here only the sending half is shut, so the host still sees us go and nothing wakes our own thread - nor makes its next
        read fail, so it has to look at abort()'s flag itself."""
        def close(sock):
            try:
                sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            self.addCleanup(sock.close)
        patcher = mock.patch.object(fn, "close_socket", close)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_closing_the_window_works_where_closing_the_socket_wakes_nobody(self):
        self.windows_like_close()
        h = self.host("wait:welcome")
        s = self.session(h.port)
        t, out = self.start_in_thread(s)
        self.assertTrue(wait_for(lambda: s.waiting_host is not None, 5))
        s.abort()
        t.join(3)
        self.assertFalse(t.is_alive(), "still waiting for the host after Cancel")
        self.assertEqual(out["error"].reason, "closed")
        self.assertTrue(wait_for(lambda: h.gone_while_waiting, 5))

    def test_cancel_before_the_host_has_said_anything(self):
        self.windows_like_close()
        h = self.host("silent")
        s = fc.NetSession("127.0.0.1", h.port, "Sam", "Veyran", "x", code="c", welcome_timeout=30)
        t, out = self.start_in_thread(s)
        self.assertTrue(wait_for(lambda: h.hellos, 5))
        s.abort()
        t.join(3)
        self.assertFalse(t.is_alive())
        self.assertEqual(out["error"].reason, "closed")

    def test_lines_sent_right_behind_the_welcome_are_not_lost(self):
        # the answer is read byte by byte, so nothing after it is taken from the game's own reader
        h = FakeHost("welcome", after=[{"t": "ready", "protocol": 2}, {"t": "message", "text": "x" * 5000}]).start()
        self.addCleanup(h.stop)
        s = self.session(h.port)
        s.start()
        self.addCleanup(s.close)
        self.assertTrue(wait_for(lambda: s.ready, 5, pump=[s]))

    def test_a_host_that_never_answers_still_times_out(self):
        h = self.host("silent")
        s = fc.NetSession("127.0.0.1", h.port, "Sam", "Veyran", "x", code="c", welcome_timeout=0.6)
        t0 = time.monotonic()
        with self.assertRaises(fn.NetRefused) as e:
            s.start()
        self.assertEqual(e.exception.reason, "no_answer")
        self.assertTrue(0.5 <= time.monotonic() - t0 < 3)

    def test_a_host_asked_in_vain_is_not_a_reconnect_reason(self):
        for reason in ("declined", "host_no_answer"):
            self.assertIn(reason, fc.NetSession.FINAL_REFUSALS)


# ---------------------------------------------------------------------------------------------------------------------
# 4. the host's session
# ---------------------------------------------------------------------------------------------------------------------
class HostSessionTests(unittest.TestCase):
    def setUp(self):
        self.cert = fn.HostCert("x.p12", "sp", "cd" * 32)

    def session(self, **kw):
        s = fc.HostSession("me.dck", "Karl", 36800, self.cert, "guest.dck", upnp=False, code="c0de", **kw)
        s.sent = []
        s.send = lambda **cmd: s.sent.append(cmd) or True
        return s

    def test_requests_are_kept_until_answered_or_withdrawn(self):
        s = self.session()
        for m in ({"t": "join_request", "id": 1, "name": "Erik", "kind": "play", "deck": "Ur-Dragon", "seconds": 60},
                  {"t": "join_request", "id": 2, "name": "Ann", "kind": "watch", "seconds": 60},
                  {"t": "join_request", "id": 3, "name": "Bo", "kind": "play", "deck": "Krenko", "seconds": 60}):
            s._on_reader_thread(m)                                       # as the reader thread does first
            s.handle(m)
        self.assertEqual(s.sent, [])                                     # nobody let in without the host's own answer
        self.assertEqual(sorted(s.join_requests), [1, 2, 3])
        s.admit(1, True)
        s.admit(3, False)
        self.assertEqual(s.sent, [{"c": "admit", "id": 1, "ok": True}, {"c": "admit", "id": 3, "ok": False}])
        s.handle({"t": "join_request_gone", "id": 2, "name": "Ann", "why": "gone"})
        self.assertEqual(s.join_requests, {})
        self.assertEqual([a[1:] for a in s.admitted], [("Erik", "play", True), ("Bo", "play", False)])

    def test_auto_admit_answers_on_the_reader_thread_and_never_shows_a_card(self):
        s = self.session(auto_admit=True)
        m = {"t": "join_request", "id": 7, "name": "Bot", "kind": "play", "seconds": 60}
        s._on_reader_thread(m)                                           # what the reader thread does first
        self.assertEqual(s.sent, [{"c": "admit", "id": 7, "ok": True}])
        s.handle(m)                                                      # then the table's poll sees the same message
        self.assertEqual(s.join_requests, {})
        self.assertNotIn("--approve-seconds", s._bridge_args())
        self.assertIn("--approve-seconds", self.session(approve_seconds=5)._bridge_args())

    def test_the_listing_follows_the_game(self):
        s = self.session(guests=2, ai_paths=["ai.dck"])
        g = s.listing()
        self.assertEqual((g["state"], g["free"], g["game"], g["watch"]), ("open", 2, "Commander - 4 players (1 AI)", False))
        s.handle({"t": "guest_joined", "name": "Sam", "seat": 2})
        self.assertEqual(s.listing()["free"], 1)
        s.handle({"t": "guest_joined", "name": "Ann", "seat": 3})
        self.assertIsNone(s.listing())                                   # everyone is here: about to start
        s.handle({"t": "ready", "protocol": 2})
        g = s.listing()
        self.assertEqual((g["state"], g["watch"]), ("playing", True))
        s.spectators = ["a", "b", "c", "d"]
        self.assertIsNone(s.listing())                                   # four watching: nothing to offer
        s.spectators = []
        s.handle({"t": "game_over"})
        self.assertIsNone(s.listing())

    def test_a_draft_is_open_until_it_starts_and_never_watchable(self):
        s = self.session(draft=True)
        g = s.listing()
        self.assertEqual((g["state"], g["free"], g["draft"]), ("open", 3, True))
        s.handle({"t": "draft_locked", "seats": []})
        self.assertIsNone(s.listing())

    def test_a_failed_or_cancelled_host_is_not_listed(self):
        s = self.session()
        s.handle({"t": "host_failed", "reason": "port", "text": "in use"})
        self.assertIsNone(s.listing())
        s = self.session()
        s.handle({"t": "hosting_cancelled"})
        self.assertIsNone(s.listing())

    def test_poll_keeps_the_relay_up_to_date(self):
        s = self.session()
        s.relay_agent = mock.Mock()
        s.inbox.put({"t": "guest_joined", "name": "Sam", "seat": 2})
        s.poll()
        s.relay_agent.set_listing.assert_called_with(None)
        s.relay_agent.reset_mock()
        s.inbox.put({"t": "ready", "protocol": 2})
        s.poll()
        self.assertEqual(s.relay_agent.set_listing.call_args[0][0]["state"], "playing")

    def test_no_game_password_reaches_java(self):
        s = self.session()
        with mock.patch.dict(os.environ, {"MANTICORE_NET_PASSWORD": "left-over"}):
            self.assertNotIn("MANTICORE_NET_PASSWORD", s._child_env())


# ---------------------------------------------------------------------------------------------------------------------
# 5. the host's Let in / No cards
# ---------------------------------------------------------------------------------------------------------------------
def requests(*names):
    out = {}
    for i, n in enumerate(names, 1):
        out[i] = {"t": "join_request", "id": i, "name": n, "kind": "watch" if n == "Ann" else "play", "deck": "Ur-Dragon",
                  "seconds": 60, "at": time.monotonic()}
    return out


class CardTests(TempDecks):
    def hosting(self, size=(1360, 840), scale=1.0):
        gui = self.idle_gui(size=size, scale=scale)
        cert = fn.HostCert(os.path.join(self.tmp, "x.p12"), "sp", "cd" * 32)
        gui.menu.press(gui, "host_online")
        gui.modal.fields["name"].set("Karl")
        with mock.patch.object(fn, "ensure_host_cert", return_value=cert), mock.patch.object(fc, "HostSession", FakeHostSession):
            gui.modal.host(gui)
        gui.session.handle({"t": "hosting", "port": 36800, "bind": "0.0.0.0"})
        return gui

    def test_a_card_for_each_request_and_its_buttons(self):
        gui = self.hosting()
        gui.session.join_requests = requests("Erik", "Ann")
        with mock.patch.object(gui, "play_cue") as cue:
            frame(gui, 1)
        cue.assert_any_call("ui.dialog_open")
        self.assertEqual([c[0] for c in gui.join_cards], [1, 2])
        click(gui, gui.join_cards[0][1].center)                          # Erik: Let in
        self.assertEqual(gui.session.sent[-1], {"c": "admit", "id": 1, "ok": True})
        frame(gui, 1)
        click(gui, gui.join_cards[0][2].center)                          # Ann: No
        self.assertEqual(gui.session.sent[-1], {"c": "admit", "id": 2, "ok": False})
        frame(gui, 1)
        self.assertEqual(gui.join_cards, [])

    def test_the_card_says_who_and_what_for_and_the_time_left(self):
        gui = self.hosting()
        gui.session.join_requests = requests("Erik", "Ann")
        texts = []
        import forge_table as ft
        real = ft.draw_text
        with mock.patch.object(ft, "draw_text", side_effect=lambda s, t, *a, **k: texts.append(t) or real(s, t, *a, **k)):
            frame(gui, 1)
        self.assertIn("Erik wants to join your game", texts)
        self.assertIn("Ann wants to watch your game", texts)
        self.assertTrue(any(t.startswith("Deck: Ur-Dragon  -  ") and t.endswith("s to answer") for t in texts), texts)

    def test_a_click_on_a_card_never_reaches_the_screen_under_it(self):
        gui = self.hosting()
        gui.session.join_requests = requests("Erik")
        frame(gui, 1)
        card = gui.join_cards[0][3]
        with mock.patch.object(gui.hosting_wait, "click") as under:
            click(gui, (card.x + 3, card.y + 3))
        under.assert_not_called()
        self.assertEqual(gui.session.sent, [])

    def test_the_cards_show_over_a_dialog_and_over_the_game(self):
        from tests.forge_fake import load_state
        gui = self.hosting()
        gui.session.handle({"t": "guest_joined", "name": "Sam", "code": "x"})
        gui.session.handle({"t": "ready", "protocol": 2})
        gui.session.handle(load_state("main1_start"))
        frame(gui, 2)
        gui.modal = onl.connection_lost_dialog("guest", lambda: None)
        gui.session.join_requests = requests("Ann")
        frame(gui, 1)
        self.assertEqual(len(gui.join_cards), 1)
        click(gui, gui.join_cards[0][1].center)
        self.assertEqual(gui.session.sent[-1], {"c": "admit", "id": 1, "ok": True})
        self.assertIsNotNone(gui.modal)                                  # the dialog under it didn't get the click

    def test_more_than_three_waiting_says_how_many_more(self):
        gui = self.hosting()
        gui.session.join_requests = requests("A", "B", "C", "D", "E")
        frame(gui, 1)
        self.assertEqual(len(gui.join_cards), 3)

    def test_the_cards_fit_at_every_size(self):
        for size, scale in SIZES:
            with self.subTest(size=size, scale=scale):
                gui = self.hosting(size, scale)
                gui.session.join_requests = requests("A" * 24, "B", "C")
                frame(gui, 1)
                screen = gui.screen.get_rect()
                for _id, let, no, card in gui.join_cards:
                    self.assertTrue(screen.contains(card), (card, screen))
                    self.assertTrue(card.contains(let) and card.contains(no))
                    self.assertFalse(let.colliderect(no))
                for a, b in zip(gui.join_cards, gui.join_cards[1:]):
                    self.assertFalse(a[3].colliderect(b[3]))

    def test_nobody_hosting_shows_no_card(self):
        gui = self.idle_gui()
        gui.session.join_requests = requests("Erik")
        frame(gui, 1)
        self.assertEqual(gui.join_cards, [])


# ---------------------------------------------------------------------------------------------------------------------
# 6. the Join window's list, and the Host screen without an invite code
# ---------------------------------------------------------------------------------------------------------------------
class JoinListTests(TempDecks):
    def join_window(self, games, size=(1360, 840), scale=1.0):
        gui = self.idle_gui(size=size, scale=scale)
        gui.online_prefs["relay"] = "relay.example.com:36900"
        with mock.patch.object(fn, "list_games", side_effect=games if callable(games) else (lambda *a, **k: games)):
            gui.menu.press(gui, "join_online")
            d = gui.modal
            self.assertFalse(d.by_hand)
            self.assertTrue(wait_for(lambda: d.games.fetched_at is not None, 5))
        d.games.REFRESH_SECONDS = 3600                                   # no second fetch from relay.example.com
        d.fields["name"].set("Sam")
        frame(gui, 1)
        return gui, d

    def rows(self, d):
        return sorted(n for _r, n in d.buttons if ":" in n)

    def test_each_game_gets_join_or_watch(self):
        games = [dict(listing(name="Karl"), room="room000001"),
                 dict(listing(name="Ann", playing=True), room="room000002"),
                 dict(listing(name="Bo", free=0), room="room000003"),
                 dict(listing(name="Old"), room="room000004", proto=3)]
        gui, d = self.join_window(games)
        self.assertEqual(self.rows(d), ["join:room000001", "watch:room000002"])
        self.assertEqual(d._list_status()[0], "4 games on the relay. The list updates by itself.")

    def test_no_games_yet_and_a_relay_that_cant_be_reached(self):
        gui, d = self.join_window([])
        self.assertIn("No games are waiting right now", d._list_status()[0])

        def down(*a, **k):
            raise fn.ListError("unreachable", "timed out")
        gui, d = self.join_window(down)
        self.assertIn("Can't reach the relay", d._list_status()[0])
        self.assertEqual(d._list_status()[1], onl.ORANGE)

    def test_join_uses_the_listed_room_and_fingerprint_and_waits_for_the_host(self):
        games = [dict(listing(name="Karl"), room="room000001")]
        gui, d = self.join_window(games)
        started = threading.Event()

        class Waiting:
            waiting_host = None

            def start(self):
                self.waiting_host = {"host": "Karl", "seconds": 60, "since": time.monotonic()}
                started.set()
                time.sleep(30)

            def abort(self):
                self.aborted = True

            def close(self):
                pass
        sess = Waiting()
        made = {}

        def fake_make(entry, name, address, port, fp, by_hand=False, watch=False, room=None, draft=False):
            made.update(address=address, port=port, fp=fp, room=room, by_hand=by_hand)
            return sess, None
        with mock.patch.object(gui, "make_guest_session", side_effect=fake_make):
            press_button(gui, d, "join:room000001")
        self.assertEqual(made, {"address": "relay.example.com", "port": 36900, "fp": FP, "room": "room000001",
                                "by_hand": False})
        self.assertTrue(started.wait(5))
        frame(gui, 1)
        self.assertTrue(d.message[0].startswith("Waiting for Karl to let you in ("), d.message)
        press_button(gui, d, "cancel")                                    # the first Cancel stops waiting
        self.assertTrue(getattr(sess, "aborted", False))
        self.assertIs(gui.modal, d)
        press_button(gui, d, "cancel")                                    # the second closes the window
        self.assertIsNone(gui.modal)

    def test_a_draft_needs_no_deck_and_watch_needs_none_either(self):
        games = [dict(listing(name="Karl", fmt="commander_draft", draft=True, players=4, free=3), room="room000001"),
                 dict(listing(name="Ann", playing=True), room="room000002")]
        gui, d = self.join_window(games)
        d.deck_problem = "Your deck (X): no commander found"
        got = []
        with mock.patch.object(gui, "make_guest_session", side_effect=lambda *a, **k: got.append(k) or (None, "stop")):
            press_button(gui, d, "join:room000001")
            press_button(gui, d, "watch:room000002")
        self.assertEqual([(k.get("draft"), k.get("watch")) for k in got], [(True, None), (None, True)])

    def test_connect_to_an_address_and_back(self):
        gui, d = self.join_window([])
        press_button(gui, d, "toggle")
        self.assertTrue(d.by_hand)
        self.assertEqual(d.focus, "address")
        frame(gui, 1)
        self.assertEqual(self.rows(d), [])                                # no list while typing an address
        press_button(gui, d, "toggle")
        self.assertFalse(d.by_hand)

    def test_by_address_without_a_deck_goes_as_a_possible_draft(self):
        """Found by test_cd5's live draft: by address there's no list to say the game is a draft, so a friend with no deck was
        stopped at "Choose your deck first." - now they connect, and a host that isn't drafting says so (needs_deck)."""
        gui, d = self.join_window([])
        press_button(gui, d, "toggle")
        d.fields["address"].set("203.0.113.7")
        d.fields["port"].set("36900")
        got = []

        class Refused:
            waiting_host = None

            def start(self):
                raise fn.NetRefused("needs_deck", "")

            def abort(self):
                pass

            def close(self):
                pass
        with mock.patch.object(gui, "make_guest_session", side_effect=lambda *a, **k: got.append(k) or (Refused(), None)):
            d.deck_problem = "Choose your deck first."
            d.join(gui)
            self.assertEqual(d.message[0], "Connecting to 203.0.113.7:36900...")       # not "(a draft)": it may not be one
            self.assertTrue(wait_for(lambda: d.job is None or d.job.finished, 5))
            frame(gui, 1)
            self.assertEqual(d.message[0], "Choose your deck first.")                   # not a draft: the deck is what's missing
            d.deck_problem = None
            d.join(gui)                                                                 # with a deck: an ordinary join
        self.assertEqual([(k.get("draft"), k.get("watch"), k.get("by_hand")) for k in got], [(True, None, True), (None, None, True)])
        self.assertIn("isn't a draft", str(fn.NetRefused("needs_deck", "")))

    def test_the_join_window_fits_at_every_size(self):
        games = [dict(listing(name="Player %d with a long name" % i, fmt="brawl", players=4, ai=1, rules=("turbo",)),
                      room="room%06d" % i) for i in range(8)]
        for size, scale in SIZES:
            with self.subTest(size=size, scale=scale):
                gui, d = self.join_window(games, size, scale)
                r = d.rect
                self.assertTrue(gui.screen.get_rect().contains(r))
                for b, _n in d.buttons:
                    self.assertTrue(r.contains(b), (b, r))
                for i, (a, an) in enumerate(d.buttons):              # round RLY3b: nor over one another
                    for b, bn in d.buttons[i + 1:]:
                        self.assertFalse(a.colliderect(b), (an, a, bn, b))
                self.assertGreaterEqual(d.rows_shown, 2)
                d.wheel(gui, -1)
                frame(gui, 1)
                self.assertEqual(d.scroll, 1)
                self.assertIn("Games 2-%d of 8" % (1 + d.rows_shown), d._list_status()[0])

    def test_no_relay_set_up_means_by_address_only(self):
        gui = self.idle_gui()
        gui.menu.press(gui, "join_online")
        self.assertTrue(gui.modal.by_hand)
        self.assertIsNone(gui.modal.games.relay)
        frame(gui, 1)
        self.assertNotIn("toggle", [n for _r, n in gui.modal.buttons])


class HostScreenTests(TempDecks):
    def test_through_the_relay_the_host_screen_has_no_code_and_names_the_listing(self):
        gui = self.idle_gui()
        s = fc.HostSession("me.dck", "Karl", 36800, fn.HostCert("x", "y", "cd" * 32), "guest.dck", upnp=False,
                           relay=("relay.example.com", 36900))
        s.relay_agent = mock.Mock()                                       # no real connection to relay.example.com
        s.handle({"t": "hosting", "port": 36800, "bind": "127.0.0.1"})
        s.relay_status = lambda: ("ready", "room000001", None)
        gui.session, gui.menu = s, None
        gui.hosting_wait = onl.HostWait(s, 36800, False)
        texts = []
        real = onl.draw_text
        with mock.patch.object(onl, "draw_text", side_effect=lambda sc, t, *a, **k: texts.append(t) or real(sc, t, *a, **k)):
            frame(gui, 1)
        joined = " ".join(texts)
        self.assertIn("Listed on the relay as: Karl  -  Commander - 2 players", joined)
        self.assertIn("pick your game from the list", joined)
        self.assertNotIn("invite", joined.lower())
        self.assertNotIn("password", joined.lower())
        self.assertEqual([n for _r, n in gui.hosting_wait.buttons], ["cancel"])

    def test_the_host_dialog_has_no_password(self):
        gui = self.idle_gui()
        gui.menu.press(gui, "host_online")
        self.assertEqual(onl.HostDialog.FIELDS, ("name", "port"))
        self.assertNotIn("password", gui.modal.fields)
        frame(gui, 1)
        self.assertNotIn("new_password", [n for _r, n in gui.modal.buttons])


# ---------------------------------------------------------------------------------------------------------------------
# 7. the bridge's source
# ---------------------------------------------------------------------------------------------------------------------
class SourceTests(unittest.TestCase):
    def src(self):
        with open(os.path.join(JAVA_SRC, "NetHost.java"), encoding="utf-8") as f:
            return f.read()

    def test_no_password_and_the_host_is_asked(self):
        s = self.src()
        self.assertNotIn("MANTICORE_NET_PASSWORD", s)
        self.assertNotIn("wrongTry", s)
        self.assertIn("static final int PROTOCOL_V = 4;", s)
        self.assertIn('if (c.equals("admit"))', s)
        self.assertIn("static final int MAX_WAITING = 3;", s)
        hs = s[s.index("static void handshake("):s.index("static int freeSeatNumber()")]
        # whoever would be turned away anyway is, before the host is asked; the deck is read only after the host said yes
        self.assertLess(hs.index("refusedBeforeAsking("), hs.index("askHost("))
        self.assertLess(hs.index("askHost("), hs.index("deckProblem("))
        self.assertLess(hs.index('kind.equals("rejoin")'), hs.index("askHost("))    # a rejoin token needs no approval

    def test_the_handshake_threads_leave_room_while_requests_wait(self):
        s = self.src()
        self.assertIn("new ThreadPoolExecutor(0, 8,", s)


# ---------------------------------------------------------------------------------------------------------------------
# 8. live: the real NetHost behind a relay
# ---------------------------------------------------------------------------------------------------------------------
LIVE = live.live_enabled()


class CloudInitTests(unittest.TestCase):
    """The rebuilt Always Free server gets RLY3's relay from relay/cloud_init.yaml (tools/make_relay_cloud_init.py, Round RLY1)."""

    def test_the_cloud_init_file_holds_this_relay_byte_for_byte(self):
        import base64
        import re
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        r = subprocess.run([sys.executable, os.path.join(root, "tools", "make_relay_cloud_init.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(root, "relay", "cloud_init.yaml"), encoding="utf-8") as f:
            yaml = f.read()
        b64 = re.search(r"path: /opt/manticore-relay/manticore_relay.py\n.*?content: (\S+)", yaml, re.S).group(1)
        with open(os.path.join(root, "relay", "manticore_relay.py"), "rb") as f:
            relay = f.read()
        self.assertEqual(base64.b64decode(b64), relay)
        self.assertIn(b'elif c == "list":', relay)                     # RLY3's game list is what the server will run


@unittest.skipUnless(LIVE, "needs Java and forge_runtime/")
class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fc.sync_bridge()
        cls.tmp = tempfile.mkdtemp(prefix="rly3_")
        cls.cert = fn.ensure_host_cert(cls.tmp, fc.find_java())
        cls.host_deck = deck_file(cls.tmp, "typal_lathril.txt", "Lathril")
        cls.guest_deck = deck_file(cls.tmp, "spellslinger_veyran.txt", "Veyran")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.relay = RelayThread()
        self.addCleanup(self.relay.stop)

    def start_host(self, **kw):
        port = free_port()
        h = fc.HostSession(self.host_deck, "Karl", port, self.cert, os.path.join(self.tmp, "guest_%d.dck" % port), upnp=False,
                           code="hostcode", seed=7, relay=("127.0.0.1", self.relay.port), **kw)
        h.stderr_path = os.path.join(self.tmp, "host_%d.log" % port)
        h.start()
        self.addCleanup(h.close)
        self.assertTrue(wait_for(lambda: h.hosting is not None or h.exited, 120, pump=[h]), "NetHost never got ready")
        self.assertTrue(wait_for(lambda: bool(self.games()), 15, pump=[h]), "the game never reached the relay's list")
        return h

    def games(self):
        return fn.list_games("127.0.0.1", self.relay.port)

    def joiner(self, game, name="Sam", watch=False):
        with open(self.guest_deck, encoding="utf-8") as f:
            dck = f.read()
        g = fc.NetSession("127.0.0.1", self.relay.port, name, "Veyran", "" if watch else dck, fingerprint=game["fp"],
                          code="guestcode", room=game["room"], watch=watch)
        out = {}

        def run():
            try:
                g.start()
                out["ok"] = True
            except Exception as e:                                     # noqa: BLE001
                out["error"] = e
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.addCleanup(g.close)
        return g, t, out

    def wait_request(self, h, n=1):
        self.assertTrue(wait_for(lambda: len(h.join_requests) >= n, 20, pump=[h]), "no join request")
        return sorted(h.join_requests.values(), key=lambda m: m["id"])

    def test_listed_let_in_played_and_watched(self):
        h = self.start_host()
        game = self.games()[0]
        self.assertEqual((game["name"], game["state"], game["free"], game["fp"]), ("Karl", "open", 1, self.cert.fingerprint))
        g, t, out = self.joiner(game)
        req = self.wait_request(h)[0]
        self.assertEqual((req["name"], req["kind"], req["deck"]), ("Sam", "play", "Veyran"))
        self.assertTrue(wait_for(lambda: g.waiting_host is not None, 5))
        h.admit(req["id"], True)
        t.join(30)
        self.assertTrue(out.get("ok"), out)
        self.assertTrue(wait_for(lambda: h.ready and g.ready and h.state and g.state, 60, pump=[h, g]), "no game")
        self.assertTrue(wait_for(lambda: self.games() and self.games()[0]["state"] == "playing", 10, pump=[h, g]))
        game = self.games()[0]
        self.assertTrue(game["watch"])
        w, t2, out2 = self.joiner(game, name="Ann", watch=True)
        req = self.wait_request(h)[0]
        self.assertEqual((req["name"], req["kind"]), ("Ann", "watch"))
        h.admit(req["id"], True)
        t2.join(30)
        self.assertTrue(out2.get("ok"), out2)
        self.assertTrue(wait_for(lambda: w.state is not None and "Ann" in h.spectators, 30, pump=[h, g, w]))
        self.assertTrue(w.state.get("spectator"))

    def test_no_deck_to_a_game_that_isnt_a_draft_is_turned_away_before_the_host_is_asked(self):
        h = self.start_host()
        game = self.games()[0]
        g = fc.NetSession("127.0.0.1", self.relay.port, "Sam", "", "", fingerprint=game["fp"], code="guestcode",
                          room=game["room"], draft=True)
        self.addCleanup(g.close)
        with self.assertRaises(fn.NetRefused) as cm:
            g.start()
        self.assertEqual(cm.exception.reason, "needs_deck")
        h.poll()
        self.assertEqual(h.join_requests, {})                               # Karl's table was never asked
        self.assertEqual(h.admitted, [])

    def test_turned_away_then_nobody_answers_then_gone_then_busy(self):
        h = self.start_host(approve_seconds=3)
        game = self.games()[0]
        g, t, out = self.joiner(game)                                     # 1. No
        h.admit(self.wait_request(h)[0]["id"], False)
        t.join(20)
        self.assertEqual(out["error"].reason, "declined")
        self.assertTrue(wait_for(lambda: not h.join_requests, 5, pump=[h]))
        g, t, out = self.joiner(game)                                     # 2. nobody answers within 3 s
        self.wait_request(h)
        t.join(20)
        self.assertEqual(out["error"].reason, "host_no_answer")
        self.assertIn("Karl didn't answer in time", str(out["error"]))
        self.assertTrue(wait_for(lambda: not h.join_requests, 5, pump=[h]))
        h2 = self.start_host()                                            # 3. a window closed while waiting
        game2 = [x for x in self.games() if x["fp"] == self.cert.fingerprint and x["room"] != game["room"]][0]
        g, t, out = self.joiner(game2)
        self.wait_request(h2)
        g.abort()
        t.join(10)
        self.assertTrue(wait_for(lambda: not h2.join_requests, 10, pump=[h2]), "the request stayed after the window closed")
        joiners = [self.joiner(game2, name="P%d" % i) for i in range(4)]   # 4. a fourth waiting at once: busy
        self.assertTrue(wait_for(lambda: len(h2.join_requests) >= 3 and any("error" in o for _g, _t, o in joiners), 20,
                                 pump=[h2]))
        busy = [o["error"].reason for _g, _t, o in joiners if "error" in o]
        self.assertEqual(busy, ["busy"])
        self.assertEqual(len(h2.join_requests), 3)


if __name__ == "__main__":
    unittest.main()
