# SPDX-License-Identifier: GPL-3.0-or-later
"""
sealed_screens.py - Round SEALED1: the Sealed window (Karl, 12 Nov 2026 22:10 CST: "build: More formats: Two-Headed Giant and
Sealed"). Opened from the Draft window's "Sealed" button (Draft on the main menu, then Sealed at its top right). The cube draft's
window (draft_screens.DraftFlow) does the decks and the building; this one adds what Sealed has instead of picks:
  setup   the packs' source: one of the 16 sets whose packs the Adventure has (newest first), or a stock cube (packs of 15 dealt
          from it). "Open the packs" opens six for you and six for each of the three AI players (sealed.py; draft_pod.new_sealed);
          the pool is saved at once, so a closed program keeps it (Sealed offers "Continue it" next time).
  open    your six packs, one at a time, rares first (a short reveal); Next pack (Enter), or Skip to the decks.
  decks   every player's best 40-card deck (draft_deck.build_classic); click an AI's deck to play it, or "Play all three" - a
          gauntlet: one game against each AI in turn (the end of each game offers the next). One opponent you pick is the default.
  build   your deck by hand (CD4's builder, classic: any colours, basic lands free, "40 / 40", Auto-build, Suggest lands).
"Save the decks" writes the four 40-card Draft decks to My decks ("# sealed: <source>") and chooses yours and your opponent's on the
deck screen: Start plays the game (20 life, best of one).
"""
import threading

import pygame

import crashlog
import cube_source as cs
import draft_pod as dp
import draft_screens as dscr
import gfx
import house_rules
import sealed as sl
from draft_screens import card_picture, grid
from gfx import DIM, GOLD, GREEN, ORANGE, RED, WHITE, clip_text, draw_text, round_rect, wrap_text

TITLE = "Sealed"
INTRO = ("You and three AI players each open six booster packs and build a 40-card deck from what you opened, plus free basic "
         "lands. Then you play a game (20 life) against the AI you choose - or all three, one after another.")
STEPS = ("1. Open: choose a set or a stock cube, then Open the packs. Your six packs are shown one at a time, rares first.",
         "2. Decks: a 40-card deck is built from each pool, yours too. Edit my deck builds yours by hand (Auto-build, Suggest "
         "lands).",
         "3. Play: click an AI's deck to play it, or Play all three for a gauntlet. All four decks are saved to My decks (Draft "
         "decks, tagged DRAFT).",
         "The pool is saved as soon as it is opened: Save and leave (Esc) any time, and Sealed continues it.")
DEFAULT_SOURCE = ("set", sl.SET_ORDER[0])          # Foundations: the newest set with packs
LEAVE_SAID = "Your sealed pool is saved: Draft on the main menu, then Sealed, continues it."
CHOSEN_SAID = "Your sealed decks are saved and chosen: yours, and {ai}'s as your opponent. Press Start to play (20 life)."
GAUNTLET_SAID = ("Your sealed decks are saved. The gauntlet: AI 1 first - press Start; each game's end offers the next AI "
                 "(Next opponent).")


class SealedFlow(dscr.DraftFlow):
    """The Sealed window. root, lookup, cube_folder: as DraftFlow's (tests give a folder for the pods and a stand-in for Forge's card
    scripts)."""
    MODE = "sealed"

    def __init__(self, gui, from_title=False, root=None, lookup=None, cube_folder=None):
        import forge_dialogs as dlg
        dlg.Dialog.__init__(self)
        self.from_title, self.root, self.lookup, self.cube_folder = from_title, root, lookup, cube_folder
        self.runtime = getattr(getattr(gui, "launcher", None), "runtime", None)
        self.stage = "setup"
        self.message = None
        self.pod = None
        self.builder = None
        self.by_hand = False
        self.edit = None
        self.build_scroll = self.build_max_scroll = 0
        self.choosing = False
        self.btiles, self.tiles, self.selected = [], [], []
        self.hover = None
        self.review_seat, self.scroll, self.max_scroll = 0, 0, 0
        self.decks = self.problems = None
        self.opponent = 1
        self.gauntlet = False
        self.reveal = 0                                       # the pack of yours shown on the open stage
        self.job = None                                       # a stock cube's CubeJob (its list and the Forge check)
        self.opening = None                                   # the thread opening the packs
        self.open_error = None
        self.loaded_ref = None
        try:
            self.resume = dp.unfinished(root, kind="sealed")
        except Exception as e:
            crashlog.note(f"Sealed: the unfinished sealed pool couldn't be read: {type(e).__name__}: {e}")
            self.resume = None
        remembered = getattr(gui, "sealed_source", None)
        kind, key = DEFAULT_SOURCE
        if isinstance(remembered, dict) and sl.find_source(remembered.get("kind"), remembered.get("key")) is not None:
            kind, key = remembered["kind"], remembered["key"]
        self.choose(gui, kind, key, sound=False)

    # ---- setup ---------------------------------------------------------------------------------------------------------------
    def source(self):
        return sl.find_source(*self.chosen)

    def choose(self, gui, kind, key, sound=True):
        self.chosen = (kind, key)
        self.message, self.open_error = None, None
        self.job = None
        if kind == "cube":
            self.job = dscr.CubeJob(key, self.runtime, self.lookup, False, self.cube_folder)
            self.loaded_ref = key
        if sound:
            gui.play_cue("ui.click")

    def ready(self):
        if self.resume is not None or self.opening is not None:
            return False
        src = self.source()
        if src is None:
            return False
        if src.kind == "cube":
            j = self.job
            return bool(j and j.done and not j.error and j.playable >= sl.SEATS * sl.PACKS * sl.CUBE_PACK_SIZE)
        return True

    def open_packs(self, gui, wait=False):
        """Open the packs (on a thread: a cube's ~500 card scripts were read by its CubeJob; a set's ~360 scripts here)."""
        if not self.ready():
            gui.play_cue("ui.error")
            return False
        src = self.source()
        cube, check = (self.job.cube, self.job.check) if src.kind == "cube" else (None, None)
        lookup = self.lookup or cs.forge_script_lookup(self.runtime)
        self.open_error = None

        def run():
            try:
                self.pod = dp.Pod.new_sealed(src, root=self.root, lookup=lookup, cube=cube, check=check)
            except (sl.SealedError, OSError) as e:
                self.open_error = f"The packs couldn't be opened: {e}"
            except Exception as e:
                self.open_error = f"The packs couldn't be opened ({type(e).__name__}: {e})."
                crashlog.note(f"Sealed: opening {src.kind} {src.key!r} failed: {type(e).__name__}: {e}")

        self.opening = threading.Thread(target=run, name="sealed-open", daemon=True)
        self.opening.start()
        gui.sealed_source = {"kind": src.kind, "key": src.key}
        if hasattr(gui, "save_settings"):
            gui.save_settings()
        if wait:
            self.opening.join()
            self.poll(gui)
        return True

    def poll(self, gui):
        """Called each frame: the opening finished -> the open stage (or the error)."""
        t = self.opening
        if t is None or t.is_alive():
            return
        self.opening = None
        if self.open_error:
            self.message = (self.open_error, RED)
            gui.play_cue("ui.error")
            return
        gui.play_cue("deck.shuffle")
        self.to_open(gui, 0)

    def continue_draft(self, gui):
        self.pod, self.resume = self.resume, None
        if self.pod.source and self.pod.source.get("kind") == "set":
            sl.note_rarities(self.pod.source.get("key"))
        gui.play_cue("ui.click")
        self.to_open(gui, 0)

    def discard_resume(self, gui):
        try:
            self.resume.discard()
        except OSError as e:
            self.message = (f"The saved sealed pool couldn't be changed: {e}", RED)
            return
        self.resume = None
        gui.play_cue("ui.click")

    # ---- the open stage ------------------------------------------------------------------------------------------------------
    def to_open(self, gui, k):
        self.stage, self.reveal, self.hover = "open", max(0, min(sl.PACKS - 1, k)), None
        self.message = None
        self.prefetch(gui)

    def to_review(self):                                      # the decks stage's way back (and Esc there): your packs again
        self.stage, self.hover, self.message = "open", None, None
        self.reveal = sl.PACKS - 1

    def decks_back(self):
        return ("Back to my packs", "to_review")

    def my_pack(self, k=None):
        packs = self.pod.draft.opened(0)
        k = self.reveal if k is None else k
        return sl.reveal_order(self.pod.cards, packs[k]) if 0 <= k < len(packs) else []

    def prefetch(self, gui):
        art = getattr(gui, "art", None)
        if art is not None and self.pod is not None:
            try:
                art.add_names({self.pod.cards[i].name for i in self.my_pack()})
            except Exception:
                pass

    def next_pack(self, gui):
        if self.reveal + 1 < sl.PACKS:
            self.reveal += 1
            gui.play_cue("card.draw")
            self.prefetch(gui)
        else:
            self.to_decks(gui)

    # ---- the decks -----------------------------------------------------------------------------------------------------------
    def decks_heading(self):
        src = (self.pod.source or {}).get("kind")
        rating = ("Manticore's own rating of each card (rarity, removal, creatures)" if src == "set"
                  else "Cube Cobra's ratings")
        return ("The decks - choose the AI you play",
                f"Each is the best 40-card deck its pool makes: one or two colours, their best cards by {rating}, the pool's "
                "lands, then basic lands to 40. Click an AI's deck to play it, or Play all three.")

    def is_versus(self, seat):
        return seat > 0 and (self.gauntlet or seat == self.opponent)

    def decks_top_right(self, gui, rect):
        """"Play all three" (the gauntlet) at the top right - gold while chosen."""
        label = "Play all three"
        w = gui.button_width(label, "small")
        x = rect.right - self.pad - w
        self.button(gui, pygame.Rect(x, rect.y + self.pad, w, self.bh), label, "gauntlet",
                    bool(self.decks) and self.decks[0] is not None, self.gauntlet, fkey="small")
        return x

    def save_label(self):
        return "Save the decks and play AI 1 first" if self.gauntlet else super().save_label()

    def save_decks(self, gui):
        """Write the four decks, then choose yours and your opponent's (AI 1 for the gauntlet, which forge_table remembers)."""
        if not self.decks or self.decks[0] is None:
            gui.play_cue("ui.error")
            return False
        library, _samples, base = getattr(gui, "deck_dirs", (None, None, None))
        try:
            entries = self.pod.save_decks(self.decks, library, base, by_hand=(0,) if self.by_hand else ())
        except OSError as e:
            self.message = (f"The decks couldn't be saved: {e}", RED)
            gui.play_cue("ui.error")
            return False
        try:
            import legality as lg
            lg.ensure_card_data({n for e in entries if e for n in list(e.deck or [])})
        except Exception:
            pass
        menu = getattr(gui, "menu", None)
        if menu is None and hasattr(gui, "open_menu"):
            gui.open_menu()
            menu = gui.menu
        elif menu is not None:
            menu.refresh()
        opp = 1 if self.gauntlet else self.opponent
        gui.sealed_gauntlet = ({"mine": entries[0].path, "opps": [e.path for e in entries[1:]],
                                "names": [self.pod.seat_name(s) for s in range(1, len(entries))]} if self.gauntlet else None)
        if menu is not None:
            ai = entries[opp] if 0 < opp < len(entries) else None
            menu.choose_draft(entries[0].id, [ai.id] if ai is not None else [], fmt=self.pod.format)
            menu.say(GAUNTLET_SAID if self.gauntlet else CHOSEN_SAID.format(ai=self.pod.seat_name(opp)), GREEN)
        gui.play_cue("ui.menu_select")
        self.done = True
        return True

    def leave(self, gui):
        if self.pod is not None and self.pod.stage not in ("saved", "discarded"):
            self.pod.save()
            gui.say(LEAVE_SAID, DIM, 6.0)
        self.done = True
        if self.from_title and hasattr(gui, "open_title"):
            gui.open_title()

    # ---- input -----------------------------------------------------------------------------------------------------------------
    def press(self, gui, name):
        if name.startswith("src_"):
            kind, _, key = name[4:].partition(":")
            if self.resume is None and self.opening is None:
                self.choose(gui, kind, key)
        elif name == "start":
            self.open_packs(gui)
        elif name == "next_pack":
            self.next_pack(gui)
        elif name == "prev_pack":
            if self.reveal > 0:
                self.reveal -= 1
                gui.play_cue("ui.click")
        elif name == "skip":
            self.to_decks(gui)
        elif name == "gauntlet":
            self.gauntlet = not self.gauntlet
            gui.play_cue("ui.click")
        elif name.startswith("versus_"):
            self.gauntlet = False
            super().press(gui, name)
        else:
            super().press(gui, name)

    def key(self, gui, ev):
        k = ev.key
        enter = k in (pygame.K_RETURN, pygame.K_KP_ENTER)
        if self.stage == "setup":
            if k == pygame.K_ESCAPE:
                self.leave(gui)
            elif enter:
                if self.resume is not None:
                    self.continue_draft(gui)
                else:
                    self.open_packs(gui)
            return
        if self.stage == "open":
            if k == pygame.K_ESCAPE:
                self.leave(gui)
            elif enter or k == pygame.K_RIGHT:
                self.next_pack(gui)
            elif k == pygame.K_LEFT and self.reveal > 0:
                self.reveal -= 1
            return
        super().key(gui, ev)

    def click(self, gui, pos, button):
        if self.stage == "open":
            name = self.button_at(pos)
            if name:
                self.press(gui, name)
            return
        super().click(gui, pos, button)

    # ---- drawing ---------------------------------------------------------------------------------------------------------------
    def draw(self, gui):
        self.poll(gui)
        if self.stage == "setup":
            L = gui.L
            rect = self.panel(gui, L.W - 40, L.H - 40, real=True)
            self.tiles = []
            fs = L.fs
            self.pad = int(16 * fs)
            self.bh = int(max(36, 42 * fs))
            self.draw_setup(gui, rect)
        elif self.stage == "open":
            L = gui.L
            rect = self.panel(gui, L.W - 40, L.H - 40, real=True)
            self.tiles = []
            self.pad = int(16 * L.fs)
            self.bh = int(max(36, 42 * L.fs))
            self.draw_open(gui, rect)
        else:
            super().draw(gui)

    def source_rows(self, gui, items, x0, wrap_w):
        """[(rect, item)] for a row of source buttons wrapped to wrap_w, from (x0, 0)."""
        gap, bh = int(8 * gui.L.fs), self.bh
        out, x, y = [], x0, 0
        for it in items:
            w = gui.button_width(it.label, "small")
            if x + w > x0 + wrap_w and x > x0:
                x, y = x0, y + bh + gap
            out.append((pygame.Rect(x, y, w, bh), it))
            x += w + gap
        return out

    def status_lines(self):
        src = self.source()
        if src is None:
            return [("Choose a set or a stock cube.", DIM)]
        if self.opening is not None:
            return [("Opening the packs...", DIM)]
        if src.kind == "set":
            out = [(f"{src.name} ({src.key}): six packs each from Forge's own booster recipe for the set (the Adventure's packs: "
                    f"200 opened with Forge, 24 different ones drawn for this pool).", GREEN)]
            return out
        j = self.job
        if j is None or not j.done:
            return [(f"Loading the cube '{src.name}' and checking which of its cards this Forge can play...", DIM)]
        if j.error:
            return [(j.error, RED)]
        need = sl.SEATS * sl.PACKS * sl.CUBE_PACK_SIZE
        out = [(f"{j.cube.name} by {j.cube.owner}: {len(j.check.playable)} cards this Forge can play, dealt as packs of "
                f"{sl.CUBE_PACK_SIZE}.", GREEN)]
        for line in house_rules.describe(getattr(j.cube, "rules", ())):
            out.append((f"House rule - {line} Every player starts with this emblem.", ORANGE))
        if j.playable < need:
            out.append((f"Too small for sealed: 4 players x {sl.PACKS} packs x {sl.CUBE_PACK_SIZE} cards needs {need} cards, "
                        f"and this cube has {j.playable} that this Forge can play.", RED))
        return out

    def draw_setup(self, gui, rect):
        scr, fs, pad = gui.screen, gui.L.fs, self.pad
        body, small, smallb = gui.font("body"), gui.font("small"), gui.font("small", True)
        y = self.header(gui, rect, TITLE, right=self.draw_mode_switch(gui, rect))
        wrap_w = min(rect.w - 2 * pad, int(1200 * fs))
        foot_top = rect.bottom - pad - self.bh
        room = foot_top - int(8 * fs)
        bh = self.bh
        sets = self.source_rows(gui, sl.set_sources(), rect.x + pad, wrap_w)
        cubes = self.source_rows(gui, sl.cube_sources(), rect.x + pad, wrap_w)
        rows_h = sum((max(r.bottom for r, _ in rows) + int(8 * fs) + smallb.get_height() + 4) for rows in (sets, cubes) if rows)
        status = [(ln, colour) for text, colour in self.status_lines() for ln in wrap_text(text, small, wrap_w)[:3]]
        need = rows_h + len(status) * (small.get_height() + 1) + int(8 * fs)
        if self.resume is not None:
            need += smallb.get_height() + small.get_height() + bh + int(34 * fs)
        intro = wrap_text(INTRO, body, wrap_w)[:4]
        intro_h = len(intro) * (body.get_height() + 2) + int(8 * fs)
        if y + intro_h + need <= room:
            for ln in intro:
                draw_text(scr, ln, rect.x + pad, y, body, WHITE)
                y += body.get_height() + 2
            y += int(8 * fs)
        on = self.resume is None and self.opening is None
        kind, key = self.chosen
        for title, rows in (("Sets", sets), ("Stock cubes", cubes)):
            if not rows:
                continue
            draw_text(scr, title, rect.x + pad, y, smallb, GOLD)
            y += smallb.get_height() + 4
            for r, it in rows:
                self.button(gui, r.move(0, y), it.label, f"src_{it.kind}:{it.key}", on,
                            it.kind == kind and it.key.lower() == key.lower(), fkey="small")
            y += max(r.bottom for r, _ in rows) + int(8 * fs)
        for ln, colour in status:
            if y + small.get_height() > room:
                break
            draw_text(scr, ln, rect.x + pad, y, small, colour)
            y += small.get_height() + 1
        if self.resume is not None:
            y += int(8 * fs)
            box_h = smallb.get_height() + small.get_height() + bh + int(26 * fs)
            box = pygame.Rect(rect.x + pad, min(y, foot_top - box_h - int(8 * fs)), wrap_w, box_h)
            round_rect(scr, box, gfx.ROW_BG, 10, 2, GOLD)
            draw_text(scr, "Your sealed pool isn't finished", box.x + int(12 * fs), box.y + int(8 * fs), smallb, GOLD)
            import time
            when = time.strftime("%d %b %H:%M", time.localtime(self.resume.created or 0)).lstrip("0")
            draw_text(scr, clip_text(f"{self.resume.progress_text()} (opened {when})", small, box.w - int(24 * fs)),
                      box.x + int(12 * fs), box.y + int(10 * fs) + smallb.get_height(), small, WHITE)
            by = box.bottom - bh - int(8 * fs)
            cw = gui.button_width("Continue it")
            self.button(gui, pygame.Rect(box.x + int(12 * fs), by, cw, bh), "Continue it", "continue", True, True)
            self.button(gui, pygame.Rect(box.x + int(22 * fs) + cw, by, gui.button_width("Discard it"), bh), "Discard it",
                        "discard", True)
            y = box.bottom
        y += int(12 * fs)
        if y + smallb.get_height() + small.get_height() + 3 < room:
            draw_text(scr, "How it goes", rect.x + pad, y, smallb, GOLD)
            y += smallb.get_height() + 3
            for step in STEPS:
                for ln in wrap_text(step, small, wrap_w)[:2]:
                    if y + small.get_height() > room:
                        break
                    draw_text(scr, ln, rect.x + pad, y, small, WHITE)
                    y += small.get_height() + 1
                y += 3
        top = self.footer(gui, rect, [("Back", "back", True, False)],
                          [("Open the packs", "start", self.ready(), self.resume is None)])
        self.draw_message(gui, rect.x + pad + gui.button_width("Back") + int(16 * fs), top + (bh - smallb.get_height()) // 2,
                          rect.w - 2 * pad - gui.button_width("Back") - gui.button_width("Open the packs") - int(40 * fs))

    def draw_open(self, gui, rect):
        scr, fs, pad = gui.screen, gui.L.fs, self.pad
        pod = self.pod
        smallb, tiny = gui.font("small", True), gui.font("tiny", True)
        pack = self.my_pack()
        seen = sum(len(p) for p in pod.draft.opened(0)[:self.reveal + 1])
        total = len(pod.pool(0))
        y = self.header(gui, rect, f"{pod.cube.get('name') or pod.cube.get('id')} - pack {self.reveal + 1} of {sl.PACKS}",
                        f"Rares first. {seen} of your {total} cards seen. The three AI players opened their own six packs.")
        foot = rect.bottom - pad - self.bh - int(10 * fs)
        side_w = max(int(200 * fs), min(int(rect.w * dscr.SIDE_SHARE), int(520 * fs)))
        area = pygame.Rect(rect.x + pad, y, rect.w - 3 * pad - side_w, foot - y)
        side = pygame.Rect(area.right + pad, y, side_w, foot - y)
        label_h = tiny.get_height() + 4
        rects = grid(len(pack), area, int(8 * fs), label_h, int(dscr.MAX_CARD_W * fs))
        self.hover = None
        for r, card in zip(rects, pack):
            if r.collidepoint(gui.mouse):
                self.hover = card
        for r, card in zip(rects, pack):
            c = pod.cards[card]
            scr.blit(card_picture(gui, c, r.w, r.h), r)
            if card == self.hover:
                pygame.draw.rect(scr, gfx.HOVER_EDGE, r.inflate(4, 4), 2, border_radius=max(3, int(r.w * 0.05)) + 2)
            rar = sl.rarity_of(c)
            word = {"M": "Mythic", "R": "Rare", "U": "Uncommon"}.get(rar) if (pod.source or {}).get("kind") == "set" else None
            if word:
                draw_text(scr, clip_text(word, tiny, r.w + 8), r.centerx, r.bottom + 2, tiny,
                          GOLD if rar in "MR" else gfx.VS_TEXT, "midtop")
            self.tiles.append((pygame.Rect(r), card))
        self.selected = []
        self.draw_side(gui, side, picks=False)
        last = self.reveal + 1 >= sl.PACKS
        right = [("Build the decks" if last else "Next pack", "next_pack", True, True)]
        if not last:
            right.append(("Skip to the decks", "skip", True, False))
        left = [("Save and leave", "leave", True, False)]
        if self.reveal > 0:
            left.append(("Back", "prev_pack", True, False))
        top = self.footer(gui, rect, left, right)
        if self.message:
            self.draw_message(gui, rect.x + pad, top - smallb.get_height() - 6, rect.w - 2 * pad)
