# SPDX-License-Identifier: GPL-3.0-or-later
"""
online_screens.py - Round MP1: the screens for playing a friend online (1v1, the host's PC runs the game).

    the deck screen's "Host online" -> HostDialog (your name, the port, the relay or the router port by UPnP)
        -> ForgeTable.host_game -> HostWait, drawn by the table instead of the loading screen until the friend arrives:
           the relay's answer (the game is on its list) or the router's and your internet address, Cancel
    the deck screen's "Join online" -> JoinDialog (round RLY3: the relay's list of games - pick one; or type an address and
        port) -> a JoinJob connects on a worker thread -> the host lets me in (or not) -> ForgeTable.begin_online(session)
    the host's table, whenever someone asks: a Let in / No card (ForgeTable.draw_join_cards)
Round RLY3 (Karl, 2 Nov 2026): no invite codes and no passwords.
    either side, when the other table goes: ForgeTable shows "Your friend left" / "The host left" (connection_lost_dialog)

The network parts are in forge_net.py and forge_client.NetSession / HostSession; nothing here sends anything to Forge.
"""
import threading
import time

import pygame

import forge_dialogs as dlg
import formats
import forge_net
import gfx
import online_save
from gfx import DIM, GOLD, GREEN, ORANGE, RED, WHITE, clip_text, draw_text, round_rect, wrap_text

COLOURS = {"dim": DIM, "green": GREEN, "orange": ORANGE, "red": RED}


# ---- a one-line text box ------------------------------------------------------------------------------------------
class TextField:
    """One line of text the player types into. Ctrl+V pastes (the table's clipboard), Backspace / Ctrl+Backspace delete.
    A long value shows its end, so the caret is always visible."""

    def __init__(self, text="", max_len=60, placeholder="", allowed=None):
        self.text = text or ""
        self.max_len = max_len
        self.placeholder = placeholder
        self.allowed = allowed                    # None, or a string of the characters that may be typed
        self.rect = pygame.Rect(0, 0, 0, 0)

    def set(self, text):
        self.text = self._filter(text)[:self.max_len]

    def _filter(self, text):
        text = (text or "").replace("\r", " ").replace("\n", " ")
        if self.allowed is not None:
            text = "".join(ch for ch in text if ch in self.allowed)
        return "".join(ch for ch in text if ch.isprintable())

    def key(self, gui, ev):
        """True when the key was for this box."""
        k, mod = ev.key, getattr(ev, "mod", 0)
        ch = getattr(ev, "unicode", "") or ""
        if k == pygame.K_BACKSPACE:
            self.text = "" if mod & pygame.KMOD_CTRL else self.text[:-1]
            return True
        if k == pygame.K_v and mod & pygame.KMOD_CTRL:
            pasted = gui.read_clipboard() if hasattr(gui, "read_clipboard") else ""
            self.set(self.text + (pasted or "").strip())
            return True
        if ch and ch.isprintable() and not mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT):
            if self.allowed is None or ch in self.allowed:
                if len(self.text) < self.max_len:
                    self.text += ch
            return True
        return False

    def draw(self, gui, rect, focused, font=None):
        scr = gui.screen
        font = font or gui.font("body")
        self.rect = pygame.Rect(rect)
        round_rect(scr, rect, gfx.FIELD_BG, 6, 2 if focused else 1, GOLD if focused else gfx.FIELD_EDGE)
        pad = max(6, rect.h // 5)
        room = rect.w - 2 * pad
        shown = self.text
        if shown and font.size(shown)[0] > room:              # show the end of a long value
            while shown and font.size("..." + shown)[0] > room:
                shown = shown[1:]
            shown = "..." + shown
        blink = "|" if focused and int(time.time() * 2) % 2 == 0 else ""
        if shown or focused:
            draw_text(scr, shown + blink, rect.x + pad, rect.centery, font, WHITE, "midleft")
        elif self.placeholder:
            draw_text(scr, clip_text(self.placeholder, font, room), rect.x + pad, rect.centery, font, DIM, "midleft")


def _row_h(gui):
    return int(max(34, 40 * gui.L.fs))


def _label_w(gui, labels, font):
    return max(font.size(t)[0] for t in labels) + int(14 * gui.L.fs)


def tick_box(gui, owner, rect, on, label, name):
    """A square tick box with its label; registers `name` as a button of `owner`."""
    scr, fs = gui.screen, gui.L.fs
    side = rect.h
    box = pygame.Rect(rect.x, rect.y, side, side)
    round_rect(scr, box, gfx.FIELD_BG, 4, 2, GOLD if on else gfx.FIELD_EDGE)
    if on:
        pygame.draw.lines(scr, GOLD, False, [(box.x + side * 0.22, box.y + side * 0.52), (box.x + side * 0.42, box.y + side * 0.74),
                                             (box.x + side * 0.80, box.y + side * 0.26)], max(2, int(3 * fs)))
    font = gui.font("small")
    draw_text(scr, clip_text(label, font, rect.w - side - int(10 * fs)), box.right + int(10 * fs), box.centery, font, WHITE, "midleft")
    owner.buttons.append((pygame.Rect(rect), name))


RELAY_TICK = "Connect through the relay (recommended: works on any internet connection)"     # round RLY2


# ---- Host a game --------------------------------------------------------------------------------------------------
class HostDialog(dlg.Dialog):
    """Before hosting: your name, the port, and the relay (or whether to ask the router to open the port, UPnP)."""

    FIELDS = ("name", "port")

    def __init__(self, gui, deck_entry, prefs=None, deck_problem=None):
        super().__init__()
        prefs = prefs or {}
        self.entry = deck_entry
        self.deck_problem = deck_problem            # Round MP2b: only a saved game can be continued with this deck
        self.fields = {
            "name": TextField(prefs.get("name") or "", forge_net.NAME_MAX, "How your friend sees you"),
            "port": TextField(str(prefs.get("port") or forge_net.DEFAULT_PORT), 5, allowed="0123456789"),
        }
        self.upnp = bool(prefs.get("upnp", True))
        self.focus = "name"
        self.message = None                         # (text, colour)
        # Round MP2c: up to three friends, and AI players for the empty seats (four at most in all)
        self.guests = min(3, max(1, int(prefs.get("guests") or 1)))
        self.ai = min(3 - self.guests, max(0, int(prefs.get("ai") or 0)))
        # Round MP2d: through a relay (for internet providers that block incoming connections). Round RLY2: the relay is the
        # default - relay_config.json's address is filled in and ticked, unless the player last chose to host directly
        # ("direct") or typed a relay of their own ("relay").
        self.default_relay = prefs.get("relay_default") or ""
        relay_text = prefs.get("relay") or self.default_relay
        self.use_relay = bool(relay_text) and not prefs.get("direct")
        # Round MP2b: an unfinished hosted game that can be continued
        self.saved = gui.online_saved() if hasattr(gui, "online_saved") else None
        self.resume = False
        self.fields["relay"] = TextField(relay_text, 120, "relay address:port")
        self._restore_draft(getattr(gui, "host_dialog_kept", None))           # round HOST-DECK1: back from Change deck

    # round HOST-DECK1: what the dialog holds is kept (in memory only - never in settings.json) while
    # the player goes to the deck screen with Change deck, and comes back when Host online opens the dialog again
    DRAFT_FIELDS = ("name", "port", "relay")

    def draft(self):
        return {"fields": {n: self.fields[n].text for n in self.DRAFT_FIELDS}, "upnp": self.upnp, "guests": self.guests,
                "ai": self.ai, "use_relay": self.use_relay, "focus": self.focus}

    def _restore_draft(self, draft):
        if not isinstance(draft, dict):
            return
        for n, text in (draft.get("fields") or {}).items():
            if n in self.fields and isinstance(text, str):
                self.fields[n].set(text)
        self.upnp = bool(draft.get("upnp", self.upnp))
        self.use_relay = bool(draft.get("use_relay", self.use_relay))
        self.guests = min(3, max(1, int(draft.get("guests") or self.guests)))
        self.ai = min(3 - self.guests, max(0, int(draft.get("ai") or 0)))
        if draft.get("focus") in self.fields:
            self.focus = draft["focus"]

    def deck_text(self):
        """round HOST-DECK1: the "Your deck" row - the chosen deck (name, commanders, and its format when it isn't Commander), or,
        when a saved game is continued, the saved game's own deck (its seats are fixed, so there is no Change deck then)."""
        if self.resume and self.saved:
            return saved_deck_line(self.saved[0], self.saved[1])
        return deck_line(self.entry, with_format=True)

    def step(self, what, d):
        if what == "guests":
            self.guests = min(3, max(1, self.guests + d))
            self.ai = min(self.ai, 3 - self.guests)
        else:
            self.ai = min(3 - self.guests, max(0, self.ai + d))

    def relay_target(self):
        """(address, port) of the relay typed (round RLY2: an emptied box means the default relay), or a str saying what's
        wrong."""
        return forge_net.parse_relay(self.fields["relay"].text.strip() or self.default_relay)

    def problem(self):
        if not forge_net.clean_name(self.fields["name"].text):
            return "Type your name."
        if self.use_relay:
            target = self.relay_target()
            if isinstance(target, str):
                return target
        _port, why = forge_net.validate_port(self.fields["port"].text)
        return why

    def host(self, gui):
        why = self.problem() or (None if self.resume else self.deck_problem)
        if why:
            self.message = (why, RED)
            return
        port, _ = forge_net.validate_port(self.fields["port"].text)
        extra = {"guests": self.guests, "ai": self.ai} if (self.guests, self.ai) != (1, 0) and not self.resume else {}
        if self.resume and self.saved:
            extra["resume"] = (self.saved[0], self.saved[1])
        if self.use_relay:
            extra["relay"] = self.relay_target()
        error = gui.host_game(self.entry, forge_net.clean_name(self.fields["name"].text), port, self.upnp, **extra)
        if error:
            self.message = (error, RED)
        else:
            gui.host_dialog_kept = None                   # round HOST-DECK1
            self.done = True

    def draw(self, gui):
        L, scr = gui.L, gui.screen
        k = max(1.0, L.fs)
        title, body, small = gui.font("title", True), gui.font("body"), gui.font("small")
        rh = _row_h(gui)
        gap = int(10 * L.fs)
        pw = min(int(760 * k), L.W - 40)
        tw = pw - 52
        if self.resume:
            intro = wrap_text("You continue the saved game. Your friends find it in Join online; each gets their own seat back "
                              "with the same name as before, once you let them in.", small, tw)
        else:
            fmt = formats.normal(getattr(self.entry, "format", None))          # round MP3a: the game plays my deck's format
            intro = wrap_text("Your friends join your game over the internet, each with their own deck. "    # HOST-DECK1: the deck
                              "This is a %s game: your friends need %s."                                       # has its own row
                              % (formats.name(fmt), formats.wanted_words(fmt)), small, tw)
        saved_line = []
        if self.saved:
            folder, meta, playable = self.saved
            saved_line = wrap_text(("Saved game: " if playable else "Saved game (can't be continued with this version): ")
                                   + online_save.describe(meta), small, tw - 2 * max(gui.button_width("Continue it", "small"),
                                                                                     gui.button_width("Discard", "small")) - 30)
        ai_note = wrap_text("The AI players use the decks chosen for AI 1%s on the deck screen." % (
            "" if self.ai == 1 else " and AI 2"), small, tw) if self.ai and not self.resume else []
        note = wrap_text("Your game goes on the relay's list: your friends pick it in Join online, whatever your internet "
                         "connection is, and you let each of them in." if self.use_relay else
                         "Your friend types your address and port in Join online, and you let them in. The first time, "
                         "Windows may ask whether Java may use the network: allow it, or your friend can't connect.", small, tw)
        msg = wrap_text(self.message[0], small, tw)[:3] if self.message else []
        bh = int(max(42, 46 * L.fs))
        need = (20 + title.get_height() + 8 + len(intro) * small.get_height() + gap + 4 * (rh + gap) + 2 * (rh + gap)
                + ((max(rh, len(saved_line) * small.get_height()) + gap) if saved_line else 0)
                + len(ai_note) * small.get_height() + len(note) * small.get_height() + gap + len(msg) * small.get_height()
                + gap + bh + 20)
        # round HOST-DECK1: the deck row costs a row. In a short window (big text) the grey note under the options gives it
        # back first, then the intro (the deck row names the format when it isn't Commander), then the AI players' note
        for which in ("note", "intro", "ai_note"):
            lines = {"note": note, "intro": intro, "ai_note": ai_note}[which]
            if need <= L.H - 40 or not lines:
                continue
            need -= len(lines) * small.get_height()
            if which == "note":
                note = []
            elif which == "intro":
                intro = []
            else:
                ai_note = []
        rect = self.panel(gui, pw, min(need, L.H - 40), real=True)
        x, y = rect.x + 26, rect.y + 20
        draw_text(scr, "Continue a saved game online" if self.resume else "Host a game online", x, y, title, WHITE)
        y += title.get_height() + 8
        for ln in intro:
            draw_text(scr, ln, x, y, small, gfx.BODY_TEXT)
            y += small.get_height()
        y += gap
        if saved_line:                                 # Round MP2b: the saved game, with Continue it / Discard
            row_h = max(rh, len(saved_line) * small.get_height())
            yy = y + (row_h - len(saved_line) * small.get_height()) // 2
            for ln in saved_line:
                draw_text(scr, ln, x, yy, small, GOLD if self.saved[2] else DIM)
                yy += small.get_height()
            dw = max(gui.button_width("Discard", "small"), int(90 * L.fs))
            cw_ = max(gui.button_width("Continue it", "small"), gui.button_width("New game", "small"), int(110 * L.fs))
            bx = rect.right - 26 - dw
            self.button(gui, pygame.Rect(bx, y, dw, rh), "Discard", "discard_saved", not self.resume, fkey="small")
            if self.saved[2]:
                self.button(gui, pygame.Rect(bx - 8 - cw_, y, cw_, rh), "New game" if self.resume else "Continue it",
                            "toggle_resume", fkey="small")
            y += row_h + gap
        labels = {"name": "Your name", "port": "Port"}
        lw = _label_w(gui, list(labels.values()) + ["Friends", "Relay", "Your deck"], body)
        # round HOST-DECK1 (rage_237's report): which deck I'll play, with a way back to change it - as the Join dialog has
        draw_text(scr, "Your deck", x, y + rh // 2, body, WHITE, "midleft")
        dw = rect.right - 26 - (x + lw)
        if not self.resume:
            cw_ = max(gui.button_width("Change deck", "small"), int(130 * L.fs))
            self.button(gui, pygame.Rect(rect.right - 26 - cw_, y, cw_, rh), "Change deck", "change_deck", fkey="small")
            dw -= cw_ + 12
        self.deck_line = self.deck_text()
        draw_text(scr, clip_text(self.deck_line, body, dw), x + lw, y + rh // 2, body,
                  RED if (self.deck_problem and not self.resume) else GOLD, "midleft")
        y += rh + gap
        for name in self.FIELDS:
            draw_text(scr, labels[name], x, y + rh // 2, body, WHITE, "midleft")
            fx = x + lw
            fw = rect.right - 26 - fx
            if name == "port":
                fw = min(fw, int(140 * L.fs))
            self.fields[name].draw(gui, pygame.Rect(fx, y, fw, rh), self.focus == name)
            self.buttons.append((pygame.Rect(fx, y, fw, rh), "field_" + name))
            y += rh + gap
        # Round MP2c: how many friends, how many AI players (a saved game has its own)
        if self.resume:
            draw_text(scr, clip_text("Playing with: " + online_save.who(self.saved[1]), body, tw), x, y + rh // 2, body,
                      WHITE, "midleft")
        else:
            draw_text(scr, "Friends", x, y + rh // 2, body, WHITE, "midleft")
            sw = max(rh, gui.button_width("+", "small"))
            bx = x + lw
            for what, label, value in (("guests", None, self.guests), ("ai", "AI players", self.ai)):
                if label:
                    bx += gap * 2
                    draw_text(scr, label, bx, y + rh // 2, body, WHITE, "midleft")
                    bx += body.size(label)[0] + gap
                lo, hi = (1, 3) if what == "guests" else (0, 3 - self.guests)
                self.button(gui, pygame.Rect(bx, y, sw, rh), "-", what + "_minus", value > lo, fkey="small")
                bx += sw + 6
                vw = body.size("8")[0] + 2 * gap
                draw_text(scr, str(value), bx + vw // 2, y + rh // 2, body, GOLD, "center")
                bx += vw + 6
                self.button(gui, pygame.Rect(bx, y, sw, rh), "+", what + "_plus", value < hi, fkey="small")
                bx += sw
        y += rh + gap
        for ln in ai_note:
            draw_text(scr, ln, x, y, small, DIM)
            y += small.get_height()
        if not self.use_relay:
            tick_box(gui, self, pygame.Rect(x, y + (rh - int(26 * L.fs)) // 2, rect.w - 52, int(26 * L.fs)), self.upnp,
                     "Try to open my router port automatically (UPnP)", "upnp")
            y += rh + gap
        # Round MP2d: through a relay
        tick_box(gui, self, pygame.Rect(x, y + (rh - int(26 * L.fs)) // 2, rect.w - 52, int(26 * L.fs)), self.use_relay,
                 RELAY_TICK, "use_relay")
        y += rh + gap
        if self.use_relay:
            draw_text(scr, "Relay", x, y + rh // 2, body, WHITE, "midleft")
            fx = x + lw
            self.fields["relay"].draw(gui, pygame.Rect(fx, y, rect.right - 26 - fx, rh), self.focus == "relay")
            self.buttons.append((pygame.Rect(fx, y, rect.right - 26 - fx, rh), "field_relay"))
            y += rh + gap
        for ln in note:
            draw_text(scr, ln, x, y, small, DIM)
            y += small.get_height()
        y += gap
        if msg:
            for ln in msg:
                draw_text(scr, ln, x, y, small, self.message[1])
                y += small.get_height()
        by = rect.bottom - 18 - bh
        cw = max(gui.button_width("Cancel"), int(130 * L.fs))
        self.button(gui, pygame.Rect(x, by, cw, bh), "Cancel", "cancel")
        hw = max(gui.button_width("Host"), int(200 * L.fs))
        ok = self.problem() is None
        label = "Continue" if self.resume else "Host"
        hw = max(hw, gui.button_width(label))
        self.button(gui, pygame.Rect(rect.right - 26 - hw, by, hw, bh), label, "host", ok, True, ok)

    def click(self, gui, pos, button):
        name = self.button_at(pos)
        if name is None:
            return
        if name.startswith("field_"):
            self.focus = name[len("field_"):]
        elif name == "upnp":
            self.upnp = not self.upnp
        elif name == "toggle_resume" and self.saved and self.saved[2]:     # Round MP2b
            self.resume = not self.resume
            self.message = None
            if self.resume and self.saved[1].get("host"):
                self.fields["name"].set(self.saved[1]["host"])          # the saved game knows you by this name
        elif name == "discard_saved":
            gui.discard_online_save()
            self.saved = gui.online_saved()
            self.resume = False
        elif name == "use_relay":
            self.use_relay = not self.use_relay
            if self.use_relay and not self.fields["relay"].text:
                self.focus = "relay"
            elif not self.use_relay and self.focus == "relay":
                self.focus = "name"
        elif name in ("guests_minus", "guests_plus", "ai_minus", "ai_plus"):
            what, d = name.split("_")
            self.step(what, 1 if d == "plus" else -1)
        elif name == "change_deck" and not self.resume:     # round HOST-DECK1: back to the deck screen, keeping what's typed
            gui.host_dialog_kept = self.draft()
            self.done = True
        elif name == "cancel":
            self.close(gui)
        elif name == "host":
            self.host(gui)

    def close(self, gui):
        gui.host_dialog_kept = None                       # round HOST-DECK1: Cancel forgets what Change deck kept
        self.done = True

    def key(self, gui, ev):
        k, mod = ev.key, getattr(ev, "mod", 0)
        if k == pygame.K_ESCAPE:
            self.close(gui)
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.host(gui)
        elif k == pygame.K_TAB:
            order = self.FIELDS + (("relay",) if self.use_relay else ())
            i = order.index(self.focus) if self.focus in order else 0
            self.focus = order[(i + (-1 if mod & pygame.KMOD_SHIFT else 1)) % len(order)]
        else:
            self.fields[self.focus].key(gui, ev)
            self.message = None


# ---- the host's waiting screen ------------------------------------------------------------------------------------
class HostWait:
    """Drawn by the table while it hosts and not every friend has joined yet (ForgeTable.hosting_wait).
    Round RLY3 (no invite codes): through the relay, the game is on the relay's list and the friend picks it there; directly,
    the friend types this PC's internet address and port - the router's (UPnP), the PC's Tailscale address when the router
    can't help (CGNAT), or typed - so the screen shows it with a Copy button. Either way the host lets each person in (the
    table's Let in / No cards, ForgeTable.draw_join_cards)."""

    def __init__(self, session, port, upnp_wanted):
        self.session = session
        self.port = port
        self.upnp_wanted = upnp_wanted
        self.address = TextField("", 120, "Your internet address (see the line above)")
        self.address_from = None                  # "router" / "tailscale" / None (typed)
        self.copied = None                        # time the address was copied
        self.buttons = []
        self.t0 = time.monotonic()
        self.tailscale_checked = False

    # what to show
    def upnp_result(self):
        s = self.session
        if s.upnp is not None:
            return s.upnp
        return "waiting" if self.upnp_wanted else "off"

    def update(self):
        """Fill in the address from what the router said, once (the player can still change it)."""
        u = self.session.upnp
        if u is not None and self.address_from is None and not self.address.text:
            ip = u.get("external_ip")
            if u.get("ok") and ip:
                self.address.set(ip)
                self.address_from = "router"
            elif u.get("reason") == "cgnat" and not self.tailscale_checked:
                self.tailscale_checked = True
                ts = forge_net.tailscale_address()
                if ts:
                    self.address.set(ts)
                    self.address_from = "tailscale"

    def relay(self):
        """Round MP2d: (status, room, error) when hosting through a relay, else None."""
        rs = getattr(self.session, "relay_status", None)
        return rs() if callable(rs) else None

    def address_text(self):
        """Round RLY3: "address:port" for the friend to type (a direct game), or None while there's no usable address."""
        addr = self.address.text.strip()
        if not addr or forge_net.validate_address(addr):
            return None
        return ("[%s]:%d" if ":" in addr else "%s:%d") % (addr, self.port)

    def failed(self):
        s = self.session
        if s.host_failed:
            return s.host_failed.get("text") or "Hosting failed."
        if s.exited and not s.hosting_cancelled:
            return "The rules engine stopped before your friend joined (details in forge_engine.log)."
        return None

    # input
    def click(self, gui, pos, button):
        name = next((n for r, n in reversed(self.buttons) if r.collidepoint(pos)), None)
        if name == "copy_address" and self.address_text():
            gui.write_clipboard(self.address_text())
            self.copied = time.monotonic()
        elif name in ("cancel", "back"):
            gui.cancel_hosting()

    def key(self, gui, ev):
        if ev.key == pygame.K_ESCAPE:
            gui.cancel_hosting()
        elif self.relay() is None and self.address.key(gui, ev):
            self.address_from = None

    # drawing
    def button(self, gui, rect, label, name, enabled=True, primary=False):
        gui.draw_button(rect, label, name, enabled, primary, primary, hit=False, fkey="small")
        if enabled:
            self.buttons.append((pygame.Rect(rect), name))

    def draw(self, gui):
        self.update()
        scr, L = gui.screen, gui.L
        k = max(1.0, L.fs)
        self.buttons = []
        big, body, bodyb, small = gui.font("big", True), gui.font("body"), gui.font("body", True), gui.font("small")
        pw = min(int(900 * k), L.W - 40)
        tw = pw - 60
        rh = _row_h(gui)
        gap = int(10 * L.fs)
        bh = int(max(36, 40 * L.fs))
        failed = self.failed()
        s = self.session
        lines = []                                 # (text, font, colour) under the title
        if failed:
            lines += [(ln, body, RED) for ln in wrap_text(failed, body, tw)[:4]]
        elif s.hosting is None:
            dots = "." * (1 + int(time.time() * 2) % 3)
            lines.append(("Starting the rules engine" + dots + "  (10-20 seconds)", body, WHITE))
        elif getattr(s, "resume", None):           # Round MP2b: continuing a saved game
            dots = "." * (1 + int(time.time() * 2) % 3)
            if s.resuming:
                done, total = s.replay_progress
                lines.append(("Restoring the saved game%s  (%d of %d actions)" % (dots, done, total) if total else
                              "Restoring the saved game" + dots, body, WHITE))
            names = s.waited_for() if hasattr(s, "waited_for") else (
                [g.get("name") for g in (s.seat_list or [])] or [n for _seat, n, _d in s.resume.get("guests") or []])
            missing = [n for n in names if n not in (s.guests_joined or [])]
            out = sorted(s.out_guests()) if hasattr(s, "out_guests") else []
            if out:                                # Round RESUME2: a guest who had lost isn't waited for
                lines.append(("%s %s out of the game - not waiting for %s" % (
                    " and ".join(out), "is" if len(out) == 1 else "are", "them"), small, DIM))
            if missing:
                lines.append(("Waiting for %s to join again%s" % (" and ".join(missing), dots if not s.resuming else ""),
                              body if not s.resuming else small, WHITE))
            if s.guests_joined:
                lines += [(ln, small, GREEN) for ln in wrap_text("Back: " + ", ".join(s.guests_joined), small, tw)[:2]]
        else:
            dots = "." * (1 + int(time.time() * 2) % 3)
            wanted = getattr(s, "guests_wanted", 1)
            joined = list(getattr(s, "guests_joined", []) or [])
            if wanted <= 1:
                lines.append(("Waiting for your friend to join" + dots, body, WHITE))
            else:                                  # Round MP2c: several friends
                lines.append(("Waiting for your friends to join (%d of %d here)%s" % (len(joined), wanted, dots), body, WHITE))
                if joined:
                    lines += [(ln, small, GREEN) for ln in wrap_text("Joined: " + ", ".join(joined), small, tw)[:2]]
        rel = self.relay()
        if rel is not None:                        # Round MP2d: through a relay, the router doesn't matter
            text, colour = relay_line(rel, self.session.relay)
        else:
            text, colour = forge_net.upnp_line(self.upnp_result(), self.port)
        status = [(ln, small, COLOURS.get(colour, DIM)) for ln in wrap_text(text, small, tw)[:3]]
        if self.address_from == "tailscale":
            status += [(ln, small, DIM) for ln in wrap_text("Your Tailscale address is filled in below: your friend needs "
                                                            "Tailscale too (README part C).", small, tw)]
        refusals = len(s.join_refusals)
        if refusals:
            why = {"full": "the game already full", "deck": "a deck that couldn't be used", "version": "a different version",
                   "not_started": "asked to watch before the start"}.get(s.join_refusals[-1].get("reason"), "a problem")
            status.append(("Someone tried to join and was turned away (%s)%s." % (why, " - %d tries" % refusals if refusals > 1
                                                                                   else ""), small, ORANGE))
        # Round RLY3: how friends find this game, instead of an invite code
        if rel is not None:
            how = ("Your friends open Join online and pick your game from the list. You'll be asked to let each of them in."
                   if rel[0] == "ready" else "Your game goes on the relay's list as soon as the relay answers.")
        else:
            how = ("Tell your friend the address and port below: they type it in Join online > Connect to an address. "
                   "You'll be asked to let them in.")
        how_lines = [(ln, small, WHITE if rel is None or rel[0] == "ready" else DIM) for ln in wrap_text(how, small, tw)[:3]]
        hint = ("Type your internet address above. Without automatic port opening, find it by searching \"what is my IP\" "
                "in a web browser, and open the port by hand (README part B).")
        hint_lines = wrap_text(hint, small, tw)[:3] if not self.address_text() and not failed and rel is None else []
        h = (24 + big.get_height() + 6 + len(lines) * (body.get_height() + 2) + gap + len(status) * small.get_height() + gap
             + rh + gap + len(how_lines) * small.get_height() + gap + len(hint_lines) * small.get_height()
             + small.get_height() + gap + bh + 24)
        rect = pygame.Rect(0, 0, pw, min(h, L.H - 40))
        rect.center = (L.W // 2, L.H // 2)
        gfx.shadowed(scr, rect, 16, 6, 120)
        round_rect(scr, rect, gfx.DIALOG_BG, 16, 2, gfx.DIALOG_EDGE)
        x, y = rect.x + 30, rect.y + 24
        draw_text(scr, "Hosting a game", x, y, big, GOLD)
        y += big.get_height() + 6
        for ln, f, c in lines:
            draw_text(scr, ln, x, y, f, c)
            y += f.get_height() + 2
        y += gap
        for ln, f, c in status:
            draw_text(scr, ln, x, y, f, c)
            y += f.get_height()
        y += gap
        if not failed:
            if rel is not None:                    # Round MP2d: no address to give - the relay lists the game
                listing = getattr(s, "listing", None)
                shown = listing() if callable(listing) else None
                what = ("Listed on the relay as: %s  -  %s" % (shown["name"], shown["game"]) if shown and rel[0] == "ready"
                        else "Through the relay at %s:%d" % self.session.relay)
                draw_text(scr, clip_text(what, bodyb, tw), x, y + rh // 2, bodyb, WHITE, "midleft")
            else:
                lab = "Your internet address"
                lw = bodyb.size(lab)[0] + int(14 * L.fs)
                draw_text(scr, lab, x, y + rh // 2, bodyb, WHITE, "midleft")
                fr = pygame.Rect(x + lw, y, rect.right - 30 - x - lw, rh)
                self.address.draw(gui, fr, True)
            y += rh + gap
            for ln, f, c in how_lines:
                draw_text(scr, ln, x, y, f, c)
                y += f.get_height()
            y += gap
            for ln in hint_lines:
                draw_text(scr, ln, x, y, small, DIM)
                y += small.get_height()
            if rel is None:
                addr = self.address_text()
                draw_text(scr, clip_text("Port %d%s" % (self.port, ("  -  your friend types " + addr) if addr else ""),
                                         small, tw), x, y, small, WHITE if addr else DIM)
            y += small.get_height()
            if self.copied and time.monotonic() - self.copied < 3:
                draw_text(scr, "Copied the address.", x, y, small, GREEN)
        by = rect.bottom - 20 - bh
        if failed:
            bw = max(gui.button_width("Back to the deck screen", "small"), int(240 * L.fs))
            self.button(gui, pygame.Rect(rect.right - 30 - bw, by, bw, bh), "Back to the deck screen", "back", True, True)
            return
        cw = max(gui.button_width("Cancel", "small"), int(120 * L.fs))
        self.button(gui, pygame.Rect(x, by, cw, bh), "Cancel", "cancel")
        if rel is None:
            iw = max(gui.button_width("Copy address", "small"), int(200 * L.fs))
            self.button(gui, pygame.Rect(rect.right - 30 - iw, by, iw, bh), "Copy address", "copy_address",
                        bool(self.address_text()), True)


# ---- Join a game --------------------------------------------------------------------------------------------------
class JoinJob:
    """Connects to the host on a worker thread: NetSession.start() can take a while (the connection, then the host's answer -
    round RLY3: up to about a minute while the host decides whether to let me in), and the window must keep drawing meanwhile."""

    def __init__(self, session):
        self.session = session
        self.finished = False
        self.error = None                        # a NetRefused, or another exception's plain text
        self.cancelled = False
        self.thread = threading.Thread(target=self._run, daemon=True, name="join")

    def start(self):
        self.thread.start()
        return self

    def _run(self):
        try:
            self.session.start()
        except forge_net.NetRefused as e:
            self.error = e
        except Exception as e:                   # the window must survive whatever happens here
            self.error = forge_net.NetRefused("unknown", "%s: %s" % (type(e).__name__, e))
        finally:
            if self.cancelled and self.error is None:
                self.session.close()
            self.finished = True


class GameList:
    """Round RLY3: the relay's list of games, fetched on a worker thread every REFRESH_SECONDS while the Join window shows it."""

    REFRESH_SECONDS = 4.0

    def __init__(self, relay):
        self.relay = relay                        # (address, port), or None: no relay set up in this copy
        self.games = None                         # None until the first answer; then a list (newest first)
        self.error = None                         # the last failure, in plain words (the old list stays)
        self.fetched_at = None
        self.busy = False

    def tick(self):
        if self.relay is None or self.busy:
            return
        if self.fetched_at is not None and time.monotonic() - self.fetched_at < self.REFRESH_SECONDS:
            return
        self.busy = True
        threading.Thread(target=self._run, daemon=True, name="game-list").start()

    def refresh_now(self):
        self.fetched_at = None
        self.tick()

    def _run(self):
        try:
            games = forge_net.list_games(self.relay[0], self.relay[1], timeout=5)
            self.games, self.error = games, None
        except forge_net.ListError as e:
            self.error = str(e)
        except Exception as e:                    # the window must survive whatever happens here
            self.error = "Couldn't get the list of games (%s)." % type(e).__name__
        finally:
            self.fetched_at = time.monotonic()
            self.busy = False


class JoinDialog(dlg.Dialog):
    """Join a friend's game. Round RLY3 (no invite codes, no passwords): the games waiting on the relay are listed - pick one and
    press Join (or Watch, once it is under way); the host is asked to let you in. A friend hosting without the relay is joined by
    typing their address and port ("Connect to an address")."""

    ROWS_SHOWN = 5                                         # games shown at once; fewer (2 at least) in a small window with big text
    MIN_ROWS = 2
    rows_shown = ROWS_SHOWN

    def __init__(self, gui, deck_entry, prefs=None, deck_problem=None):
        super().__init__()
        prefs = prefs or {}
        self.entry = deck_entry
        self.deck_problem = deck_problem          # Round MP2: Join can't be used with this deck, but Watch can
        self.game_format = None                   # Round MP3a: the format of the game being joined
        relay = forge_net.parse_relay(prefs.get("relay") or prefs.get("relay_default") or "")
        self.games = GameList(None if isinstance(relay, str) else relay)
        self.by_hand = self.games.relay is None
        self.fields = {
            "address": TextField(prefs.get("address") or "", 120, "e.g. 203.0.113.7 or a Tailscale address"),
            "port": TextField(str(prefs.get("port") or forge_net.DEFAULT_PORT), 5, allowed="0123456789"),
            "name": TextField(prefs.get("name") or "", forge_net.NAME_MAX, "How your friend sees you"),
        }
        self.focus = "name"
        self.known = dict(prefs.get("known_hosts") or {})          # "address:port" -> fingerprint, from earlier games
        self.message = None
        self.job = None
        self.joining = None                       # the listed game being joined (its "name"), while a JoinJob runs
        self.scroll = 0
        self.room = None
        self.maybe_draft = False                  # round RLY3: joined by address without a deck
        self.games.tick()

    def order(self):
        return ("name", "address", "port") if self.by_hand else ("name",)

    def target(self):
        """(address, port, fingerprint or None) typed by hand, or a str problem."""
        addr = self.fields["address"].text.strip()
        why = forge_net.validate_address(addr)
        if why:
            return why
        port, why = forge_net.validate_port(self.fields["port"].text)
        if why:
            return why
        return addr, port, self.known.get("%s:%d" % (addr, port))

    def format_problem(self, gui):
        """Round MP3a: the game is of a format my chosen deck isn't - say so before connecting, and switch the deck screen to that
        format (its decks then become my choice). None when my deck fits (or the format isn't known: typed by hand)."""
        game = getattr(self, "game_format", None)
        if not game or self.entry is None:
            return None
        mine = formats.normal(getattr(self.entry, "format", None))
        if formats.online_match(game, mine):
            return None
        why = formats.online_mismatch(game, mine)
        menu = getattr(gui, "menu", None)
        if menu is not None and hasattr(menu, "set_format"):
            menu.set_format(formats.screen(game))
            new = getattr(menu, "mine", None)
            if new is not None and formats.online_match(game, getattr(new, "format", None)):
                self.entry = new
                self.deck_problem = gui._online_deck_problem(new) if hasattr(gui, "_online_deck_problem") else None
                return why + " The deck screen now shows %s decks: %s is chosen - press Join again." % (
                    formats.name(formats.screen(game)), getattr(new, "name", "") or "a deck")
            return why + " You have no %s decks yet: import one first." % formats.name(formats.screen(game))
        return why

    def problem(self, listed=False):
        if not forge_net.clean_name(self.fields["name"].text):
            return "Type your name."
        if self.by_hand and not listed:
            t = self.target()
            if isinstance(t, str):
                return t
        return None

    def join_listed(self, gui, game, watch=False):
        """Join (or watch) a game from the relay's list."""
        if self.job is not None:
            return
        why = self.problem(listed=True)
        drafting = bool(game.get("draft")) and not watch      # Round CD5: a draft needs no deck
        why = why or (None if (watch or drafting) else self.deck_problem)
        if why:
            self.message = (why, RED)
            return
        self.game_format = None if (watch or drafting) else game.get("fmt")
        mismatch = self.format_problem(gui)                   # round MP3a: before connecting
        if mismatch:
            self.message = (mismatch, ORANGE if self.entry is not None and not self.deck_problem
                            and formats.online_match(self.game_format, getattr(self.entry, "format", None)) else RED)
            return
        extra = {"watch": True} if watch else ({"draft": True} if drafting else {})
        extra["room"] = game["room"]
        address, port = self.games.relay
        self._start(gui, address, port, game["fp"], False, extra, game.get("name") or "the host", watch)

    def join(self, gui, watch=False):
        """Join (or watch) a game by its typed address and port."""
        if self.job is not None or not self.by_hand:
            return
        why = self.problem()
        if why:
            self.message = (why, RED)
            return
        address, port, fp = self.target()
        self.game_format = None
        extra = {"watch": True} if watch else {}
        if not watch and self.deck_problem:
            # Round RLY3: by address there's no list to say whether the game is a draft, and a friend joining a draft needs no
            # deck (CD5). So go without one: a host that isn't drafting turns this away at once ("needs_deck", before its table is
            # asked), and then the deck's own problem is what this window says.
            extra = {"draft": True, "maybe": True}
        self._start(gui, address, port, fp, True, extra, "%s:%d" % (address, port), watch)

    def _start(self, gui, address, port, fp, by_hand, extra, who, watch):
        maybe = extra.pop("maybe", False)                # round RLY3: a deck-less join by address - a draft, if the host is drafting
        self.maybe_draft = maybe
        session, error = gui.make_guest_session(self.entry, forge_net.clean_name(self.fields["name"].text), address, port,
                                                fp, by_hand=by_hand, **extra)
        if error:
            self.message = (error, RED)
            return
        self.connecting_to = who
        self.watching = watch
        self.joining = who
        drafting = bool(extra.get("draft") and not maybe)
        bring = "" if (watch or extra.get("draft")) else " with %s" % (getattr(self.entry, "name", "") or "your chosen deck")
        self.message = ("Connecting to %s%s%s..." % (who, " (a draft)" if drafting else "", bring), DIM)
        self.job = JoinJob(session).start()

    def poll(self, gui):
        """Called every frame by the table while this dialog is open."""
        if not self.by_hand and self.job is None:
            self.games.tick()
        job = self.job
        if job is None:
            return
        wh = getattr(job.session, "waiting_host", None)
        if wh and not job.finished:                           # round RLY3: the host's table is deciding
            left = max(0, int(wh["seconds"] - (time.monotonic() - wh["since"])))
            self.message = ("Waiting for %s to let you in (%d s)..." % (wh["host"], left), GOLD)
        if not job.finished:
            return
        self.job = None
        self.joining = None
        if job.cancelled:
            return
        if job.error is not None:
            if getattr(job.error, "reason", None) == "needs_deck" and self.deck_problem:
                self.message = (self.deck_problem, RED)  # round RLY3: not a draft after all - the deck is what's missing
            else:
                self.message = (str(job.error), RED)
            self.games.refresh_now()
            return
        gui.begin_online(job.session)
        self.done = True

    # ---- drawing ----
    def _row_label(self, game):
        can_join, can_watch, why = forge_net.joinable(game)
        if can_join:
            return "Join", "join", True
        if can_watch:
            return "Watch", "watch", True
        return {"full": "Full", "playing": "Playing", }.get(why, "Other version"), None, False

    def draw(self, gui):
        self.poll(gui)
        L, scr = gui.L, gui.screen
        k = max(1.0, L.fs)
        title, body, bodyb, small = gui.font("title", True), gui.font("body"), gui.font("body", True), gui.font("small")
        rh = _row_h(gui)
        gap = int(10 * L.fs)
        pw = min(int(780 * k), L.W - 40)
        tw = pw - 52
        busy = self.job is not None
        if self.deck_problem:
            intro = wrap_text("%s - you can still watch a game, or join a draft." % self.deck_problem.rstrip("."), small, tw)
        elif self.by_hand:
            intro = wrap_text("Type the address and port your friend's Host screen shows. They'll be asked to "
                              "let you in.", small, tw)
        else:
            intro = wrap_text("Pick your friend's game and press Join. They'll be asked to let you in.", small, tw)
        if self.by_hand:
            note = wrap_text("The first time you connect to an address, this program can't check that it's really your "
                             "friend's PC; after that it remembers it." if self.games.relay is not None else
                             "No relay is set up in this copy, so friends are joined by their address.", small, tw)
        else:
            note = []
        msg = wrap_text(self.message[0], small, tw)[:3] if self.message else []
        bh = int(max(42, 46 * L.fs))
        list_h = 0 if self.by_hand else 12 + small.get_height() + gap + 4                # + the games themselves, below
        rows = len(self.order()) + 1                     # bug-1567732410072956951: + the "Your deck" row
        need = (20 + title.get_height() + 8 + len(intro) * small.get_height() + gap + rows * (rh + gap) + list_h + rh + gap
                + len(note) * small.get_height() + gap + 3 * small.get_height() + gap + bh + 20)
        if not self.by_hand:                             # round RLY3b: with the "Your deck" row, 5 games don't fit at 1360x840 @200%
            self.rows_shown = max(self.MIN_ROWS, min(self.ROWS_SHOWN, (L.H - 40 - need) // (rh + 6)))
            need += self.rows_shown * (rh + 6)
        rect = self.panel(gui, pw, min(need, L.H - 40), real=True)
        x, y = rect.x + 26, rect.y + 20
        draw_text(scr, "Join a friend's game", x, y, title, WHITE)
        y += title.get_height() + 8
        for ln in intro:
            draw_text(scr, ln, x, y, small, gfx.BODY_TEXT)
            y += small.get_height()
        y += gap
        labels = {"address": "Address", "port": "Port", "name": "Your name"}
        lw = _label_w(gui, [labels[n] for n in self.order()] + ["Your deck"], body)
        # bug-1567732410072956951: say plainly which deck Join brings (the deck screen's YOUR DECK), with a way back to change it
        draw_text(scr, "Your deck", x, y + rh // 2, body, WHITE, "midleft")
        cw_ = max(gui.button_width("Change deck", "small"), int(130 * L.fs))
        self.button(gui, pygame.Rect(rect.right - 26 - cw_, y, cw_, rh), "Change deck", "change_deck", not busy, fkey="small")
        dw = rect.right - 26 - cw_ - 12 - (x + lw)
        self.deck_line = deck_line(self.entry)
        draw_text(scr, clip_text(self.deck_line, body, dw), x + lw, y + rh // 2, body, RED if self.deck_problem else GOLD,
                  "midleft")
        y += rh + gap
        for name in self.order():
            draw_text(scr, labels[name], x, y + rh // 2, body, WHITE, "midleft")
            fx = x + lw
            fw = rect.right - 26 - fx
            if name == "port":
                fw = min(fw, int(140 * L.fs))
            self.fields[name].draw(gui, pygame.Rect(fx, y, fw, rh), self.focus == name and not busy)
            self.buttons.append((pygame.Rect(fx, y, fw, rh), "field_" + name))
            y += rh + gap
        if not self.by_hand:
            y = self._draw_list(gui, pygame.Rect(x, y, tw, self.rows_shown * (rh + 6) + 12), rh, busy)
            status = self._list_status()
            draw_text(scr, clip_text(status[0], small, tw), x, y + 4, small, status[1])
            y += small.get_height() + gap + 4
        toggle = "Back to the list of games" if self.by_hand else "Connect to an address"
        if self.games.relay is not None or not self.by_hand:
            tw_ = max(gui.button_width(toggle, "small"), int(220 * L.fs))
            self.button(gui, pygame.Rect(x, y, tw_, rh), toggle, "toggle", not busy, fkey="small")
        y += rh + gap
        for ln in note:
            draw_text(scr, ln, x, y, small, DIM)
            y += small.get_height()
        y += gap
        for ln in msg:
            draw_text(scr, ln, x, y, small, self.message[1])
            y += small.get_height()
        by = rect.bottom - 18 - bh
        cw = max(gui.button_width("Cancel"), int(130 * L.fs))
        self.button(gui, pygame.Rect(x, by, cw, bh), "Cancel", "cancel")
        if self.by_hand:
            jw = max(gui.button_width("Join"), gui.button_width("Connecting..."), int(200 * L.fs))
            can = not busy and self.problem() is None
            ok = can                    # round RLY3: with a deck problem too - the game may be a draft (no deck needed);
                                        # a host that isn't drafting says so at once, and the deck's problem is shown
            watching = busy and getattr(self, "watching", False)
            self.button(gui, pygame.Rect(rect.right - 26 - jw, by, jw, bh), "Connecting..." if busy and not watching else "Join",
                        "join", ok, True, ok)
            ww = max(gui.button_width("Watch"), gui.button_width("Connecting..."), int(150 * L.fs))
            self.button(gui, pygame.Rect(rect.right - 26 - jw - 12 - ww, by, ww, bh), "Connecting..." if watching else "Watch",
                        "watch", can)

    def _list_status(self):
        gl = self.games
        if gl.error:
            return gl.error, ORANGE
        if gl.games is None:
            return "Looking for games on the relay...", DIM
        if not gl.games:
            return "No games are waiting right now. Ask your friend to press Host online; the list updates by itself.", DIM
        if len(gl.games) > self.rows_shown:              # round RLY3b: here, not over the last Join button
            return "Games %d-%d of %d: scroll for more. The list updates by itself." % (
                self.scroll + 1, min(len(gl.games), self.scroll + self.rows_shown), len(gl.games)), GOLD
        return "%d game%s on the relay. The list updates by itself." % (len(gl.games), "" if len(gl.games) == 1 else "s"), DIM

    def _draw_list(self, gui, box, rh, busy):
        L, scr = gui.L, gui.screen
        bodyb, small = gui.font("body", True), gui.font("small")
        round_rect(scr, box, gfx.FIELD_BG, 6, 1, gfx.FIELD_EDGE)
        games = list(self.games.games or [])
        self.scroll = max(0, min(self.scroll, max(0, len(games) - self.rows_shown)))
        y = box.y + 6
        bw = max(gui.button_width("Watch", "small"), gui.button_width("Join", "small"), int(110 * L.fs))
        for game in games[self.scroll:self.scroll + self.rows_shown]:
            row = pygame.Rect(box.x + 6, y, box.w - 12, rh)
            label, action, enabled = self._row_label(game)
            text_w = row.w - bw - 24
            name = game.get("name") or "?"
            draw_text(scr, clip_text(name, bodyb, text_w), row.x + 6, row.y + rh // 2, bodyb,
                      GOLD if self.joining == name else WHITE, "midleft")
            nw = min(bodyb.size(name)[0], text_w) + int(12 * L.fs)
            what = game.get("game") or ""
            if game.get("state") == "open" and game.get("free", 0) > 1:
                what += "  -  %d seats free" % game["free"]
            draw_text(scr, clip_text(what, small, max(10, text_w - nw)), row.x + 6 + nw, row.y + rh // 2, small, DIM,
                      "midleft")
            br = pygame.Rect(row.right - bw, row.y + 2, bw, rh - 4)
            if action:
                self.button(gui, br, label, "%s:%s" % (action, game.get("room")), enabled and not busy, action == "join",
                            fkey="small")
            else:
                draw_text(scr, label, br.centerx, br.centery, small, DIM, "center")
            y += rh + 6
        return box.bottom

    # ---- input ----
    def _game(self, room):
        return next((g for g in (self.games.games or []) if g.get("room") == room), None)

    def click(self, gui, pos, button):
        name = self.button_at(pos)
        if name is None:
            return
        if name == "cancel":
            self.cancel()
        elif self.job is not None:
            return
        elif name.startswith("field_"):
            self.focus = name[len("field_"):]
        elif name == "toggle":
            self.by_hand = not self.by_hand
            self.focus = "address" if self.by_hand and forge_net.clean_name(self.fields["name"].text) else "name"
            self.message = None
            if not self.by_hand:
                self.games.refresh_now()
        elif name == "change_deck":                # back to the deck screen, where YOUR DECK is chosen
            self.done = True
        elif name == "join":
            self.join(gui)
        elif name == "watch":
            self.join(gui, watch=True)
        elif ":" in name:
            action, room = name.split(":", 1)
            game = self._game(room)
            if game is not None:
                self.join_listed(gui, game, watch=(action == "watch"))

    def wheel(self, gui, dy):
        if not self.by_hand:
            self.scroll = max(0, self.scroll - (1 if dy > 0 else -1))

    def cancel(self):
        if self.job is not None:
            self.job.cancelled = True              # the worker closes the session if it connects after all
            abort = getattr(self.job.session, "abort", None)
            if callable(abort):
                abort()                            # round RLY3: the host's Let in / No card goes away at once
            self.job = None
            self.joining = None
            self.message = None
            return                                 # the first Esc / Cancel stops joining; the next closes the window
        self.done = True

    def key(self, gui, ev):
        k, mod = ev.key, getattr(ev, "mod", 0)
        if k == pygame.K_ESCAPE:
            self.cancel()
        elif self.job is not None:
            return
        elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.by_hand:
                self.join(gui)
        elif k == pygame.K_TAB:
            order = self.order()
            i = order.index(self.focus) if self.focus in order else 0
            self.focus = order[(i + (-1 if mod & pygame.KMOD_SHIFT else 1)) % len(order)]
        else:
            self.fields[self.focus].key(gui, ev)
            self.message = None


def deck_line(entry, with_format=False):
    """bug-1567732410072956951: the Join dialog's "Your deck" line - the deck's name, then its commander(s) when it has any.
    Round HOST-DECK1: with_format (the Host dialog) adds the format in brackets when it isn't Commander, as the deck screen
    names it - the format a hosted game plays (round MP3a)."""
    if entry is None:
        return "no deck chosen - choose one on the deck screen"
    return _deck_words(getattr(entry, "name", "") or "your chosen deck", getattr(entry, "commanders", None),
                       getattr(entry, "format", None), with_format)


def _deck_words(name, commanders, fmt, with_format):
    fmt = formats.normal(fmt or formats.DEFAULT)
    cmd = [c for c in (commanders or []) if c]
    text = "%s  -  %s" % (name, " + ".join(cmd)) if cmd and formats.has_commander(fmt) else name
    if with_format and fmt != formats.DEFAULT:
        text += "  (%s)" % formats.name(fmt)
    return text


def saved_deck_line(folder, meta):
    """Round HOST-DECK1: the Host dialog's "Your deck" line for a saved game being continued: the deck that game was started
    with (its label, the commanders in its saved host.dck, its format) - not the deck screen's choice."""
    import os
    meta = meta or {}
    name = ((meta.get("labels") or {}).get("mine") or (meta.get("stats_deck") or {}).get("name")
            or "the saved game's deck")
    commanders = []
    try:
        with open(os.path.join(folder, meta.get("mine") or "host.dck"), encoding="utf-8") as f:
            text = f.read()
        commanders = _dck_commanders(text)
    except (OSError, TypeError, ValueError):
        pass
    return _deck_words(name, commanders, meta.get("format"), True) + "  -  from the saved game"


def _dck_commanders(text):
    import re
    names, inside = [], False
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("["):
            inside = line.lower() == "[commander]"
        elif inside and line:
            m = re.match(r"^\d+\s+(.+?)(\|.*)?$", line)
            if m:
                names.append(m.group(1).strip())
    return names


def relay_line(rel, relay):
    """Round MP2d: (text, colour name) for the Host screen's status line when hosting through a relay."""
    status, room, err = rel
    where = "%s:%d" % relay
    if status == "ready":
        return "Connected to the relay at %s - your game is on its list of games." % where, "green"
    if status == "failed":
        return "The relay at %s refused this game: %s." % (where, err or "no reason given"), "red"
    if status == "lost":
        return "Lost the connection to the relay at %s - trying again..." % where, "orange"
    return "Connecting to the relay at %s..." % where, "dim"


def lobby_line(lobby, my_name=""):
    """Round MP2c: the guest's line while it waits for the other players, e.g. "Karl, Sam and you are here - waiting for 1 more
    player." (lobby = the host's {"t":"lobby"} message)."""
    if lobby.get("resuming"):                       # Round MP2b
        return "The host is restoring your saved game. It goes on when everyone is back."
    names = [n for n in (lobby.get("players") or []) if n]
    if my_name in names:
        names = [n for n in names if n != my_name] + ["you"]
    here = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else "you"
    more = max(0, int(lobby.get("wanted") or 0) - int(lobby.get("joined") or 0))
    ai = int(lobby.get("ai") or 0)
    tail = (" (and %d AI player%s)" % (ai, "s" if ai != 1 else "")) if ai else ""
    if more <= 0:
        return "%s are here%s - starting the game." % (here[0].upper() + here[1:], tail)
    return "%s %s here%s - waiting for %d more player%s." % (here[0].upper() + here[1:], "is" if len(names) == 1 else "are",
                                                            tail, more, "s" if more != 1 else "")


# ---- the other table left -----------------------------------------------------------------------------------------
def connection_lost_dialog(who, on_back, peer_left=None, net_lost=None, spectating=False):
    """Never "Forge stopped" for a network drop: say who left, in plain words. who = "host" / "guest" / "player" (a spectator
    hearing that the guest left). Round MP2: a drop is reconnected by itself first; this shows only once that failed (net_lost,
    the guest's own table), the guest's grace period ran out (peer_left "expired"), or someone left on purpose."""
    peer_left = peer_left or {}
    if net_lost:
        title = "Connection lost"
        text = net_lost.get("text") or forge_net.join_message("lost")
        if not spectating:
            text += " The game has ended."
    elif who == "host":
        title = "The host left"
        text = ("%s closed their game." % peer_left.get("name") if peer_left.get("name") else "The host closed their game.") \
            + (" The game has ended." if not spectating else "")
    elif peer_left.get("expired"):
        title = "Your friend didn't come back" if who == "guest" else "A player didn't come back"
        text = ("Their connection dropped and they didn't reconnect within %d seconds, so they lost the game."
                % int(peer_left.get("grace") or 0))
    elif peer_left.get("left"):
        title = "Your friend left" if who == "guest" else "A player left"
        text = "They left the game, so they lost it."
    else:
        title = "Your friend left" if who == "guest" else "A player left"
        text = "Their connection closed, so they lost the game."
    d = dlg.OptionsDialog(title, text, [("Back to the deck screen", on_back, "normal")], "Look at the board")
    return d
