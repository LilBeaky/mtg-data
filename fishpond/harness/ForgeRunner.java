// Fishpond harness: plays a list of seeded Commander games on Forge in one JVM and prints each game's log in the
// stock `sim` format, plus Fishpond's own lines (#FP-...) with per-turn snapshots and how the game was stopped.
//
// Compiled at runtime by fishpond/runner.py against the cached Forge jar (javac -cp <jar>); never vendored.
// Modelled on forge.view.SimulateMatch. Differences: every game is its own Match with its own RNG seed (any game can be
// replayed alone), the game stops when the hero (seat 1) has lost and no real opponent is left to finish the pod, or at
// the end of the hero's turn CAP, and snapshots are taken at the hero's first main phase and cleanup step.
//
// usage: java -cp <jar>:<dir> ForgeRunner DECK_DIR PLAN_FILE    (cwd = the Forge install: it reads res/ from there)
//        java -cp <jar>:<dir> ForgeRunner --queue             (games one at a time on standard input: queue() below)
// PLAN_FILE lines, tab-separated: id seed cap timeout_s colors play_out deck1 deck2 deck3 deck4 ai1,ai2,ai3,ai4 sim1,..,sim4 keys
//   colors = the hero's color identity (e.g. WUG); play_out = 1 to keep playing after the hero dies (real opponents left)
//   sim = off | hybrid | full per seat: Forge's lookahead (AIOption). hybrid = the heuristic AI picks, a one-move simulation
//   vetoes plays that leave it worse off; full = picks by search (depth 3, fixed in Forge) and also decides library searches.
//   keys = the hero's '# key:' cards, '|'-separated (for tutor reporting)

import com.google.common.eventbus.Subscribe;
import forge.GuiDesktop;
import forge.ai.AIOption;
import forge.ai.AiController;
import forge.ai.PlayerControllerAi;
import forge.game.ability.ApiType;
import forge.ai.ComputerUtilMana;
import forge.deck.Deck;
import forge.deck.io.DeckSerializer;
import forge.game.Game;
import forge.game.GameEndReason;
import forge.game.GameLogEntry;
import forge.game.GameRules;
import forge.game.GameType;
import forge.game.Match;
import forge.game.card.Card;
import forge.game.event.GameEvent;
import forge.game.event.GameEventCardChangeZone;
import forge.game.event.GameEventTurnBegan;
import forge.game.event.GameEventTurnPhase;
import forge.game.event.GameEventSpellAbilityCast;
import forge.game.event.GameEventAttackersDeclared;
import forge.game.event.GameEventLandPlayed;
import forge.game.phase.PhaseType;
import forge.game.player.Player;
import forge.game.player.PlayerOutcome;
import forge.game.player.RegisteredPlayer;
import forge.game.spellability.AbilityManaPart;
import forge.game.spellability.SpellAbility;
import forge.game.zone.ZoneType;
import forge.gui.GuiBase;
import forge.model.FModel;
import forge.util.MyRandom;

import java.io.File;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.*;
import java.util.concurrent.*;

public class ForgeRunner {
    enum AiControllerSim {
        HYBRID(AIOption.USE_HYBRID_SIMULATION), FULL(AIOption.USE_FULL_SIMULATION);
        final AIOption option;
        AiControllerSim(AIOption o) { option = o; }
    }

    static final String[] COLORS = {"W", "U", "B", "R", "G"};
    static PrintStream out;
    // A game that timed out may leave Forge's game thread running (it doesn't stop on interrupt), holding the old game's heap;
    // after an OutOfMemoryError the heap is suspect too. Either way this JVM stops after recording the game, and the runner
    // starts a fresh one for the rest of its plan (pod1500_20261018: one timeout per worker, then every later game out of memory).
    static String restart;

    /** The hooks through which Forge asks a seat's pilot policy (runs and, with a '# deck:' line, puzzles). */
    static void installPolicyHooks() {
        // fishpond patch 54: Forge's cast ordering asks the seat's pilot policy for the deck's plan (PilotPolicy.castPriority);
        // (the lookahead's game copies keep the same lobby players, so their seats get it too)
        // (set by reflection: the harness compiles against the stock jar, where the field doesn't exist)
        java.util.function.ToIntBiFunction<Player, forge.game.spellability.SpellAbility> castPlan =
                (p, sa) -> p.getController() instanceof SafeControllerAi c && c.policy != null ? c.policy.castPriority(p, sa) : 0;
        try { forge.ai.AiController.class.getField("CAST_PRIORITY").set(null, castPlan); }
        catch (ReflectiveOperationException e) { out.println("#FP-WARN no cast-plan hook in this Forge build (patch 54)"); }
        // fishpond patch 55: the deck's '# key:' cards (and, patch 70, pieces of its known win combos), so the cycling rule never cycles one away and discards come last
        java.util.function.BiPredicate<Player, Card> keyCard =
                (p, c) -> p.getController() instanceof SafeControllerAi sc && sc.policy != null && sc.policy.keepCard(c.getName());
        try { forge.ai.AiController.class.getField("KEY_CARD").set(null, keyCard); }
        catch (ReflectiveOperationException e) { out.println("#FP-WARN no key-card hook in this Forge build (patch 55)"); }
        // fishpond patch 99: a pilot seat's discards go by the policy's value of keeping each card, lowest first
        java.util.function.ToDoubleBiFunction<Player, Card> discard =
                (p, c) -> p.getController() instanceof SafeControllerAi sc && sc.policy != null ? sc.policy.keepValue(p, c) : 0;
        try { forge.ai.AiController.class.getField("DISCARD_VALUE").set(null, discard); }
        catch (ReflectiveOperationException e) { out.println("#FP-WARN no discard-value hook in this Forge build (patch 99)"); }
        // fishpond patch 85: the turn plan values a tutor by what the policy would fetch (its commander gate first, as the
        // search itself picks)
        java.util.function.BiFunction<Player, Object[], List<Card>> tutorRank = (p, a) -> {
            if (!(p.getController() instanceof SafeControllerAi sc) || sc.policy == null) return null;
            @SuppressWarnings("unchecked") List<Card> cands = (List<Card>) a[2];
            var ranked = sc.policy.rank(new ArrayList<>(cands), p, (forge.game.spellability.SpellAbility) a[0], (ZoneType) a[1], null);
            Card gated = sc.policy.commanderGate(p, ranked, null);
            Card ruled = sc.policy.deckRule((forge.game.spellability.SpellAbility) a[0], cands);
            if (ruled != null) gated = ruled;   // the deck's own rule goes first, as the search itself picks
            List<Card> out = new ArrayList<>();
            if (gated != null) out.add(gated);
            for (var e : ranked) if (e.getKey() != gated) out.add(e.getKey());
            return out;
        };
        try { Class.forName("forge.ai.TurnPlan").getField("TUTOR_RANK").set(null, tutorRank); }
        catch (ReflectiveOperationException e) { out.println("#FP-WARN no tutor-rank hook in this Forge build (patch 85)"); }
        // fishpond patch 109: Demonic Consultation's tutor play names the missing piece of a known win combo (PilotPolicy.digPick)
        java.util.function.BiFunction<Player, forge.game.spellability.SpellAbility, String> digPick =
                (p, sa) -> p.getController() instanceof SafeControllerAi sc && sc.policy != null ? sc.policy.digPick(p, sa) : null;
        try { Class.forName("forge.ai.ability.ChooseCardNameAi").getField("DIG_PICK").set(null, digPick); }
        catch (ReflectiveOperationException e) { out.println("#FP-WARN no dig-for-name hook in this Forge build (patch 109)"); }
    }

    public static void main(String[] args) throws Exception {
        out = new PrintStream(new java.io.FileOutputStream(java.io.FileDescriptor.out), true, "UTF-8");
        System.setProperty("java.awt.headless", "true");
        GuiBase.setInterface(new GuiDesktop());
        FModel.initialize(null, null);
        installPolicyHooks();
        ThreatModel.installHooks();   // patch 57: counterspells and removal weigh the threat model
        // fishpond patch 68: mulligans by the hand score (HandScore.java)
        java.util.function.BiFunction<Player, Integer, Boolean> mull = HandScore::wantMulligan;
        java.util.function.BiFunction<Player, Integer, forge.game.card.CardCollectionView> tuck = HandScore::toBottom;
        try {
            forge.ai.ComputerUtil.class.getField("MULLIGAN").set(null, mull);
            forge.ai.ComputerUtil.class.getField("BOTTOM").set(null, tuck);
        } catch (ReflectiveOperationException e) { out.println("#FP-WARN no mulligan hook in this Forge build (patch 68)"); }
        Map<String, Deck> decks = new HashMap<>();
        if (args[0].equals("--queue")) { queue(decks); return; }
        String deckDir = args[0];
        out.println("#FP-READY");
        for (String line : Files.readAllLines(Paths.get(args[1]), StandardCharsets.UTF_8)) {
            if (line.isBlank() || line.startsWith("#")) continue;
            String[] f = line.split("\t");
            try {
                runGame(f, deckDir, decks, null);
            } catch (Throwable t) {
                out.println("#FP-ERROR {\"id\": " + f[0] + ", \"error\": " + js(String.valueOf(t)) + "}");
                out.println("\nGame Result: Game " + f[0] + " ended in a Draw! Took 0 ms.");
                if (t instanceof OutOfMemoryError) restart = "out of memory";
            }
            out.flush();
            if (restart != null) {
                out.println("#FP-RESTART {\"after\": " + f[0] + ", \"why\": " + js(restart) + "}");
                out.flush();
                System.exit(3);
            }
        }
        out.flush();
        System.exit(0);
    }

    /** Queue mode (`ForgeRunner --queue`, what fishpond/runner.py's pool runs): games arrive one at a time on standard input,
     *  so a free JVM takes the next game of the run or study instead of working through a list fixed at its start. A line is
     *  LOG_FILE, DECK_DIR and the plan line's fields, tab-separated; the game's whole output (Forge's own prints included) is
     *  appended to LOG_FILE, in the format the plan-file mode prints. Standard output carries only the protocol: #FP-READY
     *  once Forge is loaded, then "#FP-DONE id" after each game ("#FP-DONE id restart" when this JVM stops after it: a
     *  timeout or out of memory, as in the plan-file mode). End of input ends the JVM. */
    static void queue(Map<String, Deck> decks) throws Exception {
        PrintStream real = out, realOut = System.out, realErr = System.err;
        java.io.BufferedReader in = new java.io.BufferedReader(new java.io.InputStreamReader(System.in, StandardCharsets.UTF_8));
        real.println("#FP-READY");
        for (String line; (line = in.readLine()) != null; ) {
            if (line.isBlank()) continue;
            String[] q = line.split("\t");
            String[] f = Arrays.copyOfRange(q, 2, q.length);
            try (PrintStream log = new PrintStream(new java.io.FileOutputStream(q[0], true), true, "UTF-8")) {
                out = log; System.setOut(log); System.setErr(log);
                try {
                    runGame(f, q[1], decks, null);
                } catch (Throwable t) {
                    out.println("#FP-ERROR {\"id\": " + f[0] + ", \"error\": " + js(String.valueOf(t)) + "}");
                    out.println("\nGame Result: Game " + f[0] + " ended in a Draw! Took 0 ms.");
                    if (t instanceof OutOfMemoryError) restart = "out of memory";
                }
                if (restart != null) out.println("#FP-RESTART {\"after\": " + f[0] + ", \"why\": " + js(restart) + "}");
                out.flush();
            } finally {
                out = real; System.setOut(realOut); System.setErr(realErr);
            }
            real.println("#FP-DONE " + f[0] + (restart != null ? " restart" : ""));
            real.flush();
            if (restart != null) System.exit(3);
        }
        System.exit(0);
    }

    /** Safety net for Forge's lookahead throwing inside its own search, where the harness can't see or pause (copies of
     *  copies). The known cases are fixed in fishpond/forge_patches (docs/FORGE_ISSUES.md #2, #4); anything still thrown
     *  would end the real game, so that one decision is made again with lookahead off, logged (#FP-SIMFB, sim_decision_log),
     *  and the game goes on with lookahead back on. It should stay at zero: each one is a Forge bug to root out.
     *  Deterministic: the same seed throws at the same point. */
    static final class SimFallbacks { int n = 0; String first = null; Game game; final List<String> log = new ArrayList<>(); }

    /** The frames that say where Forge threw: from the throw point down to the AI's entry, Forge frames only. */
    static String where(Throwable e) {
        StringBuilder b = new StringBuilder();
        int k = 0;
        for (StackTraceElement el : e.getStackTrace()) {
            String c = el.getClassName();
            if (c.startsWith("ForgeRunner") || c.equals("forge.ai.PlayerControllerAi")) break;
            if (!c.startsWith("forge.")) continue;
            if (b.length() > 0) b.append(" < ");
            b.append(c.substring(6)).append('.').append(el.getMethodName()).append(':').append(el.getLineNumber());
            if (++k >= 14) break;
        }
        return b.toString();
    }

    /** LobbyPlayerAi that gives its in-game players a SafeControllerAi (a controller can only be assigned once). Forge's game
     *  copier reuses this lobby player for its copies, whose controllers rethrow so the real game's decision handles it. */
    static final class SafeLobbyPlayerAi extends forge.ai.LobbyPlayerAi {
        final SimFallbacks fb;
        final AIOption mode;
        final PilotPolicy policy;
        SafeLobbyPlayerAi(String name, Set<AIOption> opts, SimFallbacks fb, PilotPolicy policy) {
            super(name, opts);
            this.fb = fb;
            this.policy = policy;
            this.mode = opts == null || opts.isEmpty() ? null : opts.iterator().next();
        }
        SafeControllerAi controllerFor(Player p) {
            SafeControllerAi c = new SafeControllerAi(p.getGame(), p, this, fb, policy);
            c.getAi().setUseSimulation(mode);
            return c;
        }
        @Override public Player createIngamePlayer(Game game, int id) {
            Player p = new Player(getName(), game, id);
            p.setFirstController(controllerFor(p));
            return p;
        }
        @Override public forge.game.player.PlayerController createMindSlaveController(Player master, Player slave) { return controllerFor(slave); }
    }

    static final class SafeControllerAi extends PlayerControllerAi {
        final SimFallbacks fb;
        final PilotPolicy policy;
        SafeControllerAi(Game g, Player p, forge.LobbyPlayer lp, SimFallbacks fb, PilotPolicy policy) { super(g, p, lp); this.fb = fb; this.policy = policy; }

        /** Library searches: the pilot policy picks (PilotPolicy.java); Forge's pick is kept for the log and ties. With full
         *  lookahead, Forge's simulation chooses among the policy's top three instead of the whole list. */
        @Override public Card chooseSingleCardForZoneChange(ZoneType destination, List<ZoneType> origin, SpellAbility sa,
                forge.game.card.CardCollection fetchList, forge.game.player.DelayedReveal delayedReveal, String selectPrompt,
                boolean isOptional, Player decider) {
            Card pick = chooseZoneChange(destination, origin, sa, fetchList, delayedReveal, selectPrompt, isOptional, decider);
            // fishpond patch 89: a card the seat's own tutor puts into its library (Mystical Tutor, Long-Term Plans) is known
            // there; the turn plan keeps it from being shuffled away and values the draws that reach it
            Player me = getPlayer();
            if (pick != null && destination == ZoneType.Library && origin != null && origin.contains(ZoneType.Library)
                    && pick.getOwner() == me && me.getGame() == fb.game) {
                try {
                    @SuppressWarnings("unchecked") Map<Player, Card> top = (Map<Player, Card>) Class.forName("forge.ai.TurnPlan").getField("TOP").get(null);
                    top.put(me, pick);
                } catch (ReflectiveOperationException e) { /* a Forge build without patch 89 */ }
            }
            return pick;
        }

        Card chooseZoneChange(ZoneType destination, List<ZoneType> origin, SpellAbility sa,
                forge.game.card.CardCollection fetchList, forge.game.player.DelayedReveal delayedReveal, String selectPrompt,
                boolean isOptional, Player decider) {
            Player me = getPlayer();
            if (policy == null || sa == null || sa.getApi() == ApiType.Learn || !PilotPolicy.appliesToSearch(destination, origin, fetchList, decider, me))
                return super.chooseSingleCardForZoneChange(destination, origin, sa, fetchList, delayedReveal, selectPrompt, isOptional, decider);
            if (delayedReveal != null) reveal(delayedReveal);
            Card forgePick = forge.ai.ability.ChangeZoneAi.chooseCardToHiddenOriginChangeZone(destination, origin, sa, fetchList, me, decider);
            if (forgePick == null && isOptional) return null;             // Forge declines an optional search: respect it
            var ranked = policy.rank(new ArrayList<>(fetchList), me, sa, destination, forgePick);
            Card pick = ranked.get(0).getKey();
            String mode = "policy";
            Card gated = policy.commanderGate(me, ranked, forgePick);   // the user's tutor rule (hand, battlefield or top of library)
            Card ruled = policy.deckRule(sa, new ArrayList<>(fetchList));   // the user's rules for one deck (Zur's engine)
            if (ruled != null) { pick = ruled; mode = "deck-rule"; }
            else if (gated != null) { pick = gated; mode = "commander-gate"; }
            else if (getAi().usesFullSimulation()) {
                forge.game.card.CardCollection shortlist = new forge.game.card.CardCollection();
                for (int i = 0; i < Math.min(3, ranked.size()); i++) shortlist.add(ranked.get(i).getKey());
                Card sim = getAi().chooseCardToHiddenOriginChangeZone(destination, origin, sa, shortlist, me, decider);
                if (sim != null) { pick = sim; mode = "full-shortlist"; }
            }
            if (me.getGame() == fb.game) policy.note(me, sa, "search", destination, ranked, pick, forgePick, mode);
            return pick;
        }

        /** Digs (look at the top N, put some into hand or play): the pilot policy picks; other choices go to Forge. */
        @Override public <T extends forge.game.GameEntity> T chooseSingleEntityForEffect(forge.util.collect.FCollectionView<T> optionList,
                forge.game.player.DelayedReveal delayedReveal, SpellAbility sa, String title, boolean isOptional, Player targetedPlayer,
                Map<String, Object> params) {
            // a card cast from an effect (cascade, "you may cast", PlayAi.chooseSingleCard) is checked by lookahead here too;
            // a crash in it is remade without lookahead and counted, like chooseSpellAbilityToPlay (FORGE_PLAN item 7)
            T forgePick = simRetry(() -> super.chooseSingleEntityForEffect(optionList, delayedReveal, sa, title, isOptional, targetedPlayer, params));
            Player me = getPlayer();
            if (policy == null || (forgePick == null && isOptional) || !PilotPolicy.appliesToDig(sa, optionList, me)) return forgePick;
            List<Card> cands = new ArrayList<>();
            for (T o : optionList) cands.add((Card) o);
            ZoneType dest = "Battlefield".equals(sa.getParam("DestinationZone")) ? ZoneType.Battlefield : ZoneType.Hand;
            var ranked = policy.rank(cands, me, sa, dest, (Card) forgePick);
            Card pick = ranked.get(0).getKey();
            if (me.getGame() == fb.game) policy.note(me, sa, "dig", dest, ranked, pick, (Card) forgePick, "policy");
            @SuppressWarnings("unchecked") T t = (T) pick;
            return t;
        }

        /** Thrown inside Forge's lookahead, or with no stack to tell (the JVM can drop it; the runner turns that off): such a
         *  decision is remade without lookahead, and if it was a real crash the remake throws it again. */
        static boolean fromSim(Throwable t) {
            for (; t != null; t = t.getCause()) {
                if (t.getStackTrace().length == 0) return true;
                for (StackTraceElement el : t.getStackTrace()) if (el.getClassName().startsWith("forge.ai.simulation.")) return true;
            }
            return false;
        }

        @Override public List<SpellAbility> chooseSpellAbilityToPlay() {
            return simRetry(super::chooseSpellAbilityToPlay);
        }

        /** A spell an effect lets you cast (cascade, "you may cast it"): lookahead checks it in canPlayFromEffectAI before
         *  anything is played, so a crash there (GameCopier mapping a combat, 2026-10-10: 5 of 16 real-pod games) is
         *  remade without lookahead like any other decision. */
        @Override public boolean playSaFromPlayEffect(SpellAbility tgtSA) {
            return simRetry(() -> super.playSaFromPlayEffect(tgtSA));
        }

        /** Run one AI decision; if Forge's simulation code throws inside it, remake that decision with lookahead off, count it
         *  (sim_decision_fallbacks) and log where it threw. */
        <R> R simRetry(java.util.function.Supplier<R> decision) {
            try {
                return decision.get();
            } catch (RuntimeException e) {
                AiController a = getAi();
                AIOption m = a.usesFullSimulation() ? AIOption.USE_FULL_SIMULATION : a.usesHybridSimulation() ? AIOption.USE_HYBRID_SIMULATION : null;
                if (m == null || !fromSim(e) || getPlayer().getGame() != fb.game) throw e;
                fb.n++;
                if (fb.first == null) {
                    StringBuilder tr = new StringBuilder(e.toString());
                    for (StackTraceElement el : e.getStackTrace()) {
                        tr.append(" < ").append(el.getClassName().replaceAll("^forge\\.", "")).append('.').append(el.getMethodName()).append(':').append(el.getLineNumber());
                        if (tr.length() > 1200) break;
                    }
                    fb.first = tr.toString();
                }
                Game g = getPlayer().getGame();
                var ph = g.getPhaseHandler();
                StringBuilder stack = new StringBuilder();
                for (var si : g.getStack()) { if (stack.length() > 0) stack.append(" | "); stack.append(si.getSpellAbility()); }
                a.setUseSimulation(null);
                R played = null;
                try { played = decision.get(); return played; }
                finally {
                    a.setUseSimulation(m);
                    String entry = "{\"t\": " + ph.getTurn() + ", \"phase\": " + js(String.valueOf(ph.getPhase())) + ", \"seat\": " + js(getPlayer().getName())
                            + ", \"active\": " + js(ph.getPlayerTurn() == null ? "" : ph.getPlayerTurn().getName()) + ", \"mode\": " + js(m.name())
                            + ", \"stack\": " + js(stack.toString()) + ", \"exc\": " + js(String.valueOf(e)) + ", \"at\": " + js(where(e))
                            + ", \"played\": " + js(played == null || played instanceof List && ((List<?>) played).isEmpty() ? "(pass)" : String.valueOf(played)) + "}";
                    fb.log.add(entry);
                    out.println("#FP-SIMFB " + entry);
                }
            }
        }
    }

    static long heapPeakMb() {
        long b = 0;
        for (var pool : java.lang.management.ManagementFactory.getMemoryPoolMXBeans())
            if (pool.getType() == java.lang.management.MemoryType.HEAP && pool.getPeakUsage() != null) b += pool.getPeakUsage().getUsed();
        return b >> 20;
    }

    /** fallbackTrace != null: this is a replay with lookahead off after Forge's simulation code crashed on the first try. */
    /** The pilot's per-game state kept in static fields (Forge patches and the harness): plans, memos, loop counts, what was
     *  logged. Forge's players, cards and abilities compare by id and ids restart every game, so an entry left by an earlier
     *  game in this JVM answers for the new game's player or card with the same id until the garbage collector happens to drop
     *  it: of 4 baseline125_20261104 games played second or third in their JVM, 2 did not replay alone (2026-11-09; patch 120
     *  fixed two such fields by hand). Every game starts by emptying all of them. A patch that adds a static map, set or
     *  reference of per-game things adds its name here (tests/fishpond_units.py checks the patches against this list). */
    static final String[][] GAME_STATE = {
        {"forge.ai.AiController", "COMBO_FOCUS", "COMBO_STEPS", "LOOPS"},
        {"forge.ai.ComputerUtil", "COMBAT_MEMO", "MEMO_ROOT", "MEMO_STATS_BY_ROOT", "PLANNED_SAC", "putBackSa", "putBackCards", "putBackTurn"},
        {"forge.ai.ComputerUtilCard", "APPROVED", "ATTACK_MEMO", "FALLS_OFF", "LOGGED", "REMOVAL_LOGGED"},
        {"forge.ai.TurnPlan", "CACHE", "DECLINED", "FAILED", "LOGGED", "PLACED", "TOP", "cacheGame"},
        {"forge.ai.ability.ChooseCardNameAi", "DIG_CHOSEN"},
        {"forge.ai.ability.CounterAi", "LOGGED"},
        {"ThreatModel", "REAL", "CACHE", "DECK_ANSWERS", "COUNTER_SHARE", "HOLD_SINCE", "HOLDS"},
        {"HandScore", "INFO", "BAR", "DECISIONS"},
        {"SetupModel", "DECK"},
    };

    /** The game's random source. With -Dfishpond.rngTrace=DIR every draw from it is written to DIR/rng_<game id>.txt with
     *  the thread and the Forge code that asked (7 frames; -Dfishpond.rngTraceDepth=N for more): two plays of one seed that differ first differ here, at the draw one of
     *  them makes and the other doesn't (how the 2026-11-09 position-in-JVM difference was traced). Slow; one game at a time. */
    static Random rngTrace(long seed, int id) throws java.io.IOException {
        String dir = System.getProperty("fishpond.rngTrace");
        if (dir == null) return new Random(seed);
        if (rngLog != null) rngLog.close();
        rngLog = new java.io.PrintWriter(new java.io.BufferedWriter(new java.io.FileWriter(new File(dir, "rng_" + id + ".txt"))));
        return new Random(seed) {
            long n = 0;
            @Override protected int next(int bits) {
                int v = super.next(bits);
                StringBuilder sb = new StringBuilder();
                StackWalker.getInstance().walk(s -> s.filter(fr -> !fr.getClassName().startsWith("java.") && !fr.getClassName().startsWith("ForgeRunner$")
                        && !fr.getClassName().equals("forge.util.MyRandom")).limit(Integer.getInteger("fishpond.rngTraceDepth", 7)).map(fr -> fr.getClassName().replaceAll("^forge\\.", "") + "." + fr.getMethodName() + ":" + fr.getLineNumber()).toList())
                    .forEach(x -> sb.append(" < ").append(x));
                if (TRACE_IDS) sb.append(" #").append(Thread.currentThread().threadId());   // -Dfishpond.rngTraceIds=true: which thread
                synchronized (rngLog) { rngLog.println((n++) + " " + Thread.currentThread().getName().replaceAll("\\d+", "N") + " " + bits + sb); }
                return v;
            }
        };
    }
    static java.io.PrintWriter rngLog;
    static final boolean TRACE_IDS = Boolean.getBoolean("fishpond.rngTraceIds");

    /** Forge numbers abilities, triggers, static abilities, replacement effects, stack entries and games from counters that run
     *  on for the life of the JVM, and the AI walks hash sets and maps of those objects, whose order follows the numbers. So a
     *  JVM's second game considered the same plays in another order than its first and could choose differently: after any
     *  one game of another pod, baseline125_20261104 T02 game 0 cast Gwenna at action 281 where the game alone attacked
     *  (2026-11-09, traced with rngTrace and a debug AiController). Every game starts these counters where the JVM's first
     *  game found them, so a game plays the same alone, first or fiftieth in its JVM. */
    static final String[] ID_COUNTERS = {"forge.game.Game", "forge.game.spellability.SpellAbility", "forge.game.spellability.SpellAbilityStackInstance",
        "forge.game.trigger.Trigger", "forge.game.staticability.StaticAbility", "forge.game.replacement.ReplacementEffect"};
    static int[] idBase;

    static void resetIdCounters() {
        boolean first = idBase == null;
        if (first) idBase = new int[ID_COUNTERS.length];
        for (int i = 0; i < ID_COUNTERS.length; i++) {
            try {
                java.lang.reflect.Field fld = Class.forName(ID_COUNTERS[i]).getDeclaredField("maxId");
                fld.setAccessible(true);
                if (first) idBase[i] = fld.getInt(null); else fld.setInt(null, idBase[i]);
            } catch (ReflectiveOperationException | RuntimeException e) {
                out.println("#FP-WARN id counter not reset: " + ID_COUNTERS[i] + ": " + e);
            }
        }
    }

    static void resetGameState() {
        resetIdCounters();
        for (String[] row : GAME_STATE) {
            Set<String> names = new HashSet<>(Arrays.asList(row).subList(1, row.length));
            Class<?> top;
            try { top = Class.forName(row[0]); } catch (ClassNotFoundException | LinkageError e) { continue; }   // stock Forge (FISHPOND_PILOT=off)
            Deque<Class<?>> todo = new ArrayDeque<>(List.of(top));
            while (!todo.isEmpty()) {
                Class<?> c = todo.pop();
                try { todo.addAll(Arrays.asList(c.getDeclaredClasses())); } catch (LinkageError e) { /* a nested class of another build */ }
                for (java.lang.reflect.Field fld : c.getDeclaredFields()) {
                    if (!java.lang.reflect.Modifier.isStatic(fld.getModifiers()) || !names.remove(fld.getName())) continue;
                    try {
                        fld.setAccessible(true);
                        Object v = fld.get(null);
                        if (v instanceof Map<?, ?> m) m.clear();
                        else if (v instanceof Collection<?> s) s.clear();
                        else if (fld.getType() == int.class) fld.setInt(null, -1);                       // putBackTurn
                        else if (fld.getType() == java.lang.ref.WeakReference.class) fld.set(null, new java.lang.ref.WeakReference<>(null));
                        else fld.set(null, null);
                    } catch (ReflectiveOperationException | RuntimeException e) {
                        out.println("#FP-WARN per-game state not reset: " + c.getName() + "." + fld.getName() + ": " + e);
                    }
                }
            }
            if (!names.isEmpty() && (!row[0].contains(".") || !"off".equals(System.getProperty("fishpond.policy"))))
                out.println("#FP-WARN per-game state not found in " + row[0] + ": " + names);
        }
    }

    static void runGame(String[] f, String deckDir, Map<String, Deck> decks, String fallbackTrace) throws Exception {
        resetGameState();
        int id = Integer.parseInt(f[0]);
        long seed = Long.parseLong(f[1]);
        int cap = Integer.parseInt(f[2]);
        int timeout = Integer.parseInt(f[3]);
        String colors = f[4];
        boolean playOut = f[5].equals("1");
        String[] ai = f[10].split(",");
        String[] sims = f.length > 11 ? f[11].split(",") : new String[]{"off", "off", "off", "off"};
        Set<String> keys = new HashSet<>();
        if (f.length > 12) for (String k : f[12].split("\\|")) if (!k.isBlank()) keys.add(k);

        MyRandom.setRandom(rngTrace(seed, id));
        SimFallbacks fb = new SimFallbacks();
        GameRules rules = new GameRules(GameType.Commander);
        rules.setAppliedVariants(EnumSet.of(GameType.Commander));
        rules.setGamesPerMatch(1);
        List<RegisteredPlayer> players = new ArrayList<>();
        List<PilotPolicy> policies = new ArrayList<>();
        for (int i = 0; i < 4; i++) {
            String file = f[6 + i];
            // by full path: a pooled JVM plays pods whose folders hold different decks under one file name (hero0_....dck)
            Deck d = decks.computeIfAbsent(new File(deckDir, file).getPath(), k -> DeckSerializer.fromFile(new File(k)));
            RegisteredPlayer rp = RegisteredPlayer.forCommander(d);
            String profile = ai[i].equals("Default") ? "" : ai[i];
            Set<AIOption> opts = sims[i].equals("full") ? EnumSet.of(AIOption.USE_FULL_SIMULATION)
                    : sims[i].equals("hybrid") ? EnumSet.of(AIOption.USE_HYBRID_SIMULATION) : EnumSet.noneOf(AIOption.class);
            String ps = System.getProperty("fishpond.pilotSeats", "all");    // seats that get the pilot (default all)
            PilotPolicy pol = ps.equals("all") || Arrays.asList(ps.split(",")).contains(String.valueOf(i + 1)) ? PilotPolicy.load(deckDir, file) : null;
            if (pol != null) policies.add(pol);
            SafeLobbyPlayerAi lp = new SafeLobbyPlayerAi("Ai(" + (i + 1) + ")-" + d.getName(), opts, fb, pol);
            lp.setAiProfile(profile.isEmpty() ? "Default" : profile);
            rp.setPlayer(lp);
            players.add(rp);
        }
        // per-deck pilot switches from each seat's policy.json, as ';'-separated commander names: '# commander: hold'
        // ("commander_hold": Forge patch 24 doesn't rush them out) and '# mill: self' ("self_mill": patch 39)
        System.setProperty("fishpond.commanderHold", policyNames(deckDir, f, "commander_hold"));
        System.setProperty("fishpond.selfMill", policyNames(deckDir, f, "self_mill"));
        Match match = new Match(rules, players, "Fishpond");
        Game game = match.createGame();
        game.setNoGUIUser();
        fb.game = game;
        // Forge's AI gives up on a decision after Game.AI_TIMEOUT seconds (5, no setter). A timeout makes the result depend on
        // machine load, so raise it (-Dfishpond.aiTimeout, default 120); any timeout left is counted by the log parser.
        try {
            java.lang.reflect.Field fld = Game.class.getDeclaredField("AI_TIMEOUT");
            fld.setAccessible(true);
            fld.setInt(game, Integer.getInteger("fishpond.aiTimeout", 120));
        } catch (Exception e) {
            out.println("#FP-WARN could not raise the AI timeout: " + e);
        }
        Player hero = null;
        for (Player p : game.getPlayers()) if (p.getName().startsWith("Ai(1)-")) hero = p;
        Map<String, String> simOn = new TreeMap<>();      // what the controllers actually run, per seat
        for (Player p : game.getPlayers()) {
            String seat = p.getName().replaceAll("^Ai\\((\\d+)\\).*", "$1"), m = "?";
            if (p.getController() instanceof PlayerControllerAi pc)
                m = pc.getAi().usesFullSimulation() ? "full" : pc.getAi().usesHybridSimulation() ? "hybrid" : "off";
            simOn.put(seat, m);
        }
        ThreatModel.register(game);   // patch 57's hooks answer for this game, not for the lookahead's copies of it
        Watcher w = new Watcher(game, hero, cap, colors, playOut);
        w.keys = keys;
        String wl = System.getProperty("fishpond.winLines");     // win-line audit (fishpond/win_lines.txt)
        if (wl != null && !wl.isEmpty()) w.lines = new LineTracker(game, new File(wl));
        if (!"false".equals(System.getProperty("fishpond.threatLog"))) w.threat = new ThreatModel(game);
        for (Player p : game.getPlayers())
            if (p.getController() instanceof PlayerControllerAi pc) {
                AiControllerSim m = pc.getAi().usesFullSimulation() ? AiControllerSim.FULL : pc.getAi().usesHybridSimulation() ? AiControllerSim.HYBRID : null;
                if (m != null) w.simmers.put(pc, m);
            }
        game.subscribeToEvents(w);

        for (var pool : java.lang.management.ManagementFactory.getMemoryPoolMXBeans())   // peak heap per game, for sizing -Xmx
            if (pool.getType() == java.lang.management.MemoryType.HEAP) pool.resetPeakUsage();
        long t0 = System.currentTimeMillis();
        ExecutorService ex = Executors.newSingleThreadExecutor();
        Future<?> fut = ex.submit(() -> match.startGame(game));
        try {
            fut.get(timeout, TimeUnit.SECONDS);
        } catch (TimeoutException e) {
            w.halt("timeout");
            fut.cancel(true);
            restart = "timeout";
        } catch (ExecutionException e) {
            w.halt("error: " + e.getCause());
            if (e.getCause() instanceof OutOfMemoryError) restart = "out of memory";
            StringBuilder tr = new StringBuilder();
            for (StackTraceElement el : e.getCause().getStackTrace()) {
                if (tr.length() > 0) tr.append(" < ");
                tr.append(el.getClassName().replaceAll("^forge\\.", "")).append('.').append(el.getMethodName()).append(':').append(el.getLineNumber());
                if (tr.length() > 1500) break;
            }
            w.trace = tr.toString();
            if (w.trace.contains("ai.simulation")) {    // what the lookahead's game copy couldn't map
                Set<Player> in = new HashSet<>(game.getPlayers());
                Throwable cause = e.getCause();
                out.println("#FP-DIAG crash " + cause.getClass().getName() + ": " + cause.getMessage() + " | stack depth " + cause.getStackTrace().length);
                out.println("#FP-DIAG crash turn " + game.getPhaseHandler().getTurn() + " " + game.getPhaseHandler().getPhase()
                        + " | in game " + in.size() + "/" + game.getRegisteredPlayers().size()
                        + " | lost " + game.getRegisteredPlayers().stream().filter(p -> !in.contains(p)).map(Player::getName).toList());
                for (Card c : game.getCardsInGame())
                    if (!in.contains(c.getOwner()) || !in.contains(c.getController()))
                        out.println("#FP-DIAG orphan " + c + " zone " + c.getZone() + " owner " + c.getOwner().getName() + " controller " + c.getController().getName());
                var cb = game.getPhaseHandler().getCombat();
                if (cb != null) {
                    out.println("#FP-DIAG combat defenders " + cb.getDefenders() + " attackers " + cb.getAttackers() + " blockers " + cb.getAllBlockers());
                    List<Card> cs = new ArrayList<>(cb.getAttackers()); cs.addAll(cb.getAllBlockers());
                    for (var d : cb.getDefenders()) if (d instanceof Card c) cs.add(c);
                    for (Card a : cb.getAttackers()) if (cb.getDefenderByAttacker(a) instanceof Card c) cs.add(c);
                    for (Card c : cs) out.println("#FP-DIAG combat card " + c + " zone " + c.getZone() + " live " + (c.getZone() != null && game.findById(c.getId()) == c));
                }
            }
        }
        ex.shutdownNow();
        if (!game.isGameOver()) game.setGameOver(GameEndReason.Draw);
        long ms = System.currentTimeMillis() - t0;
        if (w.trace != null && w.trace.contains("ai.simulation") && fallbackTrace == null && !w.simmers.isEmpty()) {
            String[] g = f.clone();                     // Forge's lookahead crashed: replay this game (same seed) without it
            g[11] = "off,off,off,off";
            release(game);
            runGame(g, deckDir, decks, w.trace);
            return;
        }

        List<GameLogEntry> log = game.getGameLog().getLogEntries(null);
        Collections.reverse(log);
        for (GameLogEntry e : log) out.println(e);
        for (String s : w.snaps) out.println("#FP-SNAP " + s);
        for (String s : w.tutors) out.println("#FP-TUTOR " + s);
        w.flushAllHeld();
        for (String s : w.held) out.println("#FP-HELD " + s);
        for (String s : w.seq) out.println("#FP-SEQ " + s);           // sequencing meter, one per seat and own turn
        for (String s : w.boards) out.println("#FP-BOARD " + s);
        for (String s : w.moves) out.println("#FP-MOVE " + s);        // cards a resolving spell or ability moved (the game page)      // every seat's board at the end of each turn (the game page)
        for (String s : w.setup) out.println("#FP-SETUP " + s);       // setup cards per deck (SetupModel), made at the first turn
        for (PilotPolicy pol : policies) for (String s : pol.log) out.println("#FP-POLICY " + s);
        for (var p : game.getRegisteredPlayers())   // the seat's repeatable engines, declared and found (PilotPolicy.loops)
            if (p.getController() instanceof SafeControllerAi sc && sc.policy != null) {
                try { sc.policy.loops(p); } catch (RuntimeException e) { /* none */ }
                if (sc.policy.loopsLine != null) out.println("#FP-LOOPS " + sc.policy.loopsLine);
            }
        for (PilotPolicy pol : policies)    // patch 54's cast ordering: candidate answers by level (none, feeds, turns on, combo)
            out.println("#FP-CASTPLAN {\"deck\": " + js(pol.in.deck == null ? "" : pol.in.deck) + ", \"levels\": " + Arrays.toString(pol.castHits) + "}");
        if (w.lines != null) {
            List<Player> won = new ArrayList<>();
            for (Player p : game.getRegisteredPlayers()) if (p.getOutcome() != null && p.getOutcome().hasWon()) won.add(p);
            for (String s : w.lines.finish(w.stop == null && won.size() == 1 ? won.get(0) : null)) out.println("#FP-LINE " + s);
        }
        if (w.threat != null) for (String s : w.threat.log) out.println("#FP-THREAT " + s);
        Set<String> holds = ThreatModel.HOLDS.remove(game);     // patch 58: spells refused to keep mana up for an answer
        if (holds != null) for (String s : holds) out.println("#FP-HOLD " + s);
        StringBuilder end = new StringBuilder("{\"id\": " + id + ", \"seed\": " + seed + ", \"stop\": " + js(w.stop == null ? "natural" : w.stop)
                + ", \"ms\": " + ms + ", \"hero_turns\": " + w.heroTurns + ", \"global_turns\": " + w.globalTurns
                + (w.trace != null ? ", \"trace\": " + js(w.trace) : "")
                + (fallbackTrace != null ? ", \"sim_fallback\": " + js(fallbackTrace) : "")
                + ", \"sim_decision_fallbacks\": " + fb.n + (fb.first != null ? ", \"sim_decision_trace\": " + js(fb.first) : "")
                + ", \"sim_decision_log\": [" + String.join(", ", fb.log) + "]"
                + ", \"heap_peak_mb\": " + heapPeakMb() + ", \"heap_max_mb\": " + (Runtime.getRuntime().maxMemory() >> 20)
                + ", \"sim_paused_turns\": " + w.pausedTurns + ", \"sim_pauses\": " + w.pauses
                + ", \"sim_pause_why\": {" + String.join(", ", w.pauseWhy.entrySet().stream().map(x -> js(x.getKey()) + ": " + x.getValue()).toList()) + "}"
                + ", \"policy\": " + PilotPolicy.ON + ", \"policy_seats\": " + policies.size()
                + ", \"sim\": {" + String.join(", ", simOn.entrySet().stream().map(x -> "\"" + x.getKey() + "\": " + js(x.getValue())).toList()) + "}"
                + ", \"players\": {");
        String winner = null;
        int k = 0;
        for (Player p : game.getRegisteredPlayers()) {
            PlayerOutcome o = p.getOutcome();
            String seat = p.getName().replaceAll("^Ai\\((\\d+)\\).*", "$1");
            if (k++ > 0) end.append(", ");
            end.append("\"").append(seat).append("\": {\"name\": ").append(js(p.getName()))
               .append(", \"outcome\": ").append(js(o == null ? "none" : o.toString()))
               .append(", \"loss\": ").append(js(o == null || o.lossState == null ? "" : o.lossState.name()))
               .append(", \"alt\": ").append(js(o == null || o.altWinSourceName == null ? "" : o.altWinSourceName))
               .append(", \"spell\": ").append(js(o == null || o.loseConditionSpell == null ? "" : o.loseConditionSpell))
               .append(", \"life\": ").append(p.getLife()).append(", \"poison\": ").append(p.getPoisonCounters()).append("}");
            if (o != null && o.hasWon() && w.stop == null) winner = p.getName();
        }
        end.append("}, \"hand\": [");
        List<String> hand = new ArrayList<>();
        if (hero.hasLost()) hand = w.lastHand;
        else for (Card c : hero.getCardsIn(ZoneType.Hand)) hand.add(c.getName());
        for (int h = 0; h < hand.size(); h++) end.append(h > 0 ? ", " : "").append(js(hand.get(h)));
        end.append("], \"lib\": ").append(hero.hasLost() ? w.lastLib : hero.getCardsIn(ZoneType.Library).size()).append("}");
        if (rngLog != null) synchronized (rngLog) { rngLog.flush(); }
        out.println("#FP-END " + end);
        if (winner != null && !game.getOutcome().isDraw()) out.println("\nGame Result: Game " + id + " ended in " + ms + " ms. " + winner + " has won!");
        else out.println("\nGame Result: Game " + id + " ended in a Draw! Took " + ms + " ms.");
        release(game);
    }

    /** The harness's per-game maps let go of a finished game (ThreatModel.release); Forge patch 67 does the same for the AI's. */
    static void release(Game game) {
        ThreatModel.release(game);
        SetupModel.release(game);
    }

    static String policyNames(String deckDir, String[] f, String key) throws java.io.IOException {
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < 4; i++) {
            File pf = new File(deckDir, f[6 + i] + ".policy.json");
            if (!pf.exists()) continue;
            java.util.regex.Matcher m = java.util.regex.Pattern.compile("\"" + key + "\"\\s*:\\s*\\[(.*?)\\]", java.util.regex.Pattern.DOTALL)
                    .matcher(new String(java.nio.file.Files.readAllBytes(pf.toPath()), java.nio.charset.StandardCharsets.UTF_8));
            if (!m.find()) continue;
            java.util.regex.Matcher n = java.util.regex.Pattern.compile("\"([^\"]*)\"").matcher(m.group(1));
            while (n.find()) out.append(out.length() > 0 ? ";" : "").append(n.group(1));
        }
        return out.toString();
    }

    static String js(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') b.append('\\').append(c);
            else if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
            else b.append(c);
        }
        return b.append('"').toString();
    }

    public static class Watcher {
        final Game g; final Player hero; final int cap; final String colors; final boolean playOut;
        int heroTurns = 0, globalTurns = 0, afterDeath = 0;
        int discarded = 0, recurred = 0;                // the hero's cards: hand -> graveyard; graveyard -> hand/battlefield/stack
        List<String> lastHand = new ArrayList<>();      // the hero's hand at the latest phase it was alive (a dead player's cards leave)
        Set<String> keys = new HashSet<>();
        final List<String> tutors = new ArrayList<>();  // the hero's library searches and digs that put a card into hand or play
        int lastLib = 0;
        volatile String stop = null;
        String trace = null;                            // Java stack of a crash inside Forge, for the report
        // Forge's lookahead copies the game (ai.simulation.GameCopier), and in Forge 2.0.15 the copy crashes on a prepared card
        // (its "may cast a copy" permission crashes StaticAbilityContinuous), so lookahead is paused while one is on the
        // battlefield (docs/FORGE_ISSUES.md #1). The copier's other crashes are fixed in fishpond/forge_patches (#2).
        final Map<PlayerControllerAi, AiControllerSim> simmers = new HashMap<>();
        boolean paused = false;
        int pauses = 0, pausedTurns = 0;
        final Map<String, Integer> pauseWhy = new TreeMap<>();

        // A board of hundreds of permanents makes every lookahead copy slow: Lumra's Scute Swarm doubling itself and Xyris's
        // Snakes into Niv's per-creature lifegain each ran a game to the 30-minute limit (study150_20261015_p53 V05 g8,
        // V06 g4; p51 V06 g11). Lookahead pauses while the battlefield holds SIM_BOARD_CAP permanents or more and resumes
        // below 80% of it; decisions meanwhile use Forge's own rules, as during a prepared-card pause.
        static final int SIM_BOARD_CAP = Integer.getInteger("fishpond.simBoardCap", 150);

        String unsafeForSim() {
            int perms = 0;
            for (Player p : g.getPlayers())
                for (Card c : p.getCardsIn(ZoneType.Battlefield)) { if (c.isPrepared()) return "prepared"; perms++; }
            if (perms >= (paused && boardPause ? SIM_BOARD_CAP * 4 / 5 : SIM_BOARD_CAP)) { boardPause = true; return "board"; }
            boardPause = false;
            return null;
        }
        boolean boardPause = false;

        void checkSimSafe() {
            if (simmers.isEmpty()) return;
            String why = unsafeForSim();
            boolean any = why != null;
            if (any == paused) return;
            paused = any;
            if (any) { pauses++; pauseWhy.merge(why, 1, Integer::sum); }
            for (Map.Entry<PlayerControllerAi, AiControllerSim> e : simmers.entrySet())
                e.getKey().getAi().setUseSimulation(any ? null : e.getValue().option);
        }
        final List<String> snaps = new ArrayList<>();
        final List<String> boards = new ArrayList<>();

        /** Every seat's board at the end of the current turn, for the game page (fishpond/gamepage.py): life, cards in hand,
         *  library and graveyard, lands, creatures (name, power/toughness, tapped, what's attached; tokens grouped), other
         *  permanents, each commander's zone and casts, and the commander damage the seat has taken. Read only: nothing here
         *  changes the game or draws a random number. */
        void board() {
            StringBuilder sb = new StringBuilder("{\"t\": " + globalTurns + ", \"seats\": {");
            boolean firstSeat = true;
            for (Player p : g.getRegisteredPlayers()) {
                if (!firstSeat) sb.append(", ");
                firstSeat = false;
                sb.append(js(ThreatModel.seat(p))).append(": {\"life\": ").append(p.getLife())
                  .append(", \"out\": ").append(p.hasLost())
                  .append(", \"hand\": ").append(p.getCardsIn(ZoneType.Hand).size())
                  .append(", \"lib\": ").append(p.getCardsIn(ZoneType.Library).size())
                  .append(", \"gy\": ").append(p.getCardsIn(ZoneType.Graveyard).size())
                  .append(", \"poison\": ").append(p.getPoisonCounters());
                int lands = 0;
                Map<String, int[]> tokens = new LinkedHashMap<>();
                List<String> creatures = new ArrayList<>(), others = new ArrayList<>();
                for (Card c : p.getCardsIn(ZoneType.Battlefield)) {
                    if (c.isLand() && !c.isCreature()) { lands++; continue; }
                    if (c.isCreature()) {
                        String name = c.isFaceDown() ? "Face-down creature" : c.getName();
                        if (c.isToken() && c.getAttachedCards().isEmpty()) {
                            int[] k = tokens.computeIfAbsent(name + "|" + c.getNetPower() + "|" + c.getNetToughness(), x -> new int[2]);
                            k[0]++;
                            if (c.isTapped()) k[1]++;
                            continue;
                        }
                        StringBuilder cb = new StringBuilder("{\"n\": " + js(name) + ", \"p\": " + c.getNetPower() + ", \"t\": " + c.getNetToughness());
                        if (c.isTapped()) cb.append(", \"tap\": true");
                        if (c.isToken()) cb.append(", \"tok\": true");
                        if (c.isCommander()) cb.append(", \"cmd\": true");
                        if (!c.getAttachedCards().isEmpty()) {
                            List<String> at = new ArrayList<>();
                            for (Card a : c.getAttachedCards()) at.add(js(a.getName()));
                            cb.append(", \"att\": [").append(String.join(", ", at)).append("]");
                        }
                        creatures.add(cb.append("}").toString());
                    } else if (!c.isAttachedToEntity() || c.isEquipment() && !c.isEquipping()) {
                        String name = c.isFaceDown() ? "Face-down permanent" : c.getName();
                        others.add(js(name + (c.isPlaneswalker() ? " (" + c.getCurrentLoyalty() + ")" : "")));
                    }
                }
                for (Map.Entry<String, int[]> e : tokens.entrySet()) {
                    String[] k = e.getKey().split("\\|");
                    creatures.add("{\"n\": " + js(k[0]) + ", \"p\": " + k[1] + ", \"t\": " + k[2] + ", \"tok\": true, \"x\": " + e.getValue()[0]
                            + (e.getValue()[1] > 0 ? ", \"tapped\": " + e.getValue()[1] : "") + "}");
                }
                sb.append(", \"lands\": ").append(lands).append(", \"creatures\": [").append(String.join(", ", creatures))
                  .append("], \"other\": [").append(String.join(", ", others)).append("]");
                List<String> cmds = new ArrayList<>();
                for (Card c : p.getCommanders()) {
                    // the commander list keeps an older object of the card (Forge makes a new one on each zone change): find where
                    // the card is now by name, in the zones a commander goes to
                    String zone = "?";
                    for (ZoneType z : new ZoneType[] {ZoneType.Battlefield, ZoneType.Command, ZoneType.Stack, ZoneType.Graveyard, ZoneType.Exile, ZoneType.Hand, ZoneType.Library}) {
                        boolean here = false;
                        for (Card x : z == ZoneType.Stack ? g.getCardsIn(ZoneType.Stack) : p.getCardsIn(z))
                            if (x.getName().equals(c.getName()) && x.getOwner() == p) { here = true; break; }
                        if (here) { zone = z.name(); break; }
                    }
                    cmds.add("{\"n\": " + js(c.getName()) + ", \"zone\": " + js(zone) + ", \"casts\": " + p.getCommanderCast(c) + "}");
                }
                sb.append(", \"cmd\": [").append(String.join(", ", cmds)).append("]");
                List<String> dmg = new ArrayList<>();
                for (Map.Entry<Card, Integer> e : p.getCommanderDamage())
                    if (e.getValue() > 0) dmg.add(js(e.getKey().getName()) + ": " + e.getValue());
                sb.append(", \"cmd_dmg\": {").append(String.join(", ", dmg)).append("}}");
            }
            boards.add(sb.append("}}").toString());
        }
        LineTracker lines;                              // win-line audit, null when off
        ThreatModel threat;                             // threat assessment log (phase 1), null when off
        final long t0 = System.currentTimeMillis();

        Watcher(Game g, Player hero, int cap, String colors, boolean playOut) {
            this.g = g; this.hero = hero; this.cap = cap; this.colors = colors; this.playOut = playOut;
        }

        synchronized void halt(String why) {
            if (stop != null) return;
            stop = why;
            if (!g.isGameOver()) g.setGameOver(GameEndReason.Draw);
        }

        @Subscribe public void onTurn(GameEventTurnBegan e) {
            globalTurns++;
            if (globalTurns == 1)    // every deck still whole (an eliminated player's cards leave the game)
                for (Player q : g.getRegisteredPlayers())
                    setup.add("{\"seat\": \"" + q.getName().replaceAll("^Ai\\((\\d+)\\).*", "$1") + "\", \"cards\": " + js(SetupModel.table(q)) + "}");
            out.println("#FP-TURN " + globalTurns + " " + (System.currentTimeMillis() - t0) / 1000 + "s");   // progress, for watching slow games
            Player p = g.getPhaseHandler().getPlayerTurn();
            if (paused && p == hero) pausedTurns++;
            if (hero.hasLost()) {
                if (!playOut) halt("hero_lost");
                else if (++afterDeath > 4 * cap) halt("cap_after_death");
                return;
            }
            if (p == hero) heroTurns++;
            else if (heroTurns >= cap) halt("cap");
        }

        // Dead-card meter, every seat: a nonland card in hand that its owner could cast at the start of their first main
        // phase (mana, timing and targets; this turn's land drop not counted) and still held at their cleanup is "held"
        // that turn ("unspent" when its cost could still be paid at cleanup: the mana went unused, not to other plays).
        // Consecutive held turns of one card are one streak, printed as #FP-HELD after the game.
        final Map<Player, Map<Integer, Card>> castableAtMain = new HashMap<>();
        final Map<Player, Integer> seatTurns = new HashMap<>();
        final Map<Integer, int[]> heldRun = new HashMap<>();     // card id -> {first held turn, held turns, last held turn, turns with its mana unused}
        final Map<Integer, Player> heldOwner = new HashMap<>();
        final Map<Integer, Card> heldCard = new HashMap<>();
        final List<String> held = new ArrayList<>();

        static boolean castableNow(Card c, Player p) {
            if (c.isLand()) return false;
            for (SpellAbility sp : c.getSpells()) {
                try {
                    sp.setActivatingPlayer(p);
                    if (!sp.canPlay()) continue;
                    if (sp.usesTargeting() && !sp.getTargetRestrictions().hasCandidates(sp)) continue;
                    if (ComputerUtilMana.canPayManaCost(sp, p, xExtra(sp), false)) return true;
                } catch (Throwable t) { /* a card whose check throws counts as not castable */ }
            }
            return false;
        }

        /** An X spell counts only with mana for X = 1 (Walking Ballista for 0 isn't a play). */
        static int xExtra(SpellAbility sp) {
            return sp.getPayCosts() != null && sp.getPayCosts().hasXInAnyCostPart() ? 1 : 0;
        }

        void heldMain(Player p) {
            int t = seatTurns.merge(p, 1, Integer::sum);
            Map<Integer, Card> now = new HashMap<>();
            for (Card c : p.getCardsIn(ZoneType.Hand)) if (castableNow(c, p)) now.put(c.getId(), c);
            castableAtMain.put(p, now);
            seqStart.put(p, new int[] {t, usableMana(p), p.getCardsIn(ZoneType.Hand).size()});
        }

        /** Sequencing meter (docs/SEQUENCING.md): one record per seat and own turn, written at its cleanup: the mana it had at
         *  main 1, the mana left unused, spells cast, whether a land was played, and the castable cards still in hand. */
        final Map<Player, int[]> seqStart = new HashMap<>();
        final List<String> seq = new ArrayList<>();
        final List<String> setup = new ArrayList<>();

        void seqEnd(Player p) {
            int[] st = seqStart.remove(p);
            if (st == null) return;
            List<String> left = new ArrayList<>();
            for (Card c : p.getCardsIn(ZoneType.Hand)) if (!c.isLand() && payableNow(c, p)) left.add(c.getName());
            Card cmd = null;
            for (Card c : p.getCommanders()) { cmd = c; break; }
            String seat = p.getName().replaceAll("^Ai\\((\\d+)\\).*", "$1");
            StringBuilder sb = new StringBuilder("{\"seat\": \"" + seat + "\", \"turn\": " + st[0] + ", \"mana\": " + st[1] + ", \"left\": " + usableMana(p)
                    + ", \"cast\": " + p.getSpellsCastThisTurn() + ", \"land\": " + (p.getLandsPlayedThisTurn() > 0) + ", \"hand\": " + st[2]
                    + ", \"cmd_out\": " + (cmd != null && cmd.isInZone(ZoneType.Battlefield)) + ", \"castable_left\": [");
            for (int i = 0; i < left.size() && i < 8; i++) sb.append(i > 0 ? ", " : "").append(js(left.get(i)));
            seq.add(sb.append("]}").toString());
        }

        /** Its mana cost could still be paid now (timing aside): at cleanup, the seat left that much mana unused. */
        /** Its cost could be paid now, timing aside (it's asked at cleanup), and the player hasn't used up a spell limit: under
         *  Rule of Law a held card isn't "unspent" mana once the turn's one spell is cast. The payment check runs first and
         *  for every card as before: canPayManaCost isn't free of side effects, and skipping it changed later play on the
         *  same seed (2026-10-30), so the limit is applied after it. */
        static boolean payableNow(Card c, Player p) {
            boolean payable = false;
            for (SpellAbility sp : c.getSpells()) {
                try {
                    sp.setActivatingPlayer(p);
                    if (ComputerUtilMana.canPayManaCost(sp, p, xExtra(sp), false)) { payable = true; break; }
                } catch (Throwable t) { /* counts as not payable */ }
            }
            return payable && !spellLimitReached(p);
        }

        /** Cards whose static limits every spell a player casts each turn (Forge 2.0.15's card pool: CantBeCast, ValidCard$ Card,
         *  a NumLimitEachTurn) -> whom it limits: "each" player, its controller ("you") or the controller's opponents.
         *  Typed limits (Deafening Silence, Ethersworn Canonist) and a cursed player's (Curse of Exhaustion) aren't here. */
        static final Map<String, Object[]> SPELL_LIMITS = new HashMap<>();
        static {
            for (String n : new String[] {"Rule of Law", "Archon of Emeria", "Eidolon of Rhetoric", "Arcane Laboratory", "High Noon",
                    "Mine, Mine, Mine!"}) SPELL_LIMITS.put(n, new Object[] {"each", 1});
            for (String n : new String[] {"Colfenor's Plans", "Moderation", "Yawgmoth's Agenda"}) SPELL_LIMITS.put(n, new Object[] {"you", 1});
            SPELL_LIMITS.put("Fires of Invention", new Object[] {"you", 2});
            SPELL_LIMITS.put("I Bask in Your Silent Awe", new Object[] {"opponents", 1});
        }

        /** p has cast as many spells this turn as a spell limit on the battlefield allows. By card name: names and zones only,
         *  so the meter adds no calls into the rules engine (a skipped one changed later play on the seed). */
        static boolean spellLimitReached(Player p) {
            int cast = p.getSpellsCastThisTurn();
            if (cast == 0) return false;
            for (Card src : p.getGame().getCardsIn(ZoneType.Battlefield)) {
                Object[] lim = SPELL_LIMITS.get(src.getName());
                if (lim == null || cast < (Integer) lim[1]) continue;
                boolean mine = src.getController() == p;
                if ("each".equals(lim[0]) || ("you".equals(lim[0]) == mine)) return true;
            }
            return false;
        }

        void heldEnd(Player p) {
            Map<Integer, Card> now = castableAtMain.remove(p);
            if (now == null) return;
            int t = seatTurns.getOrDefault(p, 0);
            Set<Integer> inHand = new HashSet<>();
            for (Card c : p.getCardsIn(ZoneType.Hand)) inHand.add(c.getId());
            for (Map.Entry<Integer, Card> x : now.entrySet()) {
                if (!inHand.contains(x.getKey())) continue;
                int unspent = payableNow(x.getValue(), p) ? 1 : 0;
                int[] r = heldRun.get(x.getKey());
                if (r != null && r[2] == t - 1) { r[1]++; r[2] = t; r[3] += unspent; continue; }
                if (r != null) flushHeld(x.getKey());
                heldRun.put(x.getKey(), new int[] {t, 1, t, unspent});
                heldOwner.put(x.getKey(), p); heldCard.put(x.getKey(), x.getValue());
            }
            for (Integer id : new ArrayList<>(heldRun.keySet()))    // this seat's streaks that didn't continue this turn end here
                if (heldOwner.get(id) == p && heldRun.get(id)[2] != t) flushHeld(id);
        }

        void flushHeld(int id) {
            int[] r = heldRun.remove(id);
            Player p = heldOwner.remove(id);
            Card c = heldCard.remove(id);
            if (r == null || r[1] < 2) return;                      // single turns aren't printed (the meter counts 3+)
            String seat = p.getName().replaceAll("^Ai\\((\\d+)\\).*", "$1");
            held.add("{\"seat\": \"" + seat + "\", \"card\": " + js(c.getName()) + ", \"from\": " + r[0] + ", \"turns\": " + r[1] + ", \"unspent\": " + r[3]
                    + ", \"instant\": " + (c.isInstant() || c.hasKeyword(forge.game.keyword.Keyword.FLASH)) + ", \"cmc\": " + c.getCMC() + "}");
        }

        void flushAllHeld() { for (Integer id : new ArrayList<>(heldRun.keySet())) flushHeld(id); }

        /** Mana the player can make now without conditions: Forge's estimate minus abilities whose mana is restricted (Castle
         *  Garenbrig's six counts as none), with a choice of colors counted once (Command Tower's "Combo" made it two). */
        static int usableMana(Player p) {
            int total = p.getManaPool().totalMana();
            boolean free = false;
            for (Card src : p.getCardsIn(ZoneType.Battlefield)) {
                int best = 0;
                for (SpellAbility ma : src.getManaAbilities()) {
                    try {
                        ma.setActivatingPlayer(p);
                        AbilityManaPart mp = ma.getManaPart();
                        if (mp == null || !mp.getManaRestrictions().isEmpty() || !ma.canPlay()) continue;
                        int cost = ma.getPayCosts().getCostMana() != null ? ma.getPayCosts().getCostMana().convertAmount() : 0;
                        String prod = ma.getParamOrDefault("Produced", "");
                        int kinds = prod.startsWith("Combo") || prod.isEmpty() ? 1 : prod.split(" ").length;
                        int made = kinds * forge.game.ability.AbilityUtils.calculateAmount(src, ma.getParamOrDefault("Amount", "1"), ma) - cost;
                        if (cost == 0) free = true;
                        best = Math.max(best, made);
                    } catch (Throwable t) { /* skip an ability whose check throws */ }
                }
                total += best;
            }
            return free ? total : p.getManaPool().totalMana();      // only mana-costed sources: none can start (as Forge assumes)
        }

        @Subscribe public void onPhase(GameEventTurnPhase e) {
            Player turnOf = g.getPhaseHandler().getPlayerTurn();
            if (stop == null && turnOf != null && !turnOf.hasLost()) {
                if (e.phase() == PhaseType.MAIN1) {
                    heldMain(turnOf);
                    if (lines != null) lines.check(turnOf, seatTurns.getOrDefault(turnOf, 0));
                    if (threat != null) { try { threat.check(globalTurns, turnOf); } catch (RuntimeException ex) { /* logging only */ } }
                }
                else if (e.phase() == PhaseType.CLEANUP) {
                    seqEnd(turnOf); heldEnd(turnOf);
                    try { board(); } catch (RuntimeException ex) { /* logging only */ }
                }
            }
            if (stop == null && !hero.hasLost()) {
                lastHand = new ArrayList<>();
                for (Card c : hero.getCardsIn(ZoneType.Hand)) lastHand.add(c.getName());
                lastLib = hero.getCardsIn(ZoneType.Library).size();
            }
            if (stop != null || g.getPhaseHandler().getPlayerTurn() != hero || hero.hasLost()) return;
            if (e.phase() == PhaseType.MAIN1) snap("main");
            else if (e.phase() == PhaseType.CLEANUP) snap("end");
        }

        @Subscribe public void onZone(GameEventCardChangeZone e) {
            try { move(e); } catch (RuntimeException ex) { /* logging only */ }
            if (e.from() == null || e.to() == null || e.from().player() == null || !e.from().player().equals(hero.getView())) return;
            ZoneType f = e.from().zoneType(), t = e.to().zoneType();
            if (f == ZoneType.Library && (t == ZoneType.Hand || t == ZoneType.Battlefield)) tutor(e, t);
            if (f == ZoneType.Hand && t == ZoneType.Graveyard) discarded++;
            else if (f == ZoneType.Graveyard && (t == ZoneType.Hand || t == ZoneType.Battlefield || t == ZoneType.Stack)) recurred++;
        }

        /** A card left the hero's library for hand or play while a library search or dig resolved (draws don't count). */
        final List<String> moves = new ArrayList<>();

        /** #FP-MOVE, every seat (the game page): a card a resolving spell or ability moves from the library to hand or the
         *  battlefield (a search or a dig: tutors, typecycling, Zur's attack trigger), from hand to the battlefield (Show and
         *  Tell, Sneak Attack) or from the graveyard to hand or the battlefield (reanimation, regrowth). Draws and casts aren't
         *  moves of this kind. Read only. */
        void move(GameEventCardChangeZone e) {
            if (e.from() == null || e.to() == null || stop != null || !g.getStack().isResolving()) return;
            ZoneType f = e.from().zoneType(), t = e.to().zoneType();
            boolean want = f == ZoneType.Library && (t == ZoneType.Hand || t == ZoneType.Battlefield)
                    || f == ZoneType.Hand && t == ZoneType.Battlefield
                    || f == ZoneType.Graveyard && (t == ZoneType.Hand || t == ZoneType.Battlefield);
            if (!want) return;
            SpellAbility sa = resolving();
            if (sa == null) return;
            boolean moving = false;   // a part of it moves cards from that zone (not a draw: Valakut Awakening bottoms, then draws)
            for (SpellAbility x = sa; x != null && !moving; x = x.getSubAbility()) {
                ApiType a = x.getApi();
                if (a == ApiType.ChangeZone || a == ApiType.ChangeZoneAll) moving = x.getParamOrDefault("Origin", "").contains(f.name());
                else if (a == ApiType.Dig || a == ApiType.DigUntil) moving = f == ZoneType.Library;
            }
            if (!moving) return;
            Card c = g.findById(e.card().getId());
            Card src = sa.getHostCard();
            Player owner = c != null ? c.getOwner() : null;
            Player by = sa.getActivatingPlayer();
            moves.add("{\"t\": " + globalTurns + ", \"seat\": " + js(owner == null ? "?" : ThreatModel.seat(owner))
                    + ", \"by\": " + js(by == null ? "?" : ThreatModel.seat(by))
                    + ", \"src\": " + js(src == null ? "?" : src.getName()) + ", \"trigger\": " + sa.isTrigger()
                    + ", \"card\": " + js(c != null ? c.getName() : e.card().getCurrentState().getName())
                    + ", \"from\": \"" + f.name() + "\", \"to\": \"" + t.name() + "\"}");
        }

        /** MagicStack.curResolvingCard (private; set for the whole resolution, cleared after it). */
        static final java.lang.reflect.Field RESOLVING_CARD;
        static {
            java.lang.reflect.Field f = null;
            try {
                f = forge.game.zone.MagicStack.class.getDeclaredField("curResolvingCard");
                f.setAccessible(true);
            } catch (Exception ex) { /* no fallback below: the stack top only */ }
            RESOLVING_CARD = f;
        }

        /** The spell or ability resolving now, or null. Usually the stack's top, but a spell that leaves the stack partway
         *  through (Sphinx's Approach exiles itself, then searches) is gone from it: the top is then empty or the item below,
         *  so the resolving card's own spell is used instead (Baral run 2026-10-30: the empty stack threw here, and every
         *  Approach fetch went unrecorded). */
        SpellAbility resolving() {
            forge.game.zone.MagicStack st = g.getStack();
            if (!st.isResolving()) return null;
            SpellAbility top = st.isEmpty() ? null : st.peekAbility();
            if (top != null && st.isResolving(top.getHostCard())) return top;
            try {
                Card host = RESOLVING_CARD == null ? null : (Card) RESOLVING_CARD.get(st);
                return host == null ? top : host.getFirstSpellAbility();
            } catch (IllegalAccessException ex) {
                return top;
            }
        }

        void tutor(GameEventCardChangeZone e, ZoneType to) {
            SpellAbility sa = resolving();
            String kind = null;
            for (SpellAbility s = sa; s != null && kind == null; s = s.getSubAbility()) {
                ApiType a = s.getApi();
                if ((a == ApiType.ChangeZone || a == ApiType.ChangeZoneAll) && s.getParam("Origin") != null && s.getParam("Origin").contains("Library")) kind = "search";
                else if (a == ApiType.Dig || a == ApiType.DigUntil) kind = "dig";
            }
            if (kind == null) return;
            Card c = g.findById(e.card().getId());
            String name = c != null ? c.getName() : e.card().getCurrentState().getName();
            int keysLeft = 0;
            for (Card x : hero.getCardsIn(ZoneType.Library)) if (keys.contains(x.getName())) keysLeft++;
            tutors.add("{\"t\": " + heroTurns + ", \"kind\": \"" + kind + "\", \"src\": " + js(sa.getHostCard() != null ? sa.getHostCard().getName() : "?")
                    + ", \"card\": " + js(name) + ", \"to\": \"" + to.name() + "\", \"land\": " + (c != null && c.isLand())
                    + ", \"key\": " + keys.contains(name) + ", \"keys_left\": " + keysLeft
                    + ", \"turn_of\": " + (g.getPhaseHandler().getPlayerTurn() == hero ? "\"you\"" : "\"opp\"") + "}");
        }

        // win-line audit: the plays each seat makes after its check (casts and stack abilities, land drops, attacks)
        @Subscribe public void onCast(GameEventSpellAbilityCast e) {
            if (lines == null || stop != null || e.si() == null || e.si().isTrigger() || e.sa() == null || e.sa().getHostCard() == null) return;
            Player p = e.si().getActivatingPlayer() == null ? null : g.getPlayer(e.si().getActivatingPlayer());
            if (p != null) lines.cast(p, g.findById(e.sa().getHostCard().getId()), e.sa().isSpell());
        }

        @Subscribe public void onLand(GameEventLandPlayed e) {
            if (lines == null || stop != null || e.player() == null || e.land() == null) return;
            lines.land(g.getPlayer(e.player()), g.findById(e.land().getId()));
        }

        @Subscribe public void onAttack(GameEventAttackersDeclared e) {
            if (lines == null || stop != null || e.player() == null) return;
            List<Card> atk = new ArrayList<>();
            for (var cv : e.attackersMap().values()) { Card c = g.findById(cv.getId()); if (c != null) atk.add(c); }
            lines.attack(g.getPlayer(e.player()), atk);
        }

        @Subscribe public void any(GameEvent e) {
            checkSimSafe();
            if (stop == null && !playOut && hero.hasLost()) halt("hero_lost");
        }

        void snap(String when) {
            StringBuilder b = new StringBuilder("{\"t\": " + heroTurns + ", \"at\": \"" + when + "\"");
            b.append(", \"life\": ").append(hero.getLife());
            b.append(", \"hand\": ").append(hero.getCardsIn(ZoneType.Hand).size());
            b.append(", \"lib\": ").append(hero.getCardsIn(ZoneType.Library).size());
            b.append(", \"gy\": ").append(hero.getCardsIn(ZoneType.Graveyard).size());
            b.append(", \"exile\": ").append(hero.getCardsIn(ZoneType.Exile).size());
            int creatures = 0, power = 0;
            for (Card c : hero.getCreaturesInPlay()) { creatures++; power += Math.max(0, c.getNetPower()); }
            b.append(", \"creatures\": ").append(creatures).append(", \"power\": ").append(power);
            b.append(", \"perms\": ").append(hero.getCardsIn(ZoneType.Battlefield).size());
            boolean cmdOut = false;
            for (Card c : hero.getCardsIn(ZoneType.Battlefield)) if (c.isCommander()) cmdOut = true;
            b.append(", \"cmd_out\": ").append(cmdOut);
            int tax = 0;
            for (Card c : hero.getCommanders()) tax += hero.getCommanderCast(c);
            b.append(", \"cmd_casts\": ").append(tax);
            b.append(", \"drawn\": ").append(hero.getNumDrawnThisTurn());
            b.append(", \"disc\": ").append(discarded).append(", \"recur\": ").append(recurred);
            b.append(", \"lands\": ").append(hero.getLandsInPlay().size());
            if (when.equals("main")) {
                // the hand's card names at main phase (for audits: what was held, e.g. ramp not cast)
                b.append(", \"hand_names\": [");
                boolean firstName = true;
                for (Card c : hero.getCardsIn(ZoneType.Hand)) {
                    b.append(firstName ? "" : ", ").append('"').append(c.getName().replace("\\", "\\\\").replace("\"", "\\\"")).append('"');
                    firstName = false;
                }
                b.append(']');
                int mana = 0;
                try { mana = ComputerUtilMana.getAvailableManaEstimate(hero, false); } catch (Throwable t) { mana = -1; }
                b.append(", \"mana\": ").append(mana);
                int usable = 0;
                try { usable = usableMana(hero); } catch (Throwable t) { usable = -1; }
                b.append(", \"usable\": ").append(usable);
                Set<String> col = new TreeSet<>();
                try {
                    for (Card c : ComputerUtilMana.getAvailableManaSources(hero, false)) {
                        if (!c.isInZone(ZoneType.Battlefield)) continue;
                        for (SpellAbility sa : c.getManaAbilities()) {
                            AbilityManaPart mp = sa.getManaPart();
                            if (mp == null) continue;
                            for (String x : COLORS) if (mp.canProduce(x, sa)) col.add(x);
                        }
                    }
                } catch (Throwable t) { col.add("?"); }
                b.append(", \"producible\": ").append(js(String.join("", col)));
                boolean all = true;
                for (char c : colors.toCharArray()) if (!col.contains(String.valueOf(c))) all = false;
                b.append(", \"colors\": ").append(all);
            }
            StringBuilder opp = new StringBuilder();
            for (Player p : g.getRegisteredPlayers()) {
                if (p == hero) continue;
                if (opp.length() > 0) opp.append(", ");
                String seat = p.getName().replaceAll("^Ai\\((\\d+)\\).*", "$1");
                opp.append("\"").append(seat).append("\": [").append(p.getLife()).append(", ").append(p.getPoisonCounters())
                   .append(", ").append(p.hasLost() ? 1 : 0).append(", ").append(p.getCreaturesInPlay().size()).append("]");
            }
            b.append(", \"opps\": {").append(opp).append("}}");
            snaps.add(b.toString());
        }
    }
}
