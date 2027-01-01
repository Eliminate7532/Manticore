# SPDX-License-Identifier: GPL-3.0-or-later
"""
forge_net.py - Round MP1: the parts of online play that need no window: the host's certificate, the encrypted connection, the
relay's list of games (round RLY3), and the plain-words messages for everything that can go wrong.

How a 1v1 online game works (claude/SONNET_SPEC_MP1_2026-09-25.md, Karl's choices of 2026-09-25):
  * The host's PC runs the one Forge engine (java_bridge NetHost) with two human seats. The host's table talks to it as in an
    ordinary game; the friend's table connects to it directly over the internet.
  * Every connection is TLS 1.3 with the host's own self-signed certificate. There's no certificate authority: the friend's
    table checks the certificate's SHA-256 fingerprint BEFORE sending anything.
  * Nothing here talks to a third-party "what is my IP" site: the host's internet address comes from the router (UPnP), or
    the host types it.
Round RLY3 (Karl, 2 Nov 2026: "remove invite codes and passwords entirely"; "I approve each person"): there are no invite
codes and no game passwords. A game hosted through the relay is on the relay's list (list_games, game_listing): the friend
picks it there, and the fingerprint comes with it. A direct game (relay unticked) is joined by typing the host's address and
port (the fingerprint is then remembered from the first game with that address). Either way the host's own table lets each
person in, or not (NetHost's join_request / admit).
Round MP2 (protocol 2): the host's welcome carries a rejoin token, so a guest whose connection drops can come back
(rejoin_line) within the host's grace period; heartbeats ({"t":"hb"} / {"c":"hb"}) notice a dead link; and up to four
people can watch a game (watch_line) with every hidden card face down. The token is a secret: it is never written to a log,
a recording or a report.
"""
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import time

DEFAULT_PORT = 36800                 # Forge's own network play uses 36743; stay clear of it
DEFAULT_RELAY_PORT = 36900           # round MP2d: relay/manticore_relay.py's default
RELAY_CONFIG = "relay_config.json"   # round RLY2: next to the program, {"relay": "address:port"} - the relay hosting uses by default
PROTOCOL_V = 4                       # round MP2: rejoin, watch, heartbeats, leave (NetHost.PROTOCOL_V)
#                                      round MP3a: 3 - the game's format and house rules in the welcome
#                                      round RLY3: 4 - no password: the host's table lets each person in
DECK_MAX_BYTES = 200 * 1024          # the host refuses bigger decks (NetHost.DECK_MAX)
REPLY_MAX_BYTES = 64 * 1024          # the host's answer to the hello is one short line
CONNECT_SECONDS = 10
WELCOME_SECONDS = 15
APPROVE_EXTRA = 10                   # round RLY3: wait this much past the host's own limit for its answer (NetHost approveSeconds)
NAME_MAX = 24
SILENCE_SECONDS = 30                 # round MP2: the host sends a heartbeat every 5 s; this long without a line = a dead link
RECONNECT_EXTRA = 5                  # round MP2: keep trying a little past the host's grace period (clocks, a slow handshake)
RECONNECT_WAITS = (1, 2, 3, 5)       # round MP2: seconds between reconnect attempts (the last one repeats)

JOIN_MESSAGES = {
    "refused_connection": "Nobody is hosting at that address and port. Check both, and that your friend pressed Host.",
    "no_answer": "No answer from that address. Your friend's router port may not be open: they should check the status "
                 "line on their Host screen.",
    "fingerprint": "That isn't the PC this game expected (its certificate is different). If your friend reinstalled the game, "
                   "pick their game from the list again.",
    # round RLY3: the host's table decides who comes in
    "declined": "{text} said no.",
    "host_no_answer": "{text} didn't answer in time. Ask them to look at their screen, then try again.",
    "busy": "Several people are asking to join that game right now. Try again in a moment.",
    "full": "That game already has two players.",
    "deck": "The host could not use your deck: {text}",
    "needs_deck": "That game isn't a draft: choose your deck first, then join again.",     # round RLY3
    "version": "Your friend's copy of the game is too different from yours to play together ({text}). Update both.",
    "tls": "The encrypted connection could not be set up ({text}).",
    "closed": "Your friend's game closed the connection before the game started.",
    "rejoin": "Your friend's game doesn't know this seat any more.",
    "gone": "That game has ended.",
    "not_started": "{text}",
    "watch_full": "{text}",
    "lost": "The connection to your friend's game was lost and could not be made again in time.",
    # round MP2d: through a relay
    "relay_no_room": "That game isn't on the relay any more (it may have started or closed).",
    "relay_no_answer": "The relay found your friend's game, but their game didn't answer. Try again in a moment.",
    "relay_busy": "Too many people are joining your friend's game at once. Try again in a moment.",
    "relay_version": "The relay is a different version from this game ({text}).",
    "relay_refused": "The relay turned the connection away ({text}).",
    "unknown": "Could not join: {text}",
    # round CD5: drafting together
    "draft_full": "{text}",
}

UPNP_LINES = {
    "waiting": ("Asking your router to open port {port}...", "dim"),
    "ok": ("Router port opened automatically.", "green"),
    "refused": ("Your router refused to open port {port}: open it by hand (README: Playing a friend online, part B).",
                "orange"),
    "no_router": ("Open port {port} on your router (README: Playing a friend online, part B). No router answered the "
                  "automatic request.", "orange"),
    "cgnat": ("Your internet provider blocks incoming connections (CGNAT), so a direct connection can't work from here. "
              "Use Tailscale (README: part C).", "red"),
    "no_network": ("This PC has no network connection.", "red"),
    "error": ("Couldn't ask the router to open the port: open it by hand (README: part B).", "orange"),
    "off": ("Automatic port opening is off: make sure port {port} is open on your router (README: part B).", "dim"),
}


NOT_REACHABLE_V4 = ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
                    "192.168.0.0/16")


class NetRefused(Exception):
    """The host turned us away (or never answered). `reason` is a JOIN_MESSAGES key; str() is the plain-words message."""

    def __init__(self, reason, text=""):
        self.reason, self.text = reason, text or ""
        super().__init__(join_message(reason, text))


def join_message(reason, text=""):
    template = JOIN_MESSAGES.get(reason) or JOIN_MESSAGES["unknown"]
    return template.format(text=(text or reason or "").strip()[:300])


def upnp_line(result, port):
    """(text, colour name) for the Host screen's status line. result = the bridge's {"t":"upnp"} message, "waiting" or "off"."""
    if result in ("waiting", "off"):
        key = result
    elif result.get("ok"):
        key = "ok"
    else:
        key = result.get("reason") if result.get("reason") in UPNP_LINES else "error"
    text, colour = UPNP_LINES[key]
    return text.format(port=port), colour


# ---- names, addresses -----------------------------------------------------------------------------------------------
def clean_name(text):
    """A player name as the host will show it: no control characters, at most NAME_MAX characters."""
    s = "".join(" " if ch.isspace() else ch for ch in (text or ""))
    s = "".join(ch for ch in s if ch.isprintable() and ch not in "<>")
    s = " ".join(s.split())[:NAME_MAX].strip()
    return s


_HOST_LABEL = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")


def validate_address(text):
    """None when `text` is something to connect to (an IPv4/IPv6 address or a host name such as my-pc.tailnet.ts.net),
    else a short message saying what's wrong."""
    s = (text or "").strip()
    if not s:
        return "Type your friend's address."
    if any(ch.isspace() for ch in s):
        return "An address has no spaces in it."
    if "://" in s or "/" in s:
        return "Just the address, without http:// or slashes."
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    try:
        ipaddress.ip_address(s)
        return None
    except ValueError:
        pass
    if re.fullmatch(r"[0-9.]+", s):
        return "That isn't a complete address (four numbers, like 203.0.113.7)."
    labels = s.rstrip(".").split(".")
    if len(s) > 253 or not all(_HOST_LABEL.match(lb) for lb in labels):
        return "That doesn't look like an address."
    return None


def validate_port(text):
    """(port, None) or (None, message)."""
    try:
        p = int(str(text).strip())
    except (TypeError, ValueError):
        return None, "The port is a number, like %d." % DEFAULT_PORT
    if not 1024 <= p <= 65535:
        return None, "Use a port between 1024 and 65535."
    return p, None


def parse_relay(text):
    """Round RLY2: (address, port) of a relay written "address" or "address:port" (port 36900 when left out), or a short message
    saying what's wrong."""
    text = (text or "").strip()
    if not text:
        return "Type the relay's address (address:port)."
    addr, _sep, port_text = text.rpartition(":")
    if not addr or (text.count(":") > 1 and not text.startswith("[")):       # no port, or a bare IPv6 address
        addr, port_text = text, str(DEFAULT_RELAY_PORT)
    if addr.startswith("[") and addr.endswith("]"):
        addr = addr[1:-1]
    why = validate_address(addr)
    if why:
        return why
    port, why = validate_port(port_text)
    return why if why else (addr, port)


def default_relay(folder=None):
    """Round RLY2: "address:port" of the relay this copy hosts through unless the player chooses otherwise, or "" when none is
    set up. MANTICORE_RELAY wins when it is set (even empty: tests run without a default relay); else relay_config.json in the
    program folder. A missing, unreadable or broken file means no default relay - hosting then works as before (direct)."""
    if folder is None and "MANTICORE_RELAY" in os.environ:
        text = os.environ.get("MANTICORE_RELAY") or ""
    else:
        if folder is None:
            import paths                                                    # no pygame; paths knows an installed copy's folder
            folder = paths.program_dir()
        try:
            with open(os.path.join(folder, RELAY_CONFIG), "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            return ""
        text = str(cfg.get("relay") or "") if isinstance(cfg, dict) else ""
    target = parse_relay(text)
    if isinstance(target, str):
        return ""
    addr, port = target
    return ("[%s]:%d" if ":" in addr else "%s:%d") % (addr, port)


def behind_another_nat(ip):
    """True for an address nobody on the internet can connect to: carrier-grade NAT (100.64.0.0/10), the private ranges,
    link-local, loopback. A router reporting one of these as its own internet address sits behind another NAT (CGNAT)."""
    try:
        a = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False
    if a.version != 4:
        return a.is_loopback or a.is_link_local or a.is_unspecified or a in ipaddress.ip_network("fc00::/7")
    # Named ranges only, the same as Upnp.java: ipaddress's is_private also calls the documentation ranges (203.0.113.0/24 ...)
    # private, and those stand in for real addresses in the tests and the README.
    return any(a in ipaddress.ip_network(n) for n in NOT_REACHABLE_V4)


def tailscale_address():
    """This PC's Tailscale address (100.x.y.z) when the Tailscale program is installed and signed in, else None. Only used
    to fill in the address for the CGNAT fallback (README part C); nothing is sent anywhere."""
    exe = shutil.which("tailscale")
    if not exe and os.name == "nt":
        guess = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe")
        exe = guess if os.path.isfile(guess) else None
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=3,
                             creationflags=0x08000000 if os.name == "nt" else 0).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.split():
        if line.startswith("100."):
            return line.strip()
    return None


# ---- round RLY3: the relay's list of games ----------------------------------------------------------------------------
LIST_MESSAGES = {
    "unreachable": "Can't reach the relay ({text}). Check your internet connection.",
    "old_relay": "This relay can't list games yet (it is an older version). Ask whoever runs it to update it.",
    "bad": "The relay sent something this game doesn't understand ({text}).",
}


def list_games(relay_address, relay_port, timeout=CONNECT_SECONDS):
    """The games the relay lists, newest first (relay clean_listing's fields plus "room" and "age"). NetRefused-free: raises
    ListError with `reason` one of LIST_MESSAGES' keys and a plain message as str()."""
    import relay_agent
    try:
        games = relay_agent.list_games(relay_address, relay_port, timeout)
    except relay_agent.ListError as e:
        raise ListError(e.reason, e.text) from None
    out = []
    for g in games:
        fp, room = g.get("fp"), g.get("room")
        if not (isinstance(fp, str) and re.fullmatch(r"[0-9a-f]{64}", fp)
                and isinstance(room, str) and re.fullmatch(r"[A-Za-z0-9_-]{6,40}", room)):
            continue
        out.append(g)
    return out


class ListError(Exception):
    def __init__(self, reason, text=""):
        self.reason, self.text = reason, text or ""
        super().__init__(LIST_MESSAGES.get(reason, LIST_MESSAGES["bad"]).format(text=(text or reason)[:200]))


def game_words(fmt, players, ai=0, draft=False, rules=()):
    """One line about a hosted game for the relay's list: "Commander - 2 players", "Brawl - 4 players (1 AI)",
    "Commander Draft - up to 4 players". Never the host's address."""
    import formats
    name = formats.name(formats.normal(fmt)) if fmt else formats.name(formats.DEFAULT)
    if draft:
        text = ("%s - up to %d players" if "draft" in name.lower() else "Draft: %s - up to %d players") % (name, players)
    else:
        text = "%s - %d players" % (name, players) + (" (%d AI)" % ai if ai else "")
    if rules:
        try:
            import house_rules
            text += " - " + ", ".join(house_rules.RULES[r].name if r in house_rules.RULES else r for r in rules)
        except Exception:
            text += " - house rules"
    return text[:60]


def game_listing(name, fingerprint_hex, code, fmt=None, rules=(), draft=False, players=2, ai=0, free=1, playing=False,
                 watchers=0):
    """Round RLY3: what the relay's list shows about a hosted game (relay clean_listing keeps exactly these)."""
    import formats
    return {"name": clean_name(name) or "Host", "game": game_words(fmt, players, ai, draft, rules),
            "fmt": formats.normal(fmt) if fmt else formats.DEFAULT, "rules": list(rules or ())[:4], "draft": bool(draft),
            "state": "playing" if playing else "open", "free": max(0, min(7, int(free))),
            "watch": bool(playing and not draft and watchers < 4), "fp": fingerprint_hex, "code": (code or "")[:16],
            "proto": PROTOCOL_V}


def joinable(game, my_code=None):
    """Round RLY3: (can join, can watch, why not) for one game of the list, as this copy sees it."""
    if game.get("proto") != PROTOCOL_V:
        return False, False, "a different version of the game"
    if game.get("state") == "open":
        return (game.get("free", 0) > 0), False, ("" if game.get("free", 0) > 0 else "full")
    return False, bool(game.get("watch")), ("" if game.get("watch") else "playing")


# ---- the host's certificate --------------------------------------------------------------------------------------------
class HostCert:
    def __init__(self, path, store_pass, fingerprint):
        self.path, self.store_pass, self.fingerprint = path, store_pass, fingerprint

    def __repr__(self):                                    # never print the keystore password
        return "HostCert(%r, fingerprint=%s...)" % (self.path, self.fingerprint[:12])


class CertError(Exception):
    pass


def fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def keytool_for(java):
    """keytool next to this java (it ships with the java.base module, so a jlinked runtime has it too)."""
    if not java:
        return None
    exe = os.path.join(os.path.dirname(java), "keytool.exe" if os.name == "nt" else "keytool")
    return exe if os.path.isfile(exe) else shutil.which("keytool")


def ensure_host_cert(folder, java):
    """The host's certificate: made once per install (an EC P-256 key, 10 years) and kept in <folder>/net/, so the fingerprint
    a friend's table remembers still identifies this PC. Its keystore password is random and kept beside it: it protects nothing
    a person types, it only satisfies the PKCS12 format. Returns a HostCert; raises CertError with a plain message."""
    net = os.path.join(folder, "net")
    p12, pass_file, der_file = (os.path.join(net, n) for n in ("host.p12", "host_pass.txt", "host_cert.der"))
    if os.path.isfile(p12) and os.path.isfile(pass_file) and os.path.isfile(der_file):
        try:
            with open(pass_file, "r", encoding="utf-8") as f:
                store_pass = f.read().strip()
            with open(der_file, "rb") as f:
                der = f.read()
            if store_pass and der:
                return HostCert(p12, store_pass, fingerprint(der))
        except OSError:
            pass
    keytool = keytool_for(java)
    if not keytool:
        raise CertError("keytool was not found next to Java, so the encrypted connection can't be set up.")
    os.makedirs(net, exist_ok=True)
    for p in (p12, der_file):
        try:
            os.remove(p)
        except OSError:
            pass
    store_pass = secrets.token_urlsafe(18)
    flags = 0x08000000 if os.name == "nt" else 0
    env = dict(os.environ)
    env.pop("JAVA_TOOL_OPTIONS", None)
    base = [keytool, "-noprompt", "-alias", "manticore", "-keystore", p12, "-storetype", "PKCS12", "-storepass", store_pass]
    attempts = (["-keyalg", "EC", "-groupname", "secp256r1", "-sigalg", "SHA256withECDSA"],
                ["-keyalg", "RSA", "-keysize", "3072", "-sigalg", "SHA256withRSA"])    # if a trimmed Java lacks EC
    err = ""
    for alg in attempts:
        r = subprocess.run(base + ["-genkeypair", "-keypass", store_pass, "-validity", "3650", "-dname", "CN=Manticore host"]
                           + alg, capture_output=True, text=True, timeout=60, creationflags=flags, env=env)
        if r.returncode == 0:
            break
        err = (r.stderr or r.stdout or "").strip()[-300:]
        try:
            os.remove(p12)
        except OSError:
            pass
    else:
        raise CertError("Could not make the host's certificate: " + err)
    r = subprocess.run(base + ["-exportcert", "-file", der_file], capture_output=True, text=True, timeout=60,
                       creationflags=flags, env=env)
    if r.returncode != 0:
        raise CertError("Could not read the host's certificate: " + (r.stderr or r.stdout or "").strip()[-300:])
    with open(pass_file, "w", encoding="utf-8") as f:
        f.write(store_pass)
    with open(der_file, "rb") as f:
        der = f.read()
    return HostCert(p12, store_pass, fingerprint(der))


# ---- the guest's side of the connection --------------------------------------------------------------------------------
def client_context():
    """TLS 1.3 only, no certificate authority: the certificate is checked by its fingerprint instead (connect_tls)."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    return ctx


def relay_join(raw, room, timeout=CONNECT_SECONDS):
    """Round MP2d: ask the relay for the host's room on a plain TCP socket; when it answers "paired", the socket is a pipe to the
    host's engine and TLS starts on it as on a direct connection. NetRefused("relay_...") otherwise."""
    import relay_agent
    raw.settimeout(timeout)
    try:
        relay_agent.send_line(raw, {"c": "join", "v": relay_agent.RELAY_V, "room": room})
        reply = relay_agent.read_line(raw)
    except socket.timeout:
        raise NetRefused("no_answer") from None
    except OSError as e:
        raise NetRefused("unknown", str(e)) from None
    if reply is None:
        raise NetRefused("closed")
    if reply.get("t") == "refused":
        reason = str(reply.get("reason") or "")
        key = "relay_" + reason
        raise NetRefused(key if key in JOIN_MESSAGES else "relay_refused", reason)
    if reply.get("t") != "paired":
        raise NetRefused("relay_refused", "an answer this game doesn't understand")


def connect_tls(address, port, expected_fp=None, timeout=CONNECT_SECONDS, room=None):
    """A TLS socket to the host. With expected_fp, the host's certificate must have exactly that SHA-256 fingerprint, or the
    connection is closed before a single byte of ours is sent (NetRefused("fingerprint")). Raises NetRefused for the other
    connection problems too, so the Join screen can show a plain message. Round MP2d: with `room`, (address, port) is a relay
    and the TLS connection runs through it (relay_join) - the relay only passes the encrypted bytes on.
    Round NETLOG1: when the calling thread has a net_log attempt active, each step (resolve, connect, relay, tls,
    fingerprint) goes into the connection log with its time and the exact error text, before it becomes a NetRefused."""
    import net_log
    log = net_log.current()

    def note(name, ok, t, detail="", error=None):
        if log is not None:
            log.step(name, ok, (time.monotonic() - t) * 1000, detail, error)

    t = time.monotonic()
    if log is not None:
        try:
            found = net_log.resolve(address, port)
            note("resolve", True, t, "%r -> %s" % (address, ", ".join("%s (%s)" % f for f in found) or "nothing"))
        except (OSError, UnicodeError) as e:
            note("resolve", False, t, "%r" % (address,), e)
    t = time.monotonic()
    try:
        raw = socket.create_connection((address, int(port)), timeout=timeout)
    except ConnectionRefusedError as e:
        note("connect", False, t, "to port %s: refused (nothing listening, or a firewall said no)" % port, e)
        raise NetRefused("refused_connection") from None
    except socket.timeout as e:
        note("connect", False, t, "to port %s: no answer within %s s" % (port, timeout), e)
        raise NetRefused("no_answer") from None
    except socket.gaierror as e:
        note("connect", False, t, "the address could not be found", e)
        raise NetRefused("unknown", "the address %s could not be found" % address) from None
    except OSError as e:
        note("connect", False, t, "to port %s" % port, e)
        if getattr(e, "errno", None) in (101, 113, 10051, 10065):          # network / host unreachable
            raise NetRefused("no_answer") from None
        raise NetRefused("unknown", str(e)) from None
    try:
        peer, local = raw.getpeername(), raw.getsockname()
        note("connect", True, t, "%s:%s from %s:%s" % (peer[0], peer[1], local[0], local[1]))
    except OSError:
        note("connect", True, t)
    if room:
        t = time.monotonic()
        try:
            relay_join(raw, room, timeout)
        except NetRefused as e:
            note("relay", False, t, "the relay did not pair us with the host's room", "%s (%s)" % (e.reason, e.text or e))
            raw.close()
            raise
        note("relay", True, t, "paired with the host's room")
    t = time.monotonic()
    try:
        raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock = client_context().wrap_socket(raw, server_hostname=None, do_handshake_on_connect=False)
        sock.settimeout(timeout)
        sock.do_handshake()
    except socket.timeout as e:
        note("tls", False, t, "connected, but the encrypted handshake got no answer within %s s" % timeout, e)
        raw.close()
        raise NetRefused("no_answer") from None
    except (ssl.SSLError, OSError) as e:
        note("tls", False, t, "", e)
        raw.close()
        raise NetRefused("tls", str(e)) from None
    try:
        note("tls", True, t, "%s %s" % (sock.version(), (sock.cipher() or ("",))[0]))
    except (AttributeError, ValueError):
        note("tls", True, t)
    if expected_fp is not None:
        got = fingerprint(sock.getpeercert(binary_form=True) or b"")
        # round NETLOG1b (review G2): the expected one may come from the relay's list (round RLY3; it was the invite code), an
        # earlier game with this address (a join typed by hand) or this game's first connection (a reconnect) - the attempt says which
        source = getattr(log, "fingerprint_from", None) or "the relay's list"
        if got != expected_fp.lower():
            note("fingerprint", False, time.monotonic(), "the host's certificate is %s..., %s says %s..."
                 % (got[:16], source, expected_fp.lower()[:16]))
            close_socket(sock)
            raise NetRefused("fingerprint")
        note("fingerprint", True, time.monotonic(), "matches %s (%s...)" % (source, got[:16]))
    elif log is not None:
        note("fingerprint", None, time.monotonic(), "not checked (no fingerprint known for this address)")
    return sock


def close_socket(sock):
    """shutdown first: close() alone leaves the connection open while makefile() objects are still alive (found in the spike)."""
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def hello_line(name, code, deck_name, dck_text, fmt=None):
    """Round MP3a: `fmt` is the deck's format, for the connection log only - NetHost reads the format from the .dck text."""
    deck = {"name": deck_name or "Deck", "dck": dck_text or ""}
    if fmt:
        deck["format"] = fmt
    # round CD5: "drafts" says this copy can join a draft (a host that is drafting takes this hello as a draft join, without
    # the deck - a copy from before online drafts is told to update instead of waiting for ever)
    return json.dumps({"c": "hello", "v": PROTOCOL_V, "name": clean_name(name) or "Guest",
                       "code": code or "", "deck": deck, "drafts": True}) + "\n"


def draft_hello_line(name, code):
    """Round CD5: joining a friend's draft - a hello with no deck (the deck is drafted, and sent at the end, checked by the host)."""
    return json.dumps({"c": "hello", "v": PROTOCOL_V, "name": clean_name(name) or "Guest",
                       "code": code or "", "draft": True}) + "\n"


def rejoin_line(token):
    """Round MP2: the guest's table coming back after its connection dropped (the token from the host's welcome)."""
    return json.dumps({"c": "rejoin", "v": PROTOCOL_V, "token": token or ""}) + "\n"


def watch_line(name, code=""):
    """Round MP2: someone who wants to watch the game (no deck, no seat)."""
    return json.dumps({"c": "watch", "v": PROTOCOL_V, "name": clean_name(name) or "Spectator",
                       "code": code or ""}) + "\n"


def reconnect_wait(attempt):
    """Seconds to wait before reconnect attempt number `attempt` (1, 2, ...)."""
    return RECONNECT_WAITS[min(max(attempt, 1), len(RECONNECT_WAITS)) - 1]
