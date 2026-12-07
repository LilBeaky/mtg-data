# FORGE PLAN: Fishpond's working plan

Working doc for Claude: where Fishpond stands, what is open, and in what order. Usage is in `docs/FISHPOND.md`; every Forge bug,
patch and card override is in `docs/FORGE_ISSUES.md`. Finished work and old run write-ups live in git history, not here: this doc
before the 2026-10-30 prune (`git show 9d60724:docs/FORGE_PLAN.md`) holds every study from 2026-10-07 to 2026-10-28, the dummy
study's D1-D9, the priority list 1-11 and their measurements; before 2026-10-07, the original build plan. Keep it short: when an
item is done, move its numbers into the commit and FORGE_ISSUES and delete it here.

## Standing rules (the user's)

- **Governance (2026-10-01).** No change to the engine choice or the overall architecture without a written case, a cheap test with evidence, and the user's go-ahead. Check whether an existing tool already does something before building it. Iteration inside the plan is fine.
- **Forge is the simulator.** goldfish.py is frozen (no new engine features), kept as a fast cross-check. Forge is downloaded at run time, never vendored.
- **Pods are always 4 players at 40 life.** Each opponent seat is a dummy or a real deck; never simplify to fewer seats or to dummies only when real opponents were asked for.
- **Pilot logic is symmetric and general.** Every pilot rule applies to every pilot seat, never the hero alone; prefer policy-level rules over per-card fixes, with explicit opt-outs; ask about exceptions instead of guessing. `--pilot-seats you` is an A/B switch only.
- **Fix Forge bugs at the root.** A search fallback, replay or pause is a bug to fix with a patch and an evidence seed in FORGE_ISSUES, not a count to live with. `--sim full` must work.
- **Pilot-error losses are shown beside the headline win rate,** never excluded, with the game and turn of each (so it can be replayed by seed).
- **Upstream:** nothing goes to Card-Forge/forge without the user's go-ahead on the exact diff (they submit under their account; disclose that Claude helped). Not on the backlog (the user, 2026-10-30): if it happens,
  it's one substantial batch once the work settles, not a stream of contributions.
- **New decks get a trial first (2026-10-30).** A deck new to the lineup plays a small group of pods to see how it plays before it joins the gauntlet or a round-robin. Claudes Baral Control stays out of the lineup for now.

## How to work here (Windows box)

- Repo is local (`C:\Users\ianfr\Desktop\mtg-data`); use `python -m fishpond`. 20 CPUs, 32 GB. Java: a 32-bit Java 8 is first on PATH; fishpond picks JDK 25 itself (`%LOCALAPPDATA%\Programs\Eclipse Adoptium\jdk-25*`), but anything run by hand (ForgeRunner, `jfr`) must use JDK 25.
- **Before a run:** `git fetch` and compare with origin/main (other sessions push to this tree); print the `--out` folder and make sure it doesn't exist (`run` refuses one with results). Two 5-game pods at a time with `--jobs 5` each is a good load: hybrid games take 1-10 min, 50 games about 50 minutes.
- **Claude's background tasks die at 2 hours.** Split batches into resumable chunks under that (`run --resume` finishes a cut-off pod), or hand the user the command for long studies (the user's preference as runs grow).
- **Seeds replay exactly.** One game replays alone from one line of a run's `logs/plan_*.tsv` with ForgeRunner (the command line is in `runner.execute`; `fishpond replay POD GAME` does it for a study pod); the game log is printed only when the game ends. Profile with `-XX:StartFlightRecording=...,settings=profile` and dump mid-turn with `jcmd <pid> JFR.dump`; add `-XX:FlightRecorderOptions:stackdepth=2048` and read it with `jfr print --stack-depth 2048` (the defaults, 64 and 5 frames, hide which caller is slow). Time an A/B as a pair run side by side: load alone changes a big game's time 1.5-2x, and past about 6 busy JVMs a 90 s decision can cross the 120 s AI limit and change the game. A patch that changes play makes games diverge from older runs on the same seed: compare distributions, not paired games, across it.
- **Writing a patch:** `~/forge-cache/forge-src-2.0.15` is CRLF and doesn't match the tag; fetch the files with `forge.FORGE_SRC_URL` into a scratch git repo, apply 01..NN, edit, `git diff` > the next patch; procedure and table in FORGE_ISSUES "Patches". To see a debug println, call `fishpond.puzzles.run_one(path)` and grep its lines. Before a Forge perf or crash patch from scratch, check Manabrew's fork (github.com/witchesofthehill/forge, branch `manabrew`) for new commits.
- **Before pushing:** `python -m fishpond check` (the checks the branch's changes need; FISHPOND.md "Before a push"), and the full suite (`fishpond check --full`: 379 puzzles, 374 pass, 5 known gaps on patches 01-129) before a long study. Stage only your own files, fetch/rebase, never force. Write findings into this doc as soon as they're known.
- `--sim hybrid` prints hundreds of "AI failed to play" lines a game (lookahead test-casts unaffordable spells): noise, not a stuck card.
- **Why did the AI not cast X?** Replay the game with a debug copy of one class first on the classpath: copy the file from the scratch source tree (or `forge-src-2.0.15` if no patch touches it), add a println, `javac -cp <patched classes>;<forge jar>` into a folder, prepend that folder to `-cp`. Nothing in the repo changes. `AiController.canPlayAndPayFor` printing its `AiPlayDecision` per spell and `OnePlaySafetyChecker.isAcceptable` printing scores is the usual start.
- **After a study:** `fishpond pilot STUDY_DIR` (the pilot-failure table, per 100 seat-games; `--vs OLD_DIR` for before/after), `fishpond lines` (win lines), `fishpond held` (dead cards), and the study's `index.html` for reading games.

## Where things stand (2026-10-30)

- **Build:** Forge 2.0.15 + patches 01-129 (crash fixes, speed, determinism, and the pilot), 93 card overrides, 379 puzzles. The pilot, at every
  pilot seat: the tutor policy (`policy.py`, `PilotPolicy.java`), the turn plan (patch 64 on, with the commander in the plan,
  patch 112), the threat model (counters, removal, wipes and holding mana, `ThreatModel.java`), mulligans by hand score, loop
  shortcuts and jumps, library reserves. Each patch's why and evidence is its FORGE_ISSUES row.
- **Ported 2026-12-04:** patches 127 (tapped lands on spare turns, tutors in play, one target per blink, dead enter
  triggers, the life line, bounce lands never alone), 128 (the decking guard counts reveals, searched-in entries and the
  round ahead: Baral decked in 15 of 50) and 129 (Jace and Laboratory Maniac are closers near the library's end), written
  2026-10-27/31 as 107, 124 and 125 on branches that were never merged. Their puzzles pass; every study below predates
  them (and 124-126), so the next baseline is the first read of all three together.
- **Last measured at scale:** `pilot_20261028c` (01-116; the round-robin's 20 pods x 18 games, 360 games, 356 natural, 0 AI
  timeouts, 0 lookahead fallbacks). Against the same pods and seeds on 01-111, per 100 seat-games: commander affordable and left
  out of the plan 19.0 (39.0), engines available and not played 1.5 (3.9), decked itself 0.8 (1.2), killed itself 0.5 (0.9),
  removal held then killed by its target's owner 0.8 (1.4). Not moved: castable cards held 3+ turns 43.7 (41.5), missed land
  drops on turns 1-4 7.0% (6.9%), loops stopped 3.5 (3.0), commander never resolved 18.1 (20.1; mostly early deaths and removal,
  not the pilot).
- **Since, not yet measured at scale:** 117 (attack-trigger commander attacks only with an affordable recast), 118 (failed casts
  return to their zone), 119 (Sphinx's Approach pays its exile-five), 120 (per-game state: the tutored top card and combo step
  count leaked from game to game inside a worker JVM, so every multi-game study before it could be touched), 121-123 (Manabrew
  ports: -24% game time on six same-seed replays, identical play).
- **Measurement fix (2026-10-30):** held cards under a spell limit (Zur's Rule of Law) no longer read as idle mana in the
  dead-card meter or `#FP-SEQ` (10 of 12 streaks in one sample game were false). Idle counts from earlier runs, including
  `pilot_20261028c`'s "castable cards held 3+ turns", run high in any pod with Zur; compare them with care.
- **Run speed and exact replays (2026-11-09; harness and runner, no new patch):**
  - *One queue of games* (`runner.Pool`, `ForgeRunner --queue`): a free JVM takes the next game of the run, and a study's
    pods share one pool (`--lanes` x `--jobs` JVMs) in one process. `baseline125_20261104` (300 games, 2 lanes x 5) had its
    JVMs busy 51% of the time behind slow games, 1 h 55 min of wall time for 10.2 h of game time; not yet timed at that scale
    on the queue.
  - *A game's place in its JVM* (FORGE_ISSUES #10): Forge's ability and trigger id counters and the pilot's static per-game
    state are reset before every game. Before, a JVM's second and later games (two of every three in a study) often were
    not the games a replay alone gives (5 of 15 in the check; 1 of 15 after). Puzzles 356 pass, 5 known gaps.
  - *Run-to-run differences, closed 2026-11-17 (patch 125):* games that changed with the garbage collector or machine load were
    stock Forge checking forced attackers on a thread pool, not the weak maps first suspected (#10). Seeds now replay exactly
    across heap and collector settings (T01 g4/g5, T03 g10, T06 g0, T11 g0, T14 g0); game time unchanged.
  - *Still open from the 2026-11-09 review:* Lumra's token floods (profiled 2026-11-17, below); GC threads per JVM (`-XX:ParallelGCThreads=2` in `FISHPOND_JVM`, a paired timing run); the 2,400 MB a
    JVM is budgeted against a median peak of 888 MB.
- **Baseline on 01-123, read 2026-11-17** (`baseline125_20261104`: the round-robin, 20 pods x 15 games, 300 games, 1200
  seat-games; run 2026-11-04 before the queue and the id-counter reset, so its later-in-JVM games carry #10's play-order noise).
  Pilot sound at the engine level: **0 AI decision timeouts, 0 hurried evals, 0 lookahead fallbacks or crash replays** in 300
  games. Lookahead paused on 1-16 of a pod's ~120 own turns, nearly all for a prepared card (#1). 296 natural endings; unfinished:
  2 game timeouts at 30 min (T06 g2, T10 g3, both with Lumra at the table), 1 turn cap (T06 g1), 1 natural draw (T02 g8).
  `fishpond pilot`, per 100 seat-games (`pilot_20261028c` on 01-116 in brackets; that run isn't on this box, so the comparison
  is with the numbers above, not `--vs`; the meters became `fishpond pilot` on 2026-10-30 from the same scratch pass):
  commander affordable and left out 7.3 (19.0), of which Wilson's seat is 96 per 100 of its seats: his Background, Flaming Fist,
  142 of the flagged plans (valued 285-345, no first-cast bonus) and Wilson 60; everyone else about 1.4. Engines not played 0.9
  (1.5); decked itself 1.4 (0.8; Chulane 13 per 100 of its seats); killed itself 0.5 (0.5); removal held then killed by the
  target's owner 4.4 (0.8; Jarad 16, Yusri 12: check the definition before reading it as a regression); castable held 3+ turns
  with mana idle 24.2 (43.7; the 2026-10-30 Rule of Law fix explains part); missed land drops T1-4 6.4% (7.0%); loops stopped
  2.3 (3.5); commander never resolved 18.3 (18.1; Niv-Mizzet 61, Witherbloom 40, Zhulodok 35, Lumra 32 per 100 of their seats).
  Meters new since: closer available and never played 3.0 (Zur 21, Niv 12), counter kept then killed by the caster 3.4 (Zur,
  Yusri 19, Araumi 17), wipe refused then dead within 2 rounds 3.8 (25 of them would have hit the killer).
- **Baseline on 01-129, run 2026-12-07** (`baseline129_20261207`: the round-robin, 20 pods x 80 games on the 01-123
  baseline's pod seeds, 1600 games, 6400 seat-games, 53.5 h of game time in 5 h 22 min on the queue, 2 lanes x 5). 1578
  natural endings, 16 game timeouts, 6 turn caps (Lumra undecided in 23 of its 400 games); 0 lookahead fallbacks or crash
  replays; lookahead paused in 412 games (26%, as before). **21 AI decision timeouts, 14 finished in hurry mode** (0 in 300
  on 01-123): the recurrence that reopens the 120 s decision below; not yet traced to boards or to machine load (10 JVMs).
  Wins over decided games, every seat (01-123's 75 seat-games in brackets, each ±11 points, so no deck's change is outside
  noise): Wilson 47% (41), Xyris 44 (47), Heliod 44 (45), Niv-Mizzet 30 (31), Zur 30 (31), Zhulodok 27 (23), Klauth 25 (34;
  its list gained `key` and `plan` headers 2026-11-26), Yusri 24 (25), Erebos 21 (30), Chulane 19 (16), Lumra 19 (14),
  Witherbloom 18 (19), Jarad 16 (18), Ragost 15 (10), Araumi 11 (5), Omnath 8 (11). `fishpond pilot --vs` the 01-123 run,
  per 100 seat-games: commander left out 8.5 (7.3), **Wilson still 104 per 100 of its seats, so patch 124 did not clear the
  Background flag** (check the meter and the plan value before reading it as the pilot); decked itself 1.3 (1.4), **Chulane
  12 (13): patch 128's guard did not move Chulane's decking**; closer never played 2.6 (3.0; Niv 15, Zur 10, Heliod 8);
  engine never played 1.3 (0.9); killed itself 0.7 (0.5); removal held then killed 4.2 (4.4); counter kept then killed 3.0
  (3.4; Zur 23, Yusri 13); wipe refused then dead 3.4 (3.8; 113 would have hit the killer); castable held 3+ turns idle 21.1
  (24.2; Witherbloom 43, Jarad 37, Lumra 35, Wilson 34); loops stopped 1.9 (2.3); commander never resolved 18.1 (18.3);
  missed land drops T1-4 6.4% (6.4%). Saved beside the run: `study_report.txt`, `pilot_vs_125.txt`, `sequencing.txt`.
- **Direction (the user, 2026-10-30):** most decks play reasonably now; pilot tuning winds down and the focus moves to tools the
  user runs through the simulator, starting with the swap-list tester (Backlog). Pilot fixes from here are for failures the baseline
  measures, not new tuning.
- **Reference runs** (`data/fishpond/` on the Windows box, gitignored): `baseline129_20261207` (01-129, 1600 games), `baseline125_20261104` (01-123, 300 games), `trends_20261027` (the round-robin, 01-106, 80 games),
  `pilot_20261028` + `pilot_20261028b` (01-111, 500 games), `pilot_20261028c` (01-116, 360 games), `bracket1000_20261021` (its
  slowest games are the speed replays), `study150_20261014*` (the win-line runs).

## Open: pilot failures still measured

From `pilot_20261028c` and the miss reviews, rechecked on the 01-123 baseline (2026-11-17, numbers above).
- **Wilson's Background left out of the plan** (142 plans in the baseline): Flaming Fist is a commander but the turn plan
  valued it like any 3-drop. Patch 124 (2026-11-17, the user's call): a Background's first cast gets 80% of the commander
  value once a creature commander is out; `fishpond pilot` counts a Background as left out only then. Not yet measured in games.
- **Lines with real misses (baseline):** Zur's Approach of the Second Sun played on 17 of 48 available turns (8 of 31 before);
  Zur's Triskaidekaphile at a full hand 0 of 9; Niv's Sheoldred + Niv 6 of 29 and Bolas's Citadel 6 of 16 (unchanged); Jarad
  eats something big 24 of 53; Ragost with fodder 141 of 254; Heliod + Ballista 16 of 23.
- **Held 3+ turns, top cards per deck (baseline `fishpond held`):** Shadowborn Apostle 20 (Erebos), Sprout Swarm 23 held as an
  instant (Witherbloom), Quirion Ranger 11 (Lumra, 9 idle), Perpetual Timepiece 9 (Jarad, 7 idle), Aether Channeler 10 (Zur),
  Glimpse the Unthinkable 10 (Araumi), Soul's Majesty 8 (Omnath), Chatterstorm 8 (Witherbloom, 7 idle).
- **Castable cards held 3+ turns with mana idle** (43.7 per 100 seat-games on 01-116, 24.2 on 01-123). Mostly cards Forge has no good moment for:
  Perpetual Timepiece (flagged; needs logic for its exile-and-shuffle ability), Shadowborn Apostle (Erebos casts one at a time
  instead of building to six), Diplomatic Immunity, Regrowth and Soul's Majesty (Omnath), Wander in Death (Zur), Toxic Deluge and
  Black Sun's Zenith (Witherbloom). Some holds are right; Apostles and the modal spells look like AI gaps. The user (2026-10-30):
  chase out every dead card eventually; not started (start from the baseline's `fishpond pilot` and `held` lists).
- **Missed land drops on turns 1-4** (7%, flat after the free-mulligan rule): the seats that sent a 2-land seven back won no more
  often than 2-land keeps did. Monitor (the user, 2026-10-30): could be no land in hand, or luck, as much as land counts.
- **Loops stopped as stalled or at the goal** (3.5; 2.3 on 01-123, Witherbloom 23 per 100 of its seats): Sprout Swarm and Walking Ballista mostly.
- **Removal against noncreature engines** (Flaming Fist, Krark's Thumb, Lightning Greaves, Astral Drift held against all game):
  measured cost weak (the target's controller won 29% vs a 25% base rate). The removal floor is the user's design; the idea if it
  grows: judge an attachment by its host's value against the creature floor, and give engines a fixed place above the
  noncreature floor. Monitor (the user, 2026-10-30).
- **The free hold in decks not built to counter** (Wilson's Mana Tithe, Heliod's Rebuff the Wicked): 5 clear misses in 80 games.
  If it grows, a 5+ counter-role gate in `ThreatModel.freeHold` leaves Zur and Yusri as they are.
- **Logging noise:** `#FP-DIG` prints at every priority (2,458 "none" lines in 500 games); print only real digs.

## Open: engine and harness

- **Decisions over Forge's 120 s AI limit on the biggest boards** (Heliod/Xyris/Lumra/Zur boards): all in the block planner's
  pair and gang search (`makeGangBlocks`, `reinforceBlockersToKill`, `makeGoodBlocks`) under `notNeededAsBlockers` and
  `choosePreferredDefenderPlayer`. A timed-out decision is a pass, and whether it times out depends on machine load. Options, all
  changing play: (a) tighter patch-11 caps for predicted combats only (`maxBlockPairs` 400, `maxReleaseSteps` 12 today), the real
  block declaration left exact; (b) no gang blocks in predictions past a board size; (c) on a timeout, remake the decision without
  lookahead instead of passing; (d) leave it; (e) raise the AI limit and let the sim take what it needs. The user (2026-10-30):
  leans to (e), decided on the 01-123 baseline's count. **The count (2026-11-17): 0 of 300 games** (no decision crossed 120 s,
  none finished in hurry mode), with Heliod, Xyris, Lumra and Zur all at the table. **Decided (the user, 2026-11-17): (d) leave
  it**; the report keeps warning if one crosses, and a recurrence reopens it.
- **Lumra's token floods** are now the slow-game problem, not the AI limit: both baseline game timeouts (30 min) had Lumra at the
  table. **Profiled 2026-11-17** (T10 g3 replayed on 01-124 with JFR, 30 min to its timeout, 153k samples, a board of Scute Swarm
  copies; inclusive shares): combat prediction 50% (`predictNextCombatsRemainingLife` under `AiCache`, mostly reached from
  `ChangeZoneAi.hiddenOriginCanPlayAI` -> `evaluateBoardPositionChanged`, 46%: each fetch or ramp play is scored by re-planning
  the next combat, and the patch-16 memo seldom hits because every token changes the board key; `choosePreferredDefenderPlayer`
  45%, `makeGoodBlocks` 29%); static abilities 37% (`checkStaticAbilities`, of it `findStaticAbilityToApply`, the dependency
  order, 25.5%); `CardProperty.cardHasProperty` is the top self-time method (18%). Two levers, both to be checked on same-seed
  replays: d7334e07 below for the 25%, and a cheaper board key or prediction for fetch/ramp scoring (changes play: the user's call).
- **Ported from Manabrew's fork as patch 126 (2026-11-17):** d7334e07b374, the CR 613 dependency-order cache between
  static-ability passes. Same-seed replays against 01-125 play identically (7 games, and Lumra's T10 g3 up to its 30-minute
  limit), and a check mode that works every reused pick out afresh found 0 disagreements, so the LKI approximation never
  changed a pick there. The order was reused in 75-95% of contested layers, but games got only up to 16% faster (T01 g5) and
  the Lumra flood got 4% further in its 30 minutes: what is left of a flood is combat prediction (50%), the fetch/ramp lever
  above (the user's call). Not ported on purpose: its token-flood draw caps, per-game AiCache, AI eval deadlines and combat
  budgets (they change play), concurrency patches.
- **Harness gaps** (FORGE_ISSUES "Harness safety net"; there too, 2026-10-30: the meters' `canPayManaCost` calls at cleanup
  have side effects the games depend on, so a meter change must replay identically before it's pushed):
  - an exception wrapped in the AI's timeout `FutureTask` (`ExecutionException`) used to get past `SafeControllerAi` (#9);
    `fromSim` walks causes now: confirm on #9's seed (7320765962232) that it's closed;
  - a crash inside the AI's own eval task in `AiController.chooseSpellAbilityToPlayFromList` is caught by `AiController` and the
    seat passes that priority, uncounted (seen once: `CopyPermanentEffect.getProtoType` NPE inside the one-move check);
  - after an AI timeout the eval thread keeps running (JDK 20+ has no `Thread.stop`), reading the live game while the next
    decision runs: CPU and a determinism risk. Count and log leftover threads first, then have the eval loop check for
    interruption.
- **Copier bugs still open:** prepared cards crash the lookahead copy (#1; lookahead pauses around them, which also switched off
  hybrid's one-move check in Chulane's Primal Surge turns); #9 (null-source card state copying a cascaded, copied spell, about 1
  game in 200); a token copying a token (counted fallback).

## Pilot policy (as built; design rules)

On by default at every pilot seat (FISHPOND.md "The pilot" has the user-facing description):
- **Tutor policy** (`fishpond/policy.py`, `harness/PilotPolicy.java`): library searches and digs scored by layer: completes a Commander Spellbook combo, survival, engine graph (payoffs the deck is built around, then their enablers), role gap, synergy, playability (AI-flagged cards nearly worthless fetched to hand), Forge's pick as tiebreak. A pick that completes a combo skips the commander gate (2026-10-21); a damage lock (Solitary Confinement: prevent all damage to you) outranks key engines when the table's creatures are set to kill (survival 1300 at full danger, 2026-10-22). Every decision logs `#FP-POLICY`. Deck overrides (`# priority:`) only where an audit shows the layers miss on purpose.
- **Repeatable engines and holding up answers** (2026-10-23, `harness/PilotPolicy.java`, `harness/ThreatModel.java`): loops from the deck's `# loop:` lines and from card text (`#FP-LOOPS`); a tutor pick that completes one scores like a combo, casting a missing piece adds to the turn plan. Once a loop runs, a second loop counts a ninth, engine and synergy a quarter, answer roles double; a tutor creature is worth its best findable pick (80%); removal counts only by what it can hit (a real threat in reach most); a phase-out-all card counts as a wipe. Free hold: a seat with a counterspell in hand (or a counter ability out, Glen Elendra) whose held mana has an instant-speed use (cycling, typecycling, non-sorcery activations, other instants) keeps that mana up through the opponents' turns and spends the rest at the last end step before its turn (`#FP-HOLD` why `free`). The free hold steps aside on a turn the seat can cast its commander, a key card, a 6+ spell or removal that reaches a real threat. A commander whose own attack or upkeep trigger searches the library is a tutor every turn: +700 turn-plan value while it waits in the command zone.
- **The commander** (patches 24, 112-117, the user's rules): cast as soon as affordable unless the seat's life is in danger (+1000 in the turn plan for the first cast only; a recast keeps its diminishing value, "mission critical once, and diminishes from there"); a commander buff counts only a commander on the battlefield; an attack-trigger commander attacks unless it's a needed blocker and the seat is in danger, and into a killer only with an affordable recast.
- **AI fixes by mechanic, not by card:** card-script overrides first (`fishpond/forge_card_overrides/`), Java pilot patches (`-pilot-`) when hints can't express it; each with a puzzle in `fishpond/puzzles/`. Forge's AI never casts an `AI:RemoveDeck:All` card, so an un-flag override is kept only when a puzzle shows the AI then plays it sensibly.

## Backlog (not scheduled; tools for the user first)

- **Swap-list tester** (in progress: stage 1 built 2026-11-17; the user's design, 2026-10-30). Not one card against one card:
  "test combinations of swaps from this cut list and this add list over ~1500 games and give me the data". The user reworks
  more than tinkers: lists of 5-20 cuts and 5-20 adds, no card-to-card pairing, a build is the list minus k cuts plus k adds
  (100 cards). "Works best" is the user's call per question, so the output is every metric, sortable, not one score.
  - **Funnel:** (1) goldfish screen: Fishpond against 3 dummies (real rules; not goldfish.py), each game a random mix with each
    flex card in about half the games, so every card's effect on every metric is estimated over all games (a factorial design;
    an even split of 1500 games over 100+ combinations would leave each one ±12 points of noise); (2) the user picks 2-4 builds,
    and anything that drags in the goldfish stops there; (3) those builds and the current list against a blend of real pods,
    large samples each: win rate with interval, win routes, deaths, `fishpond pilot` per build.
  - **Guards:** interaction (removal, counters, wipes: Scryfall role tags) can't be judged against dummies: tagged and kept out
    of the goldfish verdict, judged at stage 3. Reworks change plans, and random half-mixes play hybrids nobody would build: a
    rework's core is locked in (only the flex slots vary), and the old list and the full rework always run as their own builds.
  - **Metrics (per build, and per card in vs out):** goldfish kill turn, commander turn, key cards' first seen and cast turns;
    mulligans and keep size, missed land drops, usable mana by turn, color misses, flood and screw; cards drawn and cast per turn,
    lines reached and played, tutor finds; each card's cast rate, turns held while castable, idle mana, never cast. Per-card
    goldfish win-rate effects are near noise even at 1500 games: the per-card signal is speed, mana and dead-card metrics; win
    rate compares whole builds at stage 3.
  - **Output:** an HTML page like the study index, builds and cards sortable by any metric, with intervals.
  - **Land count stays fixed** (the user, 2026-10-30): a build swaps lands for lands; mana bases are the next tool's job.
  - **Locked cards** (settled 2026-11-17, the user's go-ahead to proceed on the default): `# lock: NAME; NAME` header lines in
    the spec file; a locked add is always in, a locked cut always out. The existing `--variant` (named builds on the same
    seeds and pods) is the stage-3 path; it has never answered a real question yet.
  - **Stage 1 built (2026-11-17):** `fishpond swaptest SPEC --out DIR` (`fishpond/swaptest.py`; specs in `fishpond/swaptests/`).
    A spec is `deck:`, `cut:` and `add:` lines plus `# lock:`. Each game's build: every cut out, the locked adds in, the
    remaining slots drawn at random from the flex cards, lands and nonlands as separate pools (so the land count holds);
    with as many flex cuts as adds, each flex card is in half the games. 'current' (the list) and 'full' (every swap) run as
    their own builds on the first `--fixed` seeds (default 100), paired. Estimator: per metric, least squares on which flex
    cards were in, each card's effect against its pool's average flex card, HC1 robust 95% intervals, Holm over each
    metric's cards; interaction (removal, wipes, counters role tags) is shown and left to stage 3. Metrics: kill turn,
    commander turn, mulligans, missed land drops, mana T4/T6, mana spent, spells cast and cards drawn T1-6, held 3+ turns;
    per card: games in, cast rate, first cast turn, held rate. Output: report.txt and a sortable swaptest.html.
  - **Validation:** the estimators, offline (`tests/fishpond_units.py`): 300 simulated experiments x 600 games with planted
    effects on a skewed, capped whole-turn outcome gave 95.0% interval coverage and 27/3900 null cards past Holm; the unit
    tests keep smaller versions of that and of the drawn-by-T4 fit. On real games (2026-11-17, 600 mixed games + 100 each of
    current and full, `data/fishpond/swaptest_planted_20261117`): `fishpond/swaptests/validate_planted_heliod.txt` (four
    identical {1} blanks, Mind Stone and Arcane Signet planted, six real lifegain cuts). **The per-game fit has honest
    intervals but no power for one card in a 99-card deck:** 8 of 120 intervals excluded 0 (about chance), none past Holm,
    and the rocks didn't show (Mind Stone +0.17 +/- 0.21 mana T6, truth about +0.1: each flex card is cast by T5 in only
    9-13% of the games it's in). **So the main table is now the effect when drawn by T4** (seen in hand, cast or in play by
    the turn-4 main phase): Mind Stone +1.16 +/- 0.46 mana T6 (truth about +1) and +0.85 at T4, Arcane Signet +0.75 mana T4
    and -0.22 +/- 0.13 commander turn, all past Holm; the four blanks agree with each other on every speed and mana metric
    (none past Holm); blanks drawn early slow the kill against core cards (+0.19 to +0.84), the lifegain cuts less so. The
    only other Holm survivors are cheap cards on spells cast T1-6, a real effect (a drawn 1-drop gets cast). Drawn-by-T4
    includes cards drawn by draw spells, a mild selection the validation didn't show.
  - **Not built yet:** stage 2's "drags in the goldfish" gate is the user reading the page; key cards' first seen/cast,
    lines reached and tutor finds aren't metrics yet; stage 3 is `fishpond run --variant`.
  - **Validate before use** (FABLE_ROADMAP, 2026-11-09): a synthetic deck with a planted, known effect; the estimator must
    recover it with an honest interval before the tester answers a real question. Same-seed pairs need exact replays, so
    #10's garbage-collector item comes first.
- **Mana-base optimizer** (after the swap-list tester; the user, 2026-10-30): the same process over the land section, a
  separate tool, using what the other tools measure (landbase.py, manasim.py, the swap tester's mana metrics).
- **Report:** a headline block (win rate and interval, how it wins and loses, pilot errors beside it with game and turn); combined
  vacuum + gauntlet report; stranded and cycled columns; mana analysis (flood/screw, color-screw); interaction stats (what removal
  and counters hit).
- **Gauntlet growth:** more decks by bracket beyond the user's own lists (e.g. B3 interaction-heavy, B3 fast combo, B2
  battlecruiser), each through a trial pod first. The round-robin's structure (an affine plane of order 4) needs exactly 16
  decks: a broader lineup needs a new design (order 5 takes 25 decks in 5-deck groups, so not a direct fit for 4-seat pods).
- **`--sim full` usable** (the user wants it working): share the node budget across top-level options, stop free repeatable
  abilities (equip {0}) repeating inside the search, cheaper late-game positions (FORGE_ISSUES #5 "Open").
- **Remaining AI-flagged cards:** known gap Biorhythm (puzzle marked `known_gap`); untested flagged cards (`fishpond flags
  --smoke`); Araumi's other flags (Dakmor Salvage, Lim-Dûl's Vault, Toxic Deluge).
- **Landbase tempo validation logging:** `docs/LANDBASE_TEMPO_PLAN.md` step 3.
- **Review and audit** (from `docs/FABLE_ROADMAP.md`, 2026-11-09, a local draft that ranks this plan for long sessions on the
  strongest model: it designs and diagnoses, a cheaper model does the mechanical rest; commit per stage):
  - an adversarial review of patches 107-123 and the tutor, threat and sequencing code against the standing rules above;
  - a statistical audit of `stats_math.py` and every interval the reports print (paired statistics for same-seed comparisons,
    multiple comparisons in the swap tester's sortable output);
  - sim against the yardstick: why the sim ranks the big-turn decks (Yusri, Klauth, Zur, Chulane) below the user's yardstick
    (pilot, engine, or the yardstick), with controlled runs and a written account;
  - the data layer (per-seat turn snapshots, then the card ledger, then a win-probability model): waits for the user and the
    card-advantage definition (memory: fishpond-data-roadmap);
  - watch-list triage (below): cheap to reproduce, sometimes a systemic bug.

- **Sanar Polymorph (not simulated yet; the user, 2026-11-04, on hold 2026-12-04: needs simulator work first):** Forge's AI
  never casts Reality Scramble (0 casts in a 12-game probe, held 9 turns with mana idle): it reads Battlefield->Library on an own
  permanent as removal with no good target. Wild Idea also fetches Season of Weaving or Thud over Scramble despite the `# key:`
  bonus. Polymorph is AI-flagged. A pilot patch (cast Scramble/Polymorph on Sanar, a Treasure or the lone creature when the deck
  holds exactly one card of that type) plus a puzzle would be needed; dummies have no creatures, so goad needs real pods. No `.dck`
  is saved until then.

## Watch list (seen once, not filed)

- Firebreathing stops short: Shivan Dragon with 14 Mountains against 18 life pumped 11 times (16 damage) and kept 3 mana (puzzle `pump_not_loop_firebreathing`, stock Forge and patched alike): PumpAi's stopping rule.
- Return of the Wildspeaker: with a 9-power creature and 5 cards left the AI picks the pump mode or doesn't cast it (vacuum, 3 seeds); Klauth decked once off its draw (`dummy25_20261007` g14, 35 cards left), not reproduced.
- Hybrid's one-move check often returns "could not simulate" and lets the play through (Spirit Mantle, Heliod's Pilgrim): worth a count.
- Nobody answered Felidar Sovereign at 59 life (`powermatch_20261005` G1 game 1).
- Yusri's game 3 in the G4 pod logs "cast Enter the Infinite" 11 times in one game, on every build (`finishers_20261007_p20/G4...` worker 3): a recursion loop or a log artifact; check once.
- JVM crash in a G1 GC thread (once, 2026-10-12; FORGE_ISSUES "Harness safety net"): not ours; watch for a repeat.

## Open questions for the user

- **Gauntlet beyond 16 decks:** when new decks pass their trial, a round-robin of more than 16 needs a different pod design (or
  two 16-deck lineups). Which decks are in is the user's call.
