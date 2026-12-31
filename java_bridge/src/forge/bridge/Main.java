package forge.bridge;

import com.google.gson.JsonObject;

import forge.gui.GuiBase;
import forge.deck.Deck;
import forge.deck.io.DeckSerializer;
import forge.game.GameType;
import forge.game.GameView;
import forge.game.phase.PhaseType;
import forge.game.card.CardView;
import forge.game.player.PlayerView;
import forge.game.player.RegisteredPlayer;
import forge.gamemodes.match.HostedMatch;
import forge.gamemodes.match.YieldController;
import forge.gamemodes.match.YieldUpdate;
import forge.interfaces.IGameController;
import forge.localinstance.properties.ForgePreferences.FPref;
import forge.model.FModel;
import forge.player.AutoYieldStore;
import forge.player.GamePlayerUtil;
import forge.player.LobbyPlayerHuman;
import forge.util.MyRandom;

import java.io.File;
import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.PrintStream;
import java.util.ArrayList;
import java.util.List;

/**
 * Starts a Commander game between one human seat (driven over stdin/stdout by the Python client)
 * and any number of Forge AI opponents.
 *
 *   java -cp forge.jar:bridge.jar forge.bridge.Main --deck my.dck --opponent opp.dck [--opponent ...] [--seed N] [--name Karl]
 */
public class Main {
    static boolean dev = false;                          // --dev: tests and the card check may set up boards; a normal game never does
    /** Round MP1: two people share this engine (NetHost). Per-player settings then go on each player's own controller, never
     *  into Forge's global preferences, which both seats would read. */
    static boolean online = false;
    static HostedMatch match;
    /**
     * Round 28d: seconds an AI may think about one spell before Forge gives up on it (Forge's MATCH_AI_TIMEOUT, default 5).
     * At the timeout AiController asks its "Game AI Eval" thread to stop, but the thread only checks between spells, and the
     * last resort, Thread.stop(), throws on Java 20+ - so the thread keeps running beside the game thread, both rebuilding the
     * same cards' static abilities. Soak night 4 (game 3): the game thread died of that race (NoSuchElementException in
     * Card.updateStaticAbilities); night 6 (game 113): four timeouts in a row on a 114-card board and a 5-minute AI stall. A
     * longer limit means far fewer abandoned threads; the cost is a rare slow AI decision taking longer instead of being cut.
     */
    static final int AI_TIMEOUT_SECONDS = 20;
    static int aiTimeout = AI_TIMEOUT_SECONDS;
    // Round FB2 (Forge 9a6f776): Forge's own undo (#12226, UndoManager) records the whole game before every human priority
    // prompt in its default mode "Free". The bridge starts it "Off" unless --forge-undo says otherwise, so a prompt costs what it
    // did at fb4d809. Off means Forge's Undo button does nothing (Forge's old mana-only undo is gone in 9a6f776); the table's own
    // Undo (round UNDO1) still works. Values: off | single | free (Forge's "Single step" and "Free").
    // Round FB3 (Forge a2643644): Forge's AI now has a flat Monte Carlo picker (FlatMonteCarloPicker, AI profile property
    // FLAT_MC_ENABLED, true in every profile Forge ships). It plays a decision out as many times as fit in a time budget
    // (FLAT_MC_DECISION_BUDGET_MS, 450 ms in Default.ai), so what the AI picks depends on how fast the computer is that moment:
    // the same seed and the same clicks no longer give the same game, and Resume, Undo's rebuild (round UNDO1), a bug report's
    // replay and a continued online game all play a game back that way. Measured 13 Nov: the live bug-report replay test
    // differed 4 runs in 4 with it on and matched 3 in 3 with it off. The bridge starts it off unless --flat-mc on.
    static boolean flatMc = false;
    static String forgeUndo = "off";
    static final java.util.Map<String, String> FORGE_UNDO = java.util.Map.of(
            "off", forge.localinstance.properties.ForgeConstants.UNDO_MODE_OFF,
            "single", forge.localinstance.properties.ForgeConstants.UNDO_MODE_SINGLE,
            "free", forge.localinstance.properties.ForgeConstants.UNDO_MODE_FREE);
    /**
     * Round FMT1: the game's format. Commander (the default, and the only one online) or Brawl: MTG Arena's 100-card Brawl,
     * which Forge plays as its Brawl variant (RegisteredPlayer.forVariants: commanders from the deck, 25 life with two players
     * and 30 with more; GameRules.hasCommander() is true, so the command-zone rules run; Player.addCombatDamage skips commander
     * damage; MulliganService makes the first mulligan free). Forge doesn't check a deck against the format at the start of a
     * game (HostedMatch.startMatch), so a Brawl deck plays as it is listed, like a Commander deck.
     * Only a name here: touching GameType before initForge() (a static initialiser) loads its labels before Forge's
     * Localizer exists, and the bridge dies at start-up. variant() turns it into the GameType once Forge is up.
     * Round CON1: "constructed" - a 60-card game with no commander (the deck screen's Standard, and later the RPG's duels). It
     * starts the way Forge's own Constructed lobby does (GameLobby.startGame): new RegisteredPlayer(deck), so 20 life (CR 103.4),
     * GameType.Constructed and NO applied variant, so GameRules.hasCommander() is false and no Commander rule runs. The card pool
     * and the banned list are checked on the deck screen (legality.py), not here: Forge doesn't check decks at the start either.
     */
    static String format = "commander";

    /** Round CON1: a game with no commander (--format constructed). */
    static boolean constructed() {
        return "constructed".equals(format);
    }

    /** The game's type: GameType.Brawl for --format brawl, GameType.Constructed for --format constructed (round CON1), else
     *  GameType.Commander (also for NetHost, which never sets it). For Brawl and Commander it is also the applied variant. */
    static GameType variant() {
        if (constructed()) return GameType.Constructed;
        return "brawl".equals(format) ? GameType.Brawl : GameType.Commander;
    }

    public static void main(String[] args) throws Exception {
        PrintStream proto = new PrintStream(new FileOutputStream(FileDescriptor.out), true, "UTF-8");
        System.setOut(System.err);                       // Forge chatters on System.out; keep the wire clean
        System.setProperty("java.awt.headless", "true");

        String deckPath = null, name = "You";
        List<String> opponents = new ArrayList<>();
        Long seed = null;
        Long parentPid = null;
        String badFormat = null;
        String badRule = null;                           // round CD3
        String startSpec = null;                         // round PROG3
        String sampleFile = null;                        // round PERF1: --sample
        for (int i = 0; i < args.length; i++) {
            switch (args[i]) {
                case "--deck": deckPath = args[++i]; break;
                case "--opponent": opponents.add(args[++i]); break;
                case "--seed": seed = Long.parseLong(args[++i]); break;
                case "--name": name = args[++i]; break;
                case "--dev": dev = true; break;
                case "--ai-timeout": aiTimeout = Integer.parseInt(args[++i]); break;
                case "--flat-mc": flatMc = "on".equalsIgnoreCase(args[++i]); break;   // round FB3, see flatMc
                case "--forge-undo": {                                 // round FB2
                    String v = args[++i];
                    if (!FORGE_UNDO.containsKey(v)) throw new IllegalArgumentException("--forge-undo must be off, single or free");
                    forgeUndo = v;
                    break;
                }
                case "--loop-cap": LoopGuard.cap = Integer.parseInt(args[++i]); break;      // round 28e, see LoopGuard (0 = off)
                case "--threat-ai": Threats.on = !"off".equalsIgnoreCase(args[++i]); break; // round AI2, see Threats (off = Forge's AI alone)
                case "--plan-cache": {                                                         // round AIT2, see PlanCache (off = Forge's own)
                    String m = args[++i].toLowerCase(java.util.Locale.ROOT);
                    if (PlanCache.MODES.contains(m)) PlanCache.mode = m;
                    break;
                }
                case "--attack-budget": AttackCache.budgetSeconds = Integer.parseInt(args[++i]); break;   // round AI-ATTACK, see AttackCache.declareWithBudget (0 = none)
                case "--attack-cache": {                                                     // round AI-ATTACK, see AttackCache (off = Forge's own)
                    String m = args[++i].toLowerCase(java.util.Locale.ROOT);
                    if (AttackCache.MODES.contains(m)) AttackCache.mode = m;
                    break;
                }
                case "--attack-cache-plant": AttackCache.plantedError = Integer.parseInt(args[++i]); break;   // tests only (needs --dev)
                case "--parent-pid": parentPid = Long.parseLong(args[++i]); break;        // round 29a, see ParentWatch
                case "--classic-stops": Passing.classic = true; break;                     // patch 43: every stop, as before (card check)
                case "--timing": Timing.on = true; break;                                   // round PERF1: timing lines (tools/bench_board.py)
                case "--skip-scan": {                                                       // round PERF1, see Passing.skipScan
                    String v = args[++i].toLowerCase(java.util.Locale.ROOT);
                    if (Passing.SKIP_MODES.contains(v)) Passing.skipScan = v;
                    else System.err.println("bridge: unknown --skip-scan " + v);
                    break;
                }
                case "--pauses": {                                                          // round PERF2, see Passing.PAUSE_MODES
                    String v = args[++i].toLowerCase(java.util.Locale.ROOT);
                    if (Passing.PAUSE_MODES.contains(v)) Passing.defaultPauses = v;
                    else System.err.println("bridge: unknown --pauses " + v);
                    break;
                }
                case "--pauses-plant": Passing.pausePlant = Integer.parseInt(args[++i]); break;   // tests only (needs --dev)
                case "--question-flush": BridgeGui.questionFlush = !"off".equalsIgnoreCase(args[++i]); break;   // round PERF1
                case "--skip-scan-plant": Passing.comparePlant = Integer.parseInt(args[++i]); break;   // tests only (needs --dev)
                case "--sample": sampleFile = args[++i]; break;                             // round PERF1: a stack sampler (needs --dev)
                case "--house-rule": {                                                      // round CD3: a cube's own rule (HouseRules)
                    String r = args[++i].toLowerCase(java.util.Locale.ROOT);
                    if (HouseRules.KNOWN.contains(r)) HouseRules.active.add(r);
                    else badRule = args[i];
                    break;
                }
                case "--start-effects": startSpec = args[++i]; break;                     // round PROG3: the human seat's start effects (StartEffects)
                case "--format": {                                                          // round FMT1: commander (default) or brawl
                    String f = args[++i].toLowerCase(java.util.Locale.ROOT);            // round CON1: or constructed
                    if (f.equals("commander") || f.equals("brawl") || f.equals("constructed")) format = f;
                    else badFormat = args[i];
                    break;
                }
                case "--fault":                              // round 27d: a deliberate, known mistake for tests (honoured only with --dev)
                    try {
                        Checks.faults.add(Checks.Fault.valueOf(args[++i].toUpperCase()));
                    } catch (IllegalArgumentException e) {
                        System.err.println("bridge: unknown fault " + args[i]);
                    }
                    break;
                default: System.err.println("bridge: unknown argument " + args[i]);
            }
        }
        if (deckPath == null || opponents.isEmpty()) {
            System.err.println("usage: --deck FILE --opponent FILE [--opponent FILE ...] [--seed N] [--name NAME] [--format commander|brawl|constructed] [--house-rule turbo] [--start-effects SPEC]");
            System.exit(2);
        }

        if (parentPid != null) {
            ParentWatch.start(parentPid);              // round 29a: before Forge starts (10-20 s), so a killed program never leaves java.exe behind
        }
        Wire wire = new Wire(proto);
        Checks.wire = wire;
        if (badFormat != null) {
            fail(wire, "unknown format " + badFormat + " (this bridge knows commander, brawl and constructed)");
            return;
        }
        if (badRule != null) {
            fail(wire, "unknown house rule " + badRule + " (this bridge knows " + String.join(", ", HouseRules.KNOWN) + ")");
            return;
        }
        if (startSpec != null) {
            try {
                StartEffects.active = StartEffects.parse(startSpec);       // round PROG3: a bad item is a fatal error, never a quiet game
            } catch (IllegalArgumentException e) {
                fail(wire, "bad start effects: " + e.getMessage());
                return;
            }
        }
        if (!Checks.faults.isEmpty() && !dev) {
            System.err.println("bridge: --fault ignored (the bridge was not started with --dev)");
        }
        if (AttackCache.plantedError != 0 && !dev) {
            AttackCache.plantedError = 0;                    // round AI-ATTACK: a planted error only in a test's dev session
            System.err.println("bridge: --attack-cache-plant ignored (the bridge was not started with --dev)");
        }
        if (Passing.comparePlant != 0 && !dev) {
            Passing.comparePlant = 0;                        // round PERF1: a planted difference only in a test's dev session
            System.err.println("bridge: --skip-scan-plant ignored (the bridge was not started with --dev)");
        }
        if (Passing.pausePlant != 0 && !dev) {
            Passing.pausePlant = 0;                          // round PERF2: a planted pause only in a test's dev session
            System.err.println("bridge: --pauses-plant ignored (the bridge was not started with --dev)");
        }
        if (sampleFile != null) {                                // round PERF1: dev only
            if (dev) Timing.startSampler(sampleFile, 10);
            else System.err.println("bridge: --sample ignored (the bridge was not started with --dev)");
        }
        initForge(name, seed);


        Deck mine = DeckSerializer.fromFile(new File(deckPath));
        if (mine == null) {
            fail(wire, "could not read deck " + deckPath);
            return;
        }
        List<RegisteredPlayer> players = new ArrayList<>();
        int seats = 1 + opponents.size();
        RegisteredPlayer human = register(mine, seats);
        human.setPlayer(new Passing.Human(name));       // patch 43: the seat's controller asks Passing first
        if (StartEffects.active != null) {
            try {
                StartEffects.active.applyTo(human);      // round PROG3: Forge's own fields; the AI seats never get them
            } catch (IllegalArgumentException e) {
                fail(wire, "bad start effects: " + e.getMessage());
                return;
            }
        }
        players.add(human);
        int i = 1;
        for (String path : opponents) {
            Deck d = DeckSerializer.fromFile(new File(path));
            if (d == null) {
                fail(wire, "could not read deck " + path);
                return;
            }
            RegisteredPlayer rp = register(d, seats);
            rp.setPlayer(LoopGuard.guarded(GamePlayerUtil.createAiPlayer("AI " + i + " (" + d.getName() + ")", i, "")));   // round 28e
            players.add(rp);
            i++;
        }

        BridgeGui gui = new BridgeGui(wire);
        gui.events = new EventForwarder(wire);
        match = new HostedMatch();
        JsonObject ready = new JsonObject();
        ready.addProperty("t", "ready");
        ready.addProperty("protocol", 2);                    // 2 = "event" lines, snapshot fields eventSeq / input / inputSeq, "at" on clicks
        ready.addProperty("aiTimeout", aiTimeout);           // round 28d
        ready.addProperty("forgeUndo", forgeUndo);           // round FB2
        ready.addProperty("flatMc", flatMc);                 // round FB3
        ready.addProperty("loopCap", LoopGuard.cap);         // round 28e
        ready.addProperty("threatAi", Threats.on);           // round AI2
        ready.addProperty("planCache", PlanCache.mode);      // round AIT2
        ready.addProperty("attackCache", AttackCache.mode);  // round AI-ATTACK
        ready.addProperty("skipScan", Passing.skipScan);     // round PERF1
        ready.addProperty("pauses", Passing.defaultPauses);  // round PERF2
        ready.addProperty("questionFlush", BridgeGui.questionFlush);
        ready.addProperty("attackBudget", AttackCache.budgetSeconds);
        ready.addProperty("lastState", true);                // round LAST1: this bridge answers savestate / loadstate
        ready.addProperty("lastStateMarks", true);           // round LAST1c: saves keep the Monarch, Initiative and City's Blessing; a failed load says so
        ready.addProperty("format", format);                 // round FMT1: the Python side checks it
        ready.addProperty("startingLife", human.getStartingLife());
        ready.addProperty("passing", Passing.classic ? "classic" : "smart");   // patch 43
        com.google.gson.JsonArray rules = new com.google.gson.JsonArray();       // round CD3: the house rules this game plays with
        for (String r : HouseRules.active) rules.add(r);
        ready.add("houseRules", rules);
        // Round PROG3: always present ({} = none), so the Python side tells an older bridge (no key) from a game without effects.
        ready.add("startEffects", StartEffects.active == null ? new JsonObject() : StartEffects.active.toJson());
        wire.send(ready);
        // The applied-variant set must include Commander. With null (as before round 27c) Forge's GameRules had no applied variant,
        // so GameAction.stateBasedAction_Commander, which checks GameRules.hasAppliedVariant(Commander), never ran: nobody was asked
        // whether to move a commander from the graveyard or exile to the command zone. Found from Karl's bug report 2026-09-26
        // (Valgavoth exiled by Utter End, no question asked). Losing to 21 commander damage was NOT affected (checked live with the
        // old jar). Forge's own Commander lobby passes the same set.
        // Round FMT1: a Brawl game applies the Brawl variant instead (Forge's own Brawl lobby does the same).
        // Round CON1: a Constructed game applies no variant at all, as Forge's own Constructed lobby does.
        GameType variant = variant();
        java.util.Set<GameType> variants = Checks.fault(Checks.Fault.NO_COMMANDER_VARIANT) || constructed()
                ? java.util.EnumSet.noneOf(GameType.class) : java.util.EnumSet.of(variant);
        match.startMatch(variant, variants, players, human, gui);

        Timing.wire = gui.wire;
        wire.readLoop(cmd -> {
            long queued = Timing.start();
            javax.swing.SwingUtilities.invokeLater(() -> {
                long t0 = Timing.start();
                handle(gui, cmd);
                if (Timing.on) {                            // round PERF1: Main.handle's own time, and how long it waited for Swing
                    JsonObject t = Timing.line("handle", Timing.since(t0));
                    t.addProperty("queued", Math.round((t0 - queued) / 10_000.0) / 100.0);
                    t.addProperty("c", cmd.has("c") ? cmd.get("c").getAsString() : "");
                    Timing.send(t);
                }
            });
        });
        System.exit(0);
    }

    /** Round FMT1: one seat's RegisteredPlayer for the game's format. Commander is exactly what it was before (forCommander: 40
     *  life). Brawl goes through forVariants, which sets 25 life for two players and 30 for more (CR 903.12f). Round CON1:
     *  Constructed is a plain RegisteredPlayer(deck): 20 life (CR 103.4), no commander. */
    static RegisteredPlayer register(Deck deck, int seats) {
        if (constructed()) {
            return new RegisteredPlayer(deck);                 // round CON1: Forge's Constructed lobby does exactly this (20 life)
        }
        if (variant() == GameType.Brawl) {
            return RegisteredPlayer.forVariants(seats, java.util.EnumSet.of(GameType.Brawl), deck, null, false, null, null);
        }
        return RegisteredPlayer.forCommander(deck);
    }

    /** Round FB3: FLAT_MC_ENABLED in every loaded AI profile, in memory only (Forge's AiProfileUtil keeps the profiles in a
     *  private map and has no setter, hence reflection). Logged ("flatmc:", not "bridge:", so card_check and the soak rules
     *  do not read it as a problem), never fatal: without it the AI simply plays as Forge ships. */
    @SuppressWarnings("unchecked")
    static void setFlatMc(boolean on) {
        try {
            java.lang.reflect.Field f = forge.ai.AiProfileUtil.class.getDeclaredField("loadedProfiles");
            f.setAccessible(true);
            java.util.Map<String, java.util.Map<forge.ai.AiProps, String>> profiles =
                    (java.util.Map<String, java.util.Map<forge.ai.AiProps, String>>) f.get(null);
            for (java.util.Map<forge.ai.AiProps, String> props : profiles.values()) {
                props.put(forge.ai.AiProps.FLAT_MC_ENABLED, String.valueOf(on));
            }
            System.err.println("flatmc: Forge's flat Monte Carlo AI " + (on ? "on" : "off") + " in " + profiles.size() + " AI profiles");
        } catch (ReflectiveOperationException | RuntimeException e) {
            System.err.println("flatmc: could not set Forge's flat Monte Carlo AI " + (on ? "on" : "off") + ": " + e);
        }
    }

    static void fail(Wire wire, String msg) {
        JsonObject m = new JsonObject();
        m.addProperty("t", "fatal");
        m.addProperty("text", msg);
        wire.send(m);
        System.exit(1);
    }

    /** Everything Forge needs before a match can start, shared by Main and (round MP1) NetHost so the two never drift apart. */
    static void initForge(String name, Long seed) {
        HeapWatch.start();                             // round 28d: peak memory, sent with game_over
        GuiBase.setInterface(new HeadlessGui());       // round 28bb: GuiDesktop minus the skin-drawn trophy (winning froze the game)
        FModel.initialize(null, null);
        FModel.getPreferences().setPref(FPref.UI_ENABLE_SOUNDS, false);      // no sound card here; the events throw otherwise
        FModel.getPreferences().setPref(FPref.UI_ENABLE_MUSIC, false);
        FModel.getPreferences().setPref(FPref.UI_SHOW_ACTIONABLE_HIGHLIGHTS, true);   // "you could act with this" hints
        // Forge's own desktop window lets you pick cards straight out of its library / graveyard / exile displays. We have no such
        // floating displays, so turn that off: then Forge asks with a list of the cards instead (search, scry, tutor, recursion).
        FModel.getPreferences().setPref(FPref.UI_SELECT_FROM_CARD_DISPLAYS, false);
        FModel.getPreferences().setPref(FPref.UI_SHOW_AUTOTAP_PREVIEW, true);          // which sources auto-pay would tap
        FModel.getPreferences().setPref(FPref.PLAYER_NAME, name);             // skips the "what should we call you" prompt
        FModel.getPreferences().setPref(FPref.MATCH_AI_TIMEOUT, String.valueOf(aiTimeout));   // round 28d, see AI_TIMEOUT_SECONDS (memory only, never saved)
        FModel.getPreferences().setPref(FPref.UI_UNDO_MODE, FORGE_UNDO.get(forgeUndo));        // round FB2, see forgeUndo (memory only)
        // Round FB2: Forge 9a6f776 records every local game with one person in it as a replay file (ReplaySession, on by default:
        // FPref.UI_RECORD_REPLAYS), encoding every game event like a network client and writing into Forge's own user folder
        // (replays/, the newest 20 kept). Manticore never reads them, so it is only time and disk. Off, in memory only.
        FModel.getPreferences().setPref(FPref.UI_RECORD_REPLAYS, false);
        setFlatMc(flatMc);                                     // round FB3, see flatMc
        if (seed != null) {
            MyRandom.setRandom(new java.util.Random(seed));
        }
    }

    /**
     * Round MP1 (found by tools/online_soak.py, 2 Oct): concede only while Forge's game thread is waiting for a person.
     * A concede takes the player's cards out of the game. Sent while the game thread was busy - working out which of a
     * player's cards can be played (AvailableActions, iterating every card in the game) - it changed that list under it:
     * ConcurrentModificationException, the game thread died and both tables waited for ever (2 of 14 concedes in the soak).
     * Every command runs on Swing's thread, so while one waits here no click can wake the game thread; the check and the
     * concede happen in one Swing task. Re-checked every 40 ms; after CONCEDE_WAIT_MS it concedes anyway (as before).
     */
    static final long CONCEDE_WAIT_MS = 10_000;

    static void concedeWhenSafe(BridgeGui gui, IGameController gc, long since) {
        concedeWhenSafe(gui, gc, since, null);
    }

    /** Round RESUME1: as above; atConcede (if any) runs on Swing's thread right before the concede itself - NetHost journals a
     *  guest who left there, at the moment the concede really happens (round RESUME2: no question numbers any more). */
    static void concedeWhenSafe(BridgeGui gui, IGameController gc, long since, Runnable atConcede) {
        forge.game.Game g = gc instanceof forge.game.player.PlayerController pc ? pc.getGame() : null;
        if (g != null && g.isGameOver()) {
            return;
        }
        boolean late = System.currentTimeMillis() - since > CONCEDE_WAIT_MS;
        boolean safe = g == null || (humanWaiting(g) && (gui == null || !gui.activatingManaAbility()));
        if (safe || late) {
            if (!safe) {
                System.err.println("gamesync: conceding although the game thread is busy (waited " + CONCEDE_WAIT_MS / 1000 + " s)");
            }
            if (atConcede != null) {
                atConcede.run();
            }
            gc.concede();
            if (gc instanceof forge.player.PlayerControllerHuman h) {
                BridgeGui.releaseIfOut(h);                 // round OUT1: the question open at the concede, in a game that goes on
            }
            return;
        }
        javax.swing.Timer t = new javax.swing.Timer(40, e -> concedeWhenSafe(gui, gc, since, atConcede));
        t.setRepeats(false);
        t.start();
    }

    /** True while some person in the game has a question open: Forge's game thread is then parked waiting for the answer. */
    static boolean humanWaiting(forge.game.Game g) {
        for (forge.game.player.Player p : g.getRegisteredPlayers()) {
            if (p.getController() instanceof forge.player.PlayerControllerHuman h && h.getInputQueue() != null
                    && h.getInputQueue().getInput() != null) {
                return true;
            }
        }
        return false;
    }

    /** Round NET-RESUME (O2): the card is no longer anywhere in the game because a player it belonged to (its controller or
     *  owner, as the last view says) has left it. Only looked up when such a player has lost, so an ordinary click costs one
     *  check; if the look-up fails (the game thread changing the zones), the click goes ahead as before. */
    static boolean leftWithALoser(CardView cv) {
        try {
            forge.game.Game g = match != null ? match.getGame() : null;
            if (g == null) {
                return false;
            }
            boolean loser = false;
            for (forge.game.player.PlayerView pv : new forge.game.player.PlayerView[]{cv.getController(), cv.getOwner()}) {
                for (forge.game.player.Player p : g.getRegisteredPlayers()) {       // the players who lost are still registered
                    loser |= pv != null && p.getId() == pv.getId() && p.hasLost();
                }
            }
            return loser && g.findById(cv.getId()) == null;
        } catch (RuntimeException e) {
            return false;
        }
    }

    /** Commands that answer "the question Forge is asking now"; with an "at" number they are dropped when it is out of date. */
    static final java.util.Set<String> STALE_CHECKED = java.util.Set.of("ok", "cancel", "card", "player", "mana");

    static void handle(BridgeGui gui, JsonObject cmd) {
        String c = cmd.get("c").getAsString();
        if (c.equals("quit")) {
            System.exit(0);
        }
        IGameController gc = gui.getGameController();
        if (gc == null) {
            System.err.println("bridge: no game controller yet for command " + c);
            return;
        }
        // Patch 44 (the online soak of 6 Oct, game 13): a seat that has conceded or lost is out of the game - its cards are gone -
        // but the question it was asked last can still look current. A click there made Forge look the card up in no zone
        // ("findByView: ... not found in any zone"), which failed the soak game. Such a click is dropped ("out").
        if (STALE_CHECKED.contains(c) && gc instanceof forge.game.player.PlayerController pc && pc.getPlayer() != null
                && pc.getPlayer().hasLost()) {
            JsonObject d = new JsonObject();
            d.addProperty("t", "dropped");
            d.addProperty("c", c);
            d.addProperty("reason", "out");
            d.addProperty("now", gui.inputSeq());
            gui.wire.send(d);
            return;
        }
        if (cmd.has("at") && STALE_CHECKED.contains(c) && !gui.clickIsCurrent(cmd.get("at").getAsLong())) {
            JsonObject d = new JsonObject();                   // a click made for a question Forge is no longer asking: drop it, visibly
            d.addProperty("t", "dropped");
            d.addProperty("c", c);
            d.addProperty("at", cmd.get("at").getAsLong());
            d.addProperty("now", gui.inputSeq());
            gui.wire.send(d);
            return;
        }
        // Round 28ba: a click on a greyed-out OK or Cancel is refused, as Forge's own window would never send one. Found by the
        // soak test: in a 3-4 player game, "Who would you like to start this game?" has OK greyed until a portrait is clicked,
        // but an OK sent anyway was accepted with nobody chosen, and Forge then crashed (NullPointerException on "takesAction")
        // and the game never started. Checked live before the fix (seed 5, three players).
        // Round 28bd: nothing that answers the current question while Forge is still activating a mana ability for it.
        // InputPayMana taps the source on a second thread (game.getAction().invoke, with its own "locked" flag); a Cancel
        // or OK in that moment restarts the game loop beside it, both threads walk Forge's static effects at once, and a
        // ConcurrentModificationException kills the game (soak night 3, games 132 and 151: tap a land that asks "which
        // ability?", answer, Cancel at once). Reproduced live with Shivan Reef + Treasure Cruise. Forge's own macro
        // system waits on the same flag (RecordActionsMacroSystem: isActivatingManaAbility). A person's click there is
        // dropped with reason "busy"; they click again a moment later.
        if (STALE_CHECKED.contains(c) && gui.activatingManaAbility()) {
            JsonObject d = new JsonObject();
            d.addProperty("t", "dropped");
            d.addProperty("c", c);
            d.addProperty("reason", "busy");
            d.addProperty("now", gui.inputSeq());
            gui.wire.send(d);
            return;
        }
        if ((c.equals("ok") && !gui.okEnabled) || (c.equals("cancel") && !gui.cancelEnabled)) {
            JsonObject d = new JsonObject();
            d.addProperty("t", "dropped");
            d.addProperty("c", c);
            d.addProperty("reason", "disabled");
            d.addProperty("now", gui.inputSeq());
            gui.wire.send(d);
            return;
        }
        switch (c) {
            case "ok": gc.selectButtonOk(); break;
            case "cancel": gc.selectButtonCancel(); break;
            case "undo": gc.undoLastAction(); break;
            case "alpha": gc.alphaStrike(); break;
            case "concede": concedeWhenSafe(gui, gc, System.currentTimeMillis()); break;
            case "card": {
                CardView cv = gui.cardIndex.get(cmd.get("id").getAsInt());
                if (cv != null && leftWithALoser(cv)) {
                    // Round NET-RESUME (O2, the online soak of 24 Oct, game 9): a live seat clicked a card that had just left the
                    // game with the player who conceded (its owner). Forge then looked it up in no zone and logged "[ERROR] Game:
                    // findByView: id=... not found in any zone". Dropped, visibly, like patch 44's click from a seat that is out.
                    JsonObject d = new JsonObject();
                    d.addProperty("t", "dropped");
                    d.addProperty("c", c);
                    d.addProperty("reason", "gone");
                    d.addProperty("id", cv.getId());
                    d.addProperty("now", gui.inputSeq());
                    gui.wire.send(d);
                    break;
                }
                if (cv != null) gc.selectCard(cv, null, null);
                else System.err.println("bridge: unknown card " + cmd.get("id"));
                break;
            }
            case "player": {
                PlayerView pv = gui.playerById(cmd.get("id").getAsInt());
                if (pv != null) gc.selectPlayer(pv, null);
                break;
            }
            case "mana": {                                     // spend one floating mana of this colour on the payment in progress
                byte atom = Snapshot.manaAtom(cmd.get("color").getAsString());
                if (atom != 0) gc.useMana(atom);
                else System.err.println("bridge: unknown mana colour " + cmd.get("color"));
                break;
            }
            case "flush": gui.markDirty(); break;
            case "setup": setupBoard(cmd); break;
            case "savestate": saveState(cmd); break;           // round LAST1: write the game to a file, only while the game thread is parked
            case "loadstate": loadState(gui, cmd); break;           // round LAST1: put a saved game on the table (a new game, at its first priority stop)
            case "stops": {
                List<String> names = new ArrayList<>();
                for (com.google.gson.JsonElement e : cmd.getAsJsonArray("phases")) names.add(e.getAsString());
                gui.setStops(cmd.get("mine").getAsBoolean(), names);
                break;
            }
            case "yield": yieldCommand(gui, gc, cmd); break;
            case "autoyield": {                                // always pass (or stop always passing) this ability, by its stack key
                String key = cmd.get("key").getAsString();
                if (!key.isEmpty()) gc.setShouldAutoYield(key, cmd.get("on").getAsBoolean(), gc.getYieldController().isAbilityScope());
                gui.markDirty();
                break;
            }
            case "trigger": {                                  // always / never use this optional trigger (or ask again)
                String key = cmd.get("key").getAsString();
                AutoYieldStore.TriggerDecision d;
                switch (cmd.get("decision").getAsString()) {
                    case "accept": d = AutoYieldStore.TriggerDecision.ACCEPT; break;
                    case "decline": d = AutoYieldStore.TriggerDecision.DECLINE; break;
                    default: d = AutoYieldStore.TriggerDecision.ASK;
                }
                if (!key.isEmpty()) gc.setTriggerDecision(key, d, gc.getYieldController().isAbilityScope());
                gui.markDirty();
                break;
            }
            case "autopass": {                                 // pass by myself whenever Forge finds nothing I can do
                boolean on = cmd.get("on").getAsBoolean();
                if (!Passing.classic) {
                    // Patch 43: Passing keeps the wish and sets this controller's own preferences at every priority (they win over
                    // FModel's): on, never paused by an opponent's spell I can't answer, off while I have full control.
                    gui.passing.autoPass = on;
                    gui.passing.syncAutoPass(gc.getYieldController(), gui.passing.fullControlNow(gui.getGameView()));
                    gc.setYieldPref(FPref.YIELD_AUTO_PASS_NO_ACTIONS, String.valueOf(on));
                    gui.markDirty();
                    break;
                }
                if (online) {
                    // Round MP1: YieldController keeps a per-controller override that wins over FModel (Forge's own network
                    // host uses it for remote players); the global preference would switch auto-pass on for BOTH seats.
                    gc.getYieldController().setPref(FPref.YIELD_AUTO_PASS_NO_ACTIONS, String.valueOf(on));
                    gc.getYieldController().setPref(FPref.YIELD_AUTO_PASS_RESPECTS_INTERRUPTS, "true");
                } else {
                    FModel.getPreferences().setPref(FPref.YIELD_AUTO_PASS_NO_ACTIONS, String.valueOf(on));
                    FModel.getPreferences().setPref(FPref.YIELD_AUTO_PASS_RESPECTS_INTERRUPTS, "true");
                }
                gc.setYieldPref(FPref.YIELD_AUTO_PASS_RESPECTS_INTERRUPTS, "true");
                gc.setYieldPref(FPref.YIELD_AUTO_PASS_NO_ACTIONS, String.valueOf(on));
                gui.markDirty();
                break;
            }
            case "hold": {                                     // patch 43: Ctrl held while casting - keep priority over that spell
                gui.passing.holdNext = cmd.has("on") ? cmd.get("on").getAsBoolean() : true;
                break;
            }
            case "passturn": {                                 // patch 43: Shift+Enter - pass everything for the rest of this turn
                GameView gv = gui.getGameView();
                PlayerView local = gui.me();
                if (gv == null || local == null) break;
                gui.passing.passTurn = gv.getTurn();
                gc.sendYieldUpdate(new YieldUpdate.SetAutoPassUntilEndOfTurn(local, true));   // also passes the question open now
                gui.markDirty();
                break;
            }
            case "fullcontrol": {                              // patch 43: "on" / "off" (Ctrl+Shift), "turn" (Ctrl: this turn)
                String mode = cmd.has("mode") ? cmd.get("mode").getAsString() : "on";
                switch (mode) {
                    case "off": gui.passing.fullControl = false; gui.passing.clearTurnControl(); break;
                    case "turn": gui.passing.turnControl(gui.getGameView()); break;
                    default: gui.passing.fullControl = true;
                }
                boolean full = gui.passing.fullControlNow(gui.getGameView());
                gui.passing.syncAutoPass(gc.getYieldController(), full);
                if (full && gc.getYieldController().isYieldActive()) {
                    gc.getYieldController().clearActiveYieldAndDispatch();
                }
                gui.markDirty();
                break;
            }
            case "speed": {                                    // round PRI1: {"mode": "slow" | "fast"} - Karl's Speed setting, this seat
                gui.passing.slow = cmd.has("mode") && "slow".equals(cmd.get("mode").getAsString());
                gui.passing.syncAutoPass(gc.getYieldController(), gui.passing.fullControlNow(gui.getGameView()));
                gui.markDirty();                           // takes effect at this seat's next priority (Passing.decide)
                break;
            }
            case "pauses": {                                   // round PERF2: {"mode": "normal" | "short" | "off"} - Karl's Pauses, this seat
                String v = cmd.has("mode") ? cmd.get("mode").getAsString().toLowerCase(java.util.Locale.ROOT) : "normal";
                gui.passing.pauses = Passing.PAUSE_MODES.contains(v) ? v : "normal";
                gui.passing.syncAutoPass(gc.getYieldController(), gui.passing.fullControlNow(gui.getGameView()));
                gui.markDirty();                           // takes effect at this seat's next priority
                break;
            }
            case "alwaysstop": {                               // patch 43: {"names": [...], "on": true|false} - by card name
                boolean on = !cmd.has("on") || cmd.get("on").getAsBoolean();
                if (cmd.has("names")) {
                    for (com.google.gson.JsonElement e : cmd.getAsJsonArray("names")) {
                        if (on) gui.passing.alwaysStop.add(e.getAsString());
                        else gui.passing.alwaysStop.remove(e.getAsString());
                    }
                }
                if (cmd.has("clear") && cmd.get("clear").getAsBoolean()) gui.passing.alwaysStop.clear();
                gui.markDirty();
                break;
            }
            case "yieldreset": {                               // forget every "always pass" and "always yes / no"
                gc.getYieldController().clearAutoYields();
                gc.getYieldController().clearActiveYieldAndDispatch();
                gui.markDirty();
                break;
            }
            default: System.err.println("bridge: unknown command " + c);
        }
        if (STALE_CHECKED.contains(c)) {
            gui.refreshBlockOptions();                         // round BLK1: a click may have changed who blocks whom
        }
    }

    /**
     * {"c":"setup","lines":["humanhand=Sol Ring","aibattlefield=Forest;Forest", ...]} - Forge's own "Setup Game State" (its developer menu, GameState.java):
     * replaces the named zones, sets life, phase and so on, at once. Only with --dev. Used by the card check and the tests; the game itself never sends it.
     */
    static void setupBoard(JsonObject cmd) {
        if (!dev) {
            System.err.println("bridge: setup ignored (the bridge was not started with --dev)");
            return;
        }
        try {
            List<String> lines = new ArrayList<>();
            for (com.google.gson.JsonElement e : cmd.getAsJsonArray("lines")) {
                lines.add(e.getAsString());
            }
            SetupState st = new SetupState();          // round 28c: says "setup_done" when finished (see SetupState)
            st.parse(lines);
            st.applyThenSignal(match.getGame(), Checks.wire);
        } catch (Exception e) {
            System.err.println("bridge: setup failed: " + e);
        }
    }

    /**
     * Round LAST1: {"c":"savestate","path":"C:\\...\\turn7.state","n":5} - writes Forge's own GameState text (initFromGame + toString) for the
     * game as it is now, and answers {"t":"state_saved","n":5,"ok":true|false,"turn":7,"reason":...}. Only while a person has a question open
     * (humanWaiting: Forge's game thread is parked, so nothing is changing the cards); otherwise it answers ok:false, reason "busy" and
     * touches nothing - reading a game that the game thread is busy rebuilding is the race that already killed games (Main.AI_TIMEOUT_SECONDS).
     * Written to path + ".tmp" and renamed, so a half-written file never looks like a save.
     */
    static void saveState(JsonObject cmd) {
        JsonObject m = new JsonObject();
        m.addProperty("t", "state_saved");
        m.addProperty("n", cmd.has("n") ? cmd.get("n").getAsInt() : 0);
        try {
            forge.game.Game g = match == null ? null : match.getGame();
            if (g == null || g.isGameOver()) {
                m.addProperty("ok", false);
                m.addProperty("reason", "no game");
            } else if (!humanWaiting(g)) {
                m.addProperty("ok", false);
                m.addProperty("reason", "busy");
            } else {
                String path = cmd.get("path").getAsString();
                forge.game.GameState gs = new forge.game.GameState();
                gs.initFromGame(g);
                java.nio.file.Path target = java.nio.file.Paths.get(path);
                java.nio.file.Path tmp = java.nio.file.Paths.get(path + ".tmp");
                // round LAST1c: the Monarch, the Initiative and the City's Blessing as "#manticore" lines (GameState leaves them out)
                String text = gs.toString() + SetupState.marks(g);
                java.nio.file.Files.write(tmp, text.getBytes(java.nio.charset.StandardCharsets.UTF_8));
                java.nio.file.Files.move(tmp, target, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
                m.addProperty("ok", true);
                m.addProperty("turn", g.getPhaseHandler().getTurn());
            }
        } catch (Throwable e) {
            m.addProperty("ok", false);
            m.addProperty("reason", String.valueOf(e));
            System.err.println("bridge: savestate failed: " + e);
        }
        if (Checks.wire != null) Checks.wire.send(m);
    }

    /**
     * Round LAST1: {"c":"loadstate","path":"..."} - the same as "setup" (Forge's "Setup Game State", SetupState, which says "setup_done"
     * when it has finished) but from a saved file and allowed in a normal game: the table sends it once, in a NEW game, at its first
     * priority stop (after the mulligans), to put the saved game back. Nothing else sends it.
     */
    static void loadState(BridgeGui gui, JsonObject cmd) {
        try {
            List<String> lines = java.nio.file.Files.readAllLines(java.nio.file.Paths.get(cmd.get("path").getAsString()),
                    java.nio.charset.StandardCharsets.UTF_8);
            SetupState st = new SetupState();
            st.parse(lines);
            // round LAST1c: a failure says state_load_failed, not setup_done; then a fresh snapshot (the restored turn, the marks)
            st.applyThenSignal(match.getGame(), Checks.wire, true, gui::markDirty);
        } catch (Throwable e) {
            System.err.println("bridge: loadstate failed: " + e);
            JsonObject m = new JsonObject();                   // the table is waiting for setup_done: say it will not come
            m.addProperty("t", "state_load_failed");
            m.addProperty("reason", String.valueOf(e));
            m.addProperty("untouched", true);                  // round LAST1c: nothing was applied (the file could not be read)
            if (Checks.wire != null) Checks.wire.send(m);
        }
    }

    /** {"c":"yield","mode":"turn"|"stack"|"stackall"|"until"|"clear", "phase":"UPKEEP"} - the same calls Forge's own window makes. */
    static void yieldCommand(BridgeGui gui, IGameController gc, JsonObject cmd) {
        PlayerView local = gui.me();
        if (local == null) return;
        switch (cmd.get("mode").getAsString()) {
            case "turn": gc.sendYieldUpdate(new YieldUpdate.SetAutoPassUntilEndOfTurn(local, true)); break;
            case "stack": gc.sendYieldUpdate(new YieldUpdate.StackYield(local, true, true)); break;        // until the stack is empty; an opponent's new spell stops it
            case "stackall": gc.sendYieldUpdate(new YieldUpdate.StackYield(local, true, false)); break;    // until the stack is empty, whatever happens
            case "until": {                                    // until this phase of my next turn
                PhaseType ph = PhaseType.valueOf(cmd.get("phase").getAsString());
                GameView gv = gui.getGameView();
                boolean atOrPast = gv != null && YieldController.isPriorityAtOrPastMarker(gv, local, ph);
                gc.sendYieldUpdate(new YieldUpdate.SetMarker(local, ph, atOrPast));
                break;
            }
            case "clear": gc.getYieldController().clearActiveYieldAndDispatch(); break;
            default: System.err.println("bridge: unknown yield mode " + cmd.get("mode"));
        }
        gui.markDirty();
    }
}
