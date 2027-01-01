# SPDX-License-Identifier: GPL-3.0-or-later
"""
version.py - says exactly which copy of the program is running (no pygame here, so it is easy to test).

Four things identify a copy, and they all go into the window title, `--version`, and crash_log.txt:
  VERSION      a number we raise by hand when something worth naming ships. Round 27a: follows the round instead of
               sitting at 0.1.0 forever - 0.<round>.0 for a round's first release, .1/.2/... for a fix on top of it.
  tag          the round's own git tag (e.g. "r27a"), if HEAD is exactly on one - see docs/WORKING_AGREEMENT.md.
  commit       the short id of the newest backup commit (read straight from the .git folder, so Git does not need to be installed)
  code         an 8-character fingerprint of every .py file next to this one. Unlike the commit id it also changes when you have
               edited files that are not backed up yet, and it is the same on every computer for the same code (line endings are
               ignored), so "code 9f8e7d6c" in a crash report tells us precisely what was running.
"""
import hashlib
import json
import os
import re
import sys
import zlib

import paths

VERSION = "0.28.53.19"                # 0.27.0 Round 27 (licensing), 0.27.1 Round 27a (reliability), 0.27.2 Round 27b (a deck per AI, search, fetch fix), 0.27.3 Round 27c (bridge fixes), 0.27.4 Round 27d (bridge self-checks), 0.27.5 Round 27e (window fits the screen), 0.27.6 Round 28b (rule checks, soak bot, coverage report), 0.27.7 Round 28ba (soak you can trust), 0.28.0 Round 28 (a per-user data folder for an installed copy), 0.28.1 Round 28bb (soak night 1 fixes: winning froze the game, attach highlight, bot stalls), 0.28.2 Round 28bc (soak night 2 fixes), 0.28.3 Round 28bd (Cancel during a mana ability killed the game), 0.28.4 Round 28c (nightly run: card-check sweep, mid-game boards), 0.28.5 Round 28d (alpha hardening: crash-report offer, replay key, Forge build, unknown cards, Siege player choice, AI time limit, memory), 0.28.6 Round AD1 (Diablo look: palette, fonts, table backgrounds; built as 0.28.5 on round-ad1, renumbered when brought onto 28d), 0.28.7 Round 28e (the AI loop guard: night 9's endless Grim Monolith loop), 0.28.8 Rounds AD2b/AD2c/AD2 (VS, mulligan and Victory/Defeat screens; readability animations; stone frames, splash, title and main menu), 0.28.9 Round 29a (the bridge exits when the program that started it is gone; soak night 10 fixes), 0.28.10 Round 29b (scenario 7 flake; card-check set-ups for planeswalkers, Auras and the deck's commander), 0.28.11 Round UX1 (the first-game tour of the table), 0.28.12 Round AU1 (dark-fantasy sounds from CC0 recordings, ambience per table, music), 0.28.13 Round BAN1 (format legality on the deck screen; only legal commanders and pairs start), 0.28.14 Round MANA1 (mana symbols from the Mana font), 0.28.15 Round SPDX (licence headers), 0.28.16 Round ALT1 (alternate card art: a printing per card per deck, the Card art picker, your own pictures in my_art), 0.28.17 Round 29 (the Windows installer, the Manticore name; built as 0.28.9 on the round-29 branch, brought onto the queue after ALT1), 0.28.18 Round MP1 (play a friend online: Host / Join, 1v1, one Forge engine on the host), 0.28.19 Round 30 (an installed copy updates itself from GitHub Releases), 0.28.20 Round UI2 (the 200% text gaps; my_art backed up), 0.28.21 Round CHK1 (card checker: double-faced and flavor-name scripts, a creature of mine, three lands of every colour), 0.28.22 Round UI3 (Undo at 200% stacked under End Turn; card checker: a mana value 4+ permanent and creature cards in my graveyard), 0.28.23 Round UI4 (the yes/no window fits its words; partners on the VS screen fanned wide), 0.28.24 Round CHK2 (card checker: an enchanted creature of mine; combat-only targets are a SKIP), 0.28.25 Round OS1 (online soak: two false alarms from its first long run), 0.28.26 Round MP1a (two concede races found by the online soak; the online soak tool's concede and leave runs; built as 0.28.23 alongside UI4, renumbered after OS1), 0.28.27 Round SB1 (the soak bot declines a payment question that keeps coming back; a time-cap game is a warning; built as 0.28.24, renumbered), 0.28.28 Round PUB1 (the public source export works on the project and leaves Karl's notes and paths out; built as 0.28.25, renumbered), 0.28.29 Licences on the chain (patch 6: the pygame DLLs, AvQest, the Grok credit, five Java libraries; Forge's own modules count as the Forge component), 0.28.30 Round MP2a (online: a dropped connection reconnects by itself, heartbeats, leaving ends the game at once; up to four people can watch), 0.28.31 Rounds MP2b, MP2c and MP2d (a hosted online game can be continued another day; online games of three or four: up to three friends, AI players for the empty seats; playing through a relay when the host can't take incoming connections), 0.28.32 Round FMT1 (formats: MTG Arena's 100-card Brawl beside Commander - a format switch on the deck screen, Brawl's deck rules and banned list, 25/30 life and no commander damage in the engine, four Brawl sample decks; built on 1-25, rebuilt on MP2's 27), 0.28.33 Round FB1 (Forge updated from 3a74143 to fb4d809, 2 Oct 2026: Reality Fracture's last 16 cards, Forge's rules and AI fixes; the bridge drops three zone methods Forge removed; a forge_runtime older than forge_bundle is noticed and reinstalled; built on 0.28.30 after patch 25, rebuilt as patch 29 after MP2 and FMT1), 0.28.34 Round FB1b (what FB1's checks found: the host never says a friend dropped after saying they were back; the soak seat declares attackers, and uses Alpha Strike when Forge refuses an attack), 0.28.35 Round 31 title fix (the title and studio pictures shown whole at their own proportions, not cropped to the window), 0.28.36 Round 32 (UI polish from Karl's game of 3 Oct: a Menace tag on creatures with menace; Concede and return to the main menu; the 4-player VS screen keeps its frames inside the window; menus, buttons, the phase bar and the prompt headline in AvQest with plain digits), 0.28.37 Round UI5 (the opponents of a 3-4 player game: a small board gets one row of cards about twice as big, the command zone's title reads CMD and its frame stays in its row at 200% text, the panels' piles and commander damage stay inside them; built as 0.28.34 on patch 28, rebuilt as patch 33 after Round 32), 0.28.38 Round FR1 (Suggest a feature: a second tab in the F8 window - one text message to the same Discord, or to an optional ideas_webhook, and an idea_*.txt copy; F8 on the deck screen opens on it; the cog's button is Bug or idea; built as 0.28.35 on 28 + UI5, rebuilt as patch 34 after UI5's 33), 0.28.39 Patch 35 (the public repository github.com/Eliminate7532/Manticore: update_config.json names it for updates, NOTICES.json source_url points the Licenses window and --release builds at it), 0.28.40 Round ALT2 (MPC Autofill pictures in the Card art picker: a second tab with one card's community renders as thumbnails; only the picked picture is downloaded, its print bleed cut off, and kept per deck as a "# art: <card> = mpc:<id>" line), 0.28.41 Patch 37 (the installer allows Windows 11 on Arm, x64compatible; the soak no longer counts the AI loop guard's hand-on frame as bridge code, so a Forge AI StackOverflowError in a finished game is a warning again), 0.28.42 Patch 38 (the Card art window: a card size, - / + / Ctrl+wheel, remembered; picked MPC Autofill pictures kept in mpc_art/ at 1400 px; the alpha decks: Goreclaw in, the Kinnan list out to tests/fixtures/decks), 0.28.43 Patch 39 (the deck screen never waits for the card-name index: shipped with the installer, saved in the cache, built in the background - the Surface froze 50 s at first start; reports describe the program folder and name an emulated run; no crash-log entry while no release exists), 0.28.44 Patch 40 (card pictures imported into one deck from a .zip or a folder - Proxxied's ZIP Archive export: matched by file name, double-faced backs through Scryfall's card data, kept in deck_art/, written into that deck file only as "# art: <card> = image:<id>" lines; Undo and Remove imported), 0.28.45 Patch 41 (the self-update starts the installer itself - no PowerShell helper - with /CLOSEAPPLICATIONS, /UPDATE and /LOG; the installer reopens Manticore; a visible installer when it can't start silently or the last update didn't finish; the next start says what became of the update in the crash log), 0.28.46 Patch 42 (the deck screen has a Main menu button, top left: back to the title and main menu, as Esc already did, shown only when no game is running and the program came through the title), 0.28.47 Patch 43 (only the meaningful priority stops - Karl, 5-6 Oct: auto-pass on by default and no longer paused by a spell you cannot answer; your own spells resolve without a stop (Ctrl+click keeps priority), your own triggers stop you when you can act, an opponent's trigger or ability only when you hold an answer to it, "always stop" per card; default stops your Main 1 and Main 2 and the opponents' end step; Enter passes until something happens, Shift+Enter the turn, Ctrl full control this turn, Ctrl+Shift on/off, Y always pass), 0.28.48 Patch 44 (stats - Karl, 6 Oct: your record and matchups and when and how your games end: each game written to stats/games.ndjson as it goes, Forge's own result per player sent with game_over (seat, turns, loss reason, the card of an alternate win), which card and player did it worked out from the events; a Stats page on the deck screen (This deck: record, by number of players, by seat, against each deck, on which of your turns you win and lose, how, what beat you; online a separate record; All decks) and two lines on the end-of-game screen; conceded and unfinished games are counted apart, not in W-L), 0.28.49 Patch 45 (the mana-payment race of soak nights 11-12: paying with a source whose cost asks a question - Ashnod's Altar, Phyrexian Altar, Springleaf Drum - Forge showed the payment again and rescanned the board on the GUI thread while its game thread was still paying, and unlocked the payment early, so a second tap ran a second mana ability beside the first; the bridge's own copy of Forge's InputPayMana waits until the ability has finished, and unlocks after an error), 0.28.50 Patch 46 (Java's own crash reports, from soak night 14's game 75: written beside forge_engine.log instead of into forge_runtime/, and moved out of forge_runtime/ at the next start; never copied into an installer (check_dist fails on one) or committed; a bug report carries one without the PC's environment variables; the 'Forge stopped' message names it; the soak's finding says what crashed and where; a report from a soak or test folder describes the program, not the log folder), 0.28.51 Patch 47 (AU1b, after Karl's 7 Oct review of every sound: Undo plays the rewind cue AU1 built but never played; player damage is louder for a bigger hit; two guard tests - every one-shot cue is played by some module, and no frequent cue on the sfx/ui buses carries a stinger-length tail), 0.28.52 Patch 48 (AD3a, Scope B: the table's effects - a trigger's source pulses and a line runs to its stack entry, a spell's energy streams to the stack, a resolved entry flies to its target and a fizzled one is crossed out, arrivals glow by type and throw dust, hits flash and knock the creature with a bigger number for a bigger hit, counters pop their badge, destroyed permanents throw embers and exiled ones drain into the void, embers off the turn banner and VICTORY, ash for DEFEAT), 0.28.53.1 Round UI6 (Cog > Log: Always, Corner or Hidden - Corner opens the log over the lower-right corner while the mouse is there; Cog > Focus: Always, Over card or Hidden - Over card shows a card's big picture over the card the mouse rests on, kept off the action bar, with a right-click pin; the stack and the card slot under it take the room the log and the focus panel give up; built as 0.28.53 beside patches 49 and 50, named 0.28.53.1 by Karl on 8 Oct - which is NEWER than the 0.28.53 that patches 49 and 50 were built as, so renumber them above it at integration), 0.28.53.2 Round UNDO1 (Undo goes back as far as the start of your turn - Karl, 8 Oct: an exact rebuild, picked from a list of this turn's moments: a second engine replays the journal with the same seed up to that moment, the board is checked against the one recorded there, and only then does it take over; the journal records the moments and the clicks the bridge dropped, so the rebuild sends each click as soon as its question is asked; against AI opponents only - online Undo still takes back only a mana tap), 0.28.53.3 Round PRI1 (Speed in Cog > GAME, Karl's fast/slow: Slow = the stops from before patch 43 for my seat - my Main 1, attackers, Main 2 and end step, each opponent's upkeep, attackers and end step, anything on the stack - nothing passed for me, auto-pass off; Fast = patch 43; switchable mid-game, kept by Resume, Undo's rebuild and online seats; payment unchanged in both; version reserved by Karl 9 Oct), 0.28.53.4 Round CON1 (60-card Standard, phase 1 of Karl's RPG plan of 9 Oct: a third Format button on the deck screen; Standard's deck rules - 60 or more, four of a card across deck and sideboard, a 15-card sideboard - and banned list; Forge plays it as its own Constructed game, no commander and no command zone, 20 life, the first mulligan free only with more than two players; a deck's most-copied card stands in for a commander; two sample decks; --format standard in the soak; proposed by Claude, Karl assigns), 0.28.53.5 Patch 49 rebuilt (AU2, Scope B: the sounds Karl picked on the candidates page, 7 Oct - magic for spells, horns and drums for turns, the potion for life, crows for a loss; arrivals by creature / artifact / enchantment, lands by type, destruction by type (cue_types.py); the deck screen, settings and credits get their own music, Cold Silence joins the playlist, Lament of the War on a big attack; four new rooms; the 17 Keeps byte for byte; sounds/SOUND_BIBLE.md; built as 0.28.53 on 7235410, rebuilt unchanged on CON1 in Lane A, 10 Oct), 0.28.53.6 Lane A's Undo-bar fix (Undo no longer comes and goes with the window's width: at 100% text it is always on the action bar, and a wider window never loses an Undo a narrower one shows - the hint line under the headline gives way first; UI6's finding of 8 Oct; proposed by Claude, Karl assigns), 0.28.53.7 Round JDG1 (Judge?! v0: J or the Judge?! button shows a card's Oracle text, every face, and its official rulings newest first - Scryfall's copy of Wizards' rulings, kept 30 days in cache/rulings so they show offline too - and for a stack item where it sits, who put it there and its targets; only official text, no LLM; built in Lane A, 10 Oct, from the spec of 8 Oct; proposed by Claude, Karl assigns), 0.28.53.8 Round UI7 (Card size, built like Text size: Cog > DISPLAY > Cards and Ctrl with + / -, 100% to 200%, remembered; a battlefield whose cards fit in one row shows them up to that much bigger, a fuller board keeps today's two rows; the hand and the command zone are not changed yet - the spec contradicts itself there, the choices are Karl's; built in Lane A, 10 Oct; proposed by Claude, Karl assigns), 0.28.53.9 Rounds CD1 + CD2 (the cube draft on the main menu - Karl, 9 Oct: Draft a Commander cube, Commander Cube (cm) by default or any Cube Cobra link, against three AI drafters, two cards a pick, kept after every pick; the four pools built into 60-card Commander Draft decks, saved to My decks and played in one 4-player Commander game; rebuilt on main 49a4822 - Karl, 10 Oct: the cube draft becomes 0.28.53.9), with what main gained after 0.28.53.8: THINK1 (the still-thinking line), LAST1 (the last good state, offered after 180 s of a stalled opponent) and LAST1b (its first live run: no save before the first phase or after a knock-out, no Restore that can't work), PAR1 (desks and the board - tooling) and TFIX2 (tests), 0.28.53.10 Release (Karl, 12 Oct: "CD3 + other finished rounds" - Round CD3: eight stock cubes built into Draft, Commander Cube and seven classic cubes from Cube Cobra with credit, the classic draft - three packs of 15, one card a pick, 40-card decks, 20 life, 1v1 against the AI drafter you pick - and Turbo Cube's emblem in the bridge; CON2: a third Standard sample deck; LAST1c: a restore Forge refuses says so, saves keep The Monarch, The Initiative and the City's Blessing; AWAY1: Ctrl+0, Undo at 150% gives way only for more words, the soak bot's stale attack plan; DROP1: the soak's dropped clicks by cause; RPG2-RPG6: the RPG mode's data, logic and map engine, no screen yet; the bridge jar rebuilt from CD3 and LAST1c), 0.28.53.11 Release (Karl, 18 Oct: "generate an appropriate version number and push" - everything merged since 0.28.53.10: BNR1 (the turn banner about 600 ms), CDFIX1 (a resumed draft game knows it is a draft), LG2 (the AI loop guard counts a repeat only while the AI's board isn't shrinking; bridge jar rebuilt), HAND1 + HAND2 (Arena-style hand cards; the command zone follows Card size), CD4a + CD4 (fewer short AI decks in Commander Draft; build your drafted deck by hand; Play again and Edit deck after a draft game), ANS1 (Play again after every offline game), RPG7-RPG9 (Adventure on the main menu: the RPG's first playable loop and an easier first map), EMB1 + EMB2 (Turbo Cube's emblem chip; pod panels' badges and names stay clear), CTR1 (counters by Forge's own names), RMV1 (Mana Vault's payment says "Cancel = don't pay"), and tooling: QT1, COV1, HUGE1, HK1, RM1, FLK1, the 18 Oct test fixes), 0.28.53.12 Release (merged on main 23 Oct 2026 - Karl: "Push/merge all" - the release candidate of 21 Oct with the night's rounds: AIT2 (the AI's pump-all and regeneration maths keep what doesn't change while it thinks), UI8 (Card size in the card-picking windows; a deck-list scroll bar you can drag), OUT1 (a friend who concedes in an online game of 3-4 no longer freezes it), SB4 (the soak bot says No to a yes/no question that keeps coming back) and FB2 (Forge fb4d809 -> 9a6f776, Forge's own Undo and replay recording off; the RPG data rebuilt from 9a6f776 and re-balanced); the bridge jar rebuilt once from all of them; built as the release candidate of 2026-10-21, Claude (Opus 5.5): AI2 + AI2b + AI2c (the AI answers the biggest threat by Forge's own combo and Game Changer lists, and never counters a counter aimed at a threat; bridge jar rebuilt), BLK1 (the table says which attacker a creature that must block can block; the jar again, one break of saves with AI2), SB2 + SB3 (the soak bot plays its lands and gets a forced blocker onto the right attacker), BKP2 (the backup also pushes unmerged round-* branches), RM2 (ROADMAP lines closed)), 0.28.53.13 Release (Karl, 31 Oct 2026: "lets finish what is in-progress now, merge all and push update" - merge pack 27 Oct (NET-RESUME: an online game continued from its save no longer freezes, a click on a departed player's card is dropped; the online soak's resume check; AI-ATTACK: the AI's attack planner works out board-only answers once, same choices, and an attack declaration stops at 30 s on huge pod boards; TOKENS: identical attacking/blocking tokens share a stack at the table; HAND-IDX: the Surface's hand IndexError; RPG-TAP: the Adventure by pen, tap to walk and tap to act; CHOOSE-FREEZE: a 35,291-name choose list draws only its visible rows), MP3A (online play in Brawl, Standard, Commander Draft and Draft; online protocol 3) and CD5 (drafting a Commander cube together online); the bridge jar rebuilt once from all of them), 0.28.53.14 Release (Karl, 2 Nov 2026: "Passed all tests. Attribute an appropriate version number. Merge and push to testers." - claude/rly2: RLY2 (hosting online goes through the relay by default, its address filled in from relay_config.json), NAME1 (the game asks for your name instead of calling every player Karl), ATK1 (attacking one of several opponents: a creature clicked before a player waits for its player), ROOM1 (Room cards upright in the focus panel), GOLD1 (Adventure gold in yellow on its own line), PLOT1 (a plotted card can be cast from exile on a later turn; bridge jar rebuilt) and SELL1 (Adventure shops: drag to scroll, any card you own can be sold, copies a deck used come out of it), 0.28.53.15 Release candidate (Karl, 3 Nov 2026: "Start B now"): ENG-BRAWL, ENG-FELIDAR, ENG-SOAKATTACK (the three engine bugs), PROG1-3 (Adventure XP, levels, perks, rewards, chests), RPG-SOAK1, the bug fixes of 2-3 Nov (art picker, cog Quit, creatures sacrificed for mana last, outskirts shop stalls, the Sell list), the Google probe and RM3; bridge jar rebuilt, 0.28.53.16 Release candidate (Karl, 4 Nov 2026: "After the 8 h soak (with the gold and XP picks)"): PROG4 (Adventure gear and relics), PROG5 (first win of the day, the bounty board, trade-up, the town gauntlet), PROG-TUNE (soak tools), SPAR1 (the sparring yard), REL1/REL1B (tools/release.py), ENG-SCUTE (the Doubling Season LKI chain), PERF2 (Pauses, default Short), ARM1 (MANTICORE_JAVA); Karl's picks: option A gold with GOLD1 losses, XP x2; rebuilt 8 Nov as claude/rc-0.28.53.16b - Karl, 7 Nov: "Fold them in first" - with STARTER1/1B/1C (stronger 60-card Adventure starting decks, K 4, never Moat, foes at handicap 11, the starting-deck screen) and five bug fixes: the mulligan words follow the bridge's free-first rule, online tables draw your own printings, the Join dialog's Your deck row, SurveilGuard (the AI keeps no surveil card it can't pay life for); bridge jar rebuilt once), 0.28.53.17 Release candidate (Karl, 8 Nov 2026: "Queue it now"): the Adventure shop's Singles as a card gallery and its long messages drawn whole (SHOPMSG1/2), the three right-side panels fold and remember their sizes (panels-live), an opponent's spell stops you in a pod only when you can answer it, optional-cost questions ("pay 2 life?") name their card and Space/Enter don't answer them, RESUME1/2 (a concede is journalled; lost guests skipped; game over resent on rejoin), RELAYPW1 (soak tooling); bridge jar rebuilt once; added 12 Nov (Karl: "goes into 0.28.53.17 before I release it"): ARCH1 (an Archidekt text export whose lines end in a label, "^Don't Have,#f47373^", imports - the [Commander{top}] tag before the label is found and the labels leave the card names; Python only), 0.28.53.18 Release candidate (Karl, 12 Nov 2026: "build all, send to workers"; 12 Nov 22:21: "Go with option 2"): the test suite never posts to Discord or touches backup_status.json (TESTLEAK1), the focus card shows current and starting power/toughness and every keyword and the board's keyword chips never cover P/T (FOCUS-PT1, CHIPS-PT1), Random for your own deck (RANDOM-MINE), Rename a deck (RENAME1), the Host dialog's deck (HOST-DECK1), token faces and art (TOKENS-ART1), the Commander deck editor (EDIT1, EDIT2), Sealed (SEALED1), the report copy job reads threads and replies (INTAKE2), Forge updated to a2643644 for Star Trek (FB3: 457 of 457 new cards; flat Monte Carlo AI off); added 30 Dec 2026: Forge updated to 0d5b72f9 (FB4), a long commander name no longer hides the commander damage, online games go through the free relay (64.181.210.14:36900); bridge jar rebuilt), 0.28.53.19 Release candidate (Karl, 31 Dec 2026: "yes prepare for simplified online play"; RLY3b: no invite codes or passwords, the relay's list of games, the host lets each person in; game protocol 4)
APP_NAME = "Manticore"             # Round 29 (decision D1): was "Commander Sim"
BASE_DIR = paths.program_dir()            # Round 29: the program folder - for a frozen build, _MEIPASS (a .py's own __file__ is not reliable there)
BUILD_INFO_NAME = "build_info.json"

_HEX40 = re.compile(r"^[0-9a-f]{40}$")


def _read(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _git_dirs(folder=BASE_DIR):
    """(this copy's own git folder, the shared one). Both are folder/.git in a normal copy. Round PAR1: in a desk (a git
    worktree, tools/desk.py) .git is a FILE - "gitdir: ../../.git/worktrees/<name>" - and the folder it names holds this
    copy's HEAD, while its "commondir" file names the shared folder that holds the branches, tags and objects."""
    git = os.path.join(folder, ".git")
    if os.path.isfile(git):
        line = (_read(git) or "").strip()
        if line.startswith("gitdir:"):
            own = os.path.normpath(os.path.join(folder, line[len("gitdir:"):].strip()))
            common = (_read(os.path.join(own, "commondir")) or "").strip()
            return own, (os.path.normpath(os.path.join(own, common)) if common else own)
    return git, git


def _head_sha(folder=BASE_DIR):
    """Full 40-character commit id HEAD points to, or None (no backup made yet, or Git files not readable)."""
    own, git = _git_dirs(folder)
    head = _read(os.path.join(own, "HEAD"))
    if head is None:
        return None
    head = head.strip()
    if _HEX40.match(head):                                  # detached HEAD: the file holds the id itself
        return head
    if not head.startswith("ref:"):
        return None
    ref = head[4:].strip()
    sha = (_read(os.path.join(git, *ref.split("/"))) or "").strip()
    if not _HEX40.match(sha):                               # refs get packed into one file by 'git gc'
        for line in (_read(os.path.join(git, "packed-refs")) or "").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == ref and _HEX40.match(parts[0]):
                sha = parts[0]
                break
    return sha if _HEX40.match(sha) else None


def build_info_path(folder=BASE_DIR):
    return os.path.join(folder, BUILD_INFO_NAME)


def _has_py_files(folder):
    try:
        return any(n.lower().endswith(".py") for n in os.listdir(folder))
    except OSError:
        return False


def uses_build_info(folder=BASE_DIR):
    """Round 29: True for a copy made by the installer build - frozen, or a build_info.json with no .py files beside it. Such a
    copy has no .git folder and no source to fingerprint (the hash of nothing is da39a3ee, which would make every friend's bug
    report look identical), so it reports what the build recorded instead."""
    if getattr(sys, "frozen", False):
        return True
    return os.path.isfile(build_info_path(folder)) and not _has_py_files(folder)


def build_info(folder=BASE_DIR):
    """The dict the build wrote into build_info.json ({version, commit, tag, code, built_at, forge, bridge_stamp}), or None."""
    try:
        with open(build_info_path(folder), "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _info_text(folder, key):
    value = (build_info(folder) or {}).get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def commit(folder=BASE_DIR):
    """Short id of the commit the folder is on, or None (no backup made yet, or Git files not readable). An installed build
    reports the commit it was built from (build_info.json)."""
    if uses_build_info(folder):
        found = _info_text(folder, "commit")
        return found[:7] if found else None
    sha = _head_sha(folder)
    return sha[:7] if sha else None


def _loose_object(folder, sha):
    """(kind, body) of a loose git object (not yet packed by 'git gc'), or (None, None) if it isn't one."""
    path = os.path.join(_git_dirs(folder)[1], "objects", sha[:2], sha[2:])
    try:
        with open(path, "rb") as f:
            raw = f.read()
        data = zlib.decompress(raw)
    except (OSError, zlib.error):
        return None, None
    header, _sep, body = data.partition(b"\x00")
    kind = header.split(b" ", 1)[0].decode("ascii", "replace")
    return kind, body


def tag(folder=BASE_DIR):
    """The tag name (e.g. 'r27a') pointing straight at HEAD's commit, or None. Round notes are tagged after Karl's
    Windows test run passes (docs/WORKING_AGREEMENT.md); most of the time HEAD is a few commits past the last tag,
    and this correctly returns None then - it only reports an EXACT match, deliberately not the nearest tag behind
    HEAD (that would claim a round's release for commits it doesn't cover)."""
    if uses_build_info(folder):
        return _info_text(folder, "tag")
    head_sha = _head_sha(folder)
    if not head_sha:
        return None
    git_dir = _git_dirs(folder)[1]
    tags_dir = os.path.join(git_dir, "refs", "tags")
    try:
        names = sorted(os.listdir(tags_dir))
    except OSError:
        names = []
    for name in names:
        ref_sha = (_read(os.path.join(tags_dir, name)) or "").strip()
        if not _HEX40.match(ref_sha):
            continue
        if ref_sha == head_sha:
            return name
        kind, body = _loose_object(folder, ref_sha)                # an annotated tag points AT a commit, not IS one
        if kind == "tag":
            for line in body.split(b"\n"):
                if line.startswith(b"object ") and line[7:].decode("ascii", "replace") == head_sha:
                    return name
    peeled_for = None
    for line in (_read(os.path.join(git_dir, "packed-refs")) or "").splitlines():
        if line.startswith("^"):
            if peeled_for and line[1:].strip() == head_sha:
                return peeled_for
            peeled_for = None
            continue
        parts = line.split()
        peeled_for = None
        if len(parts) == 2 and parts[1].startswith("refs/tags/"):
            if parts[0] == head_sha:
                return parts[1][len("refs/tags/"):]
            peeled_for = parts[1][len("refs/tags/"):]
    return None


def code_fingerprint(folder=BASE_DIR):
    """8 hex characters that change whenever any .py file in the folder changes. An installed build has no .py files: it reports
    the fingerprint of the SOURCE folder it was built from (build_info.json), so it matches Karl's checkout of the same commit;
    with no such file it says "unknown", never the empty-hash code."""
    if uses_build_info(folder):
        return _info_text(folder, "code") or "unknown"
    h = hashlib.sha1()
    try:
        names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".py"))
    except OSError:
        return "unknown"
    if not names:
        return "unknown"
    for name in names:
        try:
            with open(os.path.join(folder, name), "rb") as f:
                data = f.read().replace(b"\r\n", b"\n")     # Windows and Linux copies of the same code must match
        except OSError:
            continue
        h.update(name.encode("utf-8") + b"\0" + data + b"\0")
    return h.hexdigest()[:8]


def describe(folder=BASE_DIR):
    """'Manticore 0.27.1 | commit a1b2c3d | code 9f8e7d6c', or with ' | tag r27a' inserted when HEAD is exactly
    on a round's tag (most of the time it isn't - see tag()). An installed build (Round 29) ends with
    ' | installed build 2026-10-02' (the day it was built; 'unknown' if build_info.json is missing)."""
    c = commit(folder)
    t = tag(folder)
    tag_part = f" | tag {t}" if t else ""
    built_part = ""
    if uses_build_info(folder):
        built_at = _info_text(folder, "built_at")
        built_part = f" | installed build {built_at[:10] if built_at else 'unknown'}"
    return f"{APP_NAME} {VERSION} | commit {c or 'none yet'}{tag_part} | code {code_fingerprint(folder)}{built_part}"


_FORGE_LINE = re.compile(r"^Forge\s+(\S+).*?commit\s+([0-9a-f]{7,40})", re.I)


def forge_build(runtime=None):
    """Round 28d (F1): which Forge this copy runs, from forge_runtime/VERSION.txt (written by setup_forge.py), as
    'Forge 2.0.15-SNAPSHOT | commit 3a74143', or None when it can't be read. A bug report must say which Forge it came from:
    new Forge builds change behaviour (ROADMAP Phase F). FORGE_RUNTIME points elsewhere, as for forge_client."""
    runtime = runtime or os.environ.get("FORGE_RUNTIME") or paths.runtime_dir()
    first = ((_read(os.path.join(runtime, "VERSION.txt")) or "").strip().splitlines() or [""])[0]
    m = _FORGE_LINE.match(first)
    if m:
        return f"Forge {m.group(1)} | commit {m.group(2)[:7]}"
    return first[:80] or None


def short(folder=BASE_DIR):
    """For the window title: '0.27.1 - code 9f8e7d6c'"""
    return f"{VERSION} - code {code_fingerprint(folder)}"
