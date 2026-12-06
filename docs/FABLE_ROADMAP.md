# FABLE ROADMAP: spending a bounded window of the strongest model

Drafted 2026-11-09. Not a replacement for `FORGE_PLAN.md` (the standing plan); this ranks what is *in* that plan, and a few
ideas from memory, by one question: **what does a stronger, longer-horizon model buy that Sonnet/Opus sessions don't?**

## What to spend it on (and what not)

Fable earns its cost where the work is hard to *specify* or hard to *verify*: deep root-causing in Forge's Java, designs with
many interacting constraints, statistical design, adversarial review of our own measurements, and long autonomous runs that
must stay consistent across dozens of files. It is wasted on: data refreshes, doc pruning, adding puzzles for a known fix,
deck-list collaboration (the user builds; Claude collaborates only), and anything a `fishpond check` can validate cheaply once the
design is settled. Rule of thumb: **Fable designs and diagnoses; a cheaper model executes the mechanical remainder.**

## Tier 1: highest leverage (do first)

1. **The swap-list tester, designed and built end to end** (FORGE_PLAN Backlog, the user's design 2026-10-30).
   The factorial funnel, lock/flex marking, guards for interaction cards, and sortable HTML output touch the runner, study
   seeding, metrics, report and the pod-seed rule (paired seeds, `S+100*i`). Many coupled decisions and statistics (effect
   estimation from random half-mixes, intervals, noise budgets) — exactly where a weaker model drifts. Deliverable: working
   `fishpond swaptest`, a puzzle/smoke for the estimator on a synthetic known-effect deck, and a written validation (does it
   recover a planted effect?). Open item to settle first: how locked cards are marked.
2. **Forge big-board timeouts, to the root** (FORGE_PLAN "Engine and harness"). Profile the 120 s decisions in the block planner
   (`makeGangBlocks`, `reinforceBlockersToKill`, `makeGoodBlocks`) on Heliod/Xyris/Lumra/Zur boards; decide among options (a)-(e)
   with numbers, and port or reject the held-back d7334e07b374 (CR 613 dependency-order cache) on same-seed replays. Needs
   careful Java profiling and proof that replays are identical.
3. **Close the harness safety-net gaps** — leftover eval threads after AI timeouts (determinism risk), the silent
   `chooseSpellAbilityToPlayFromList` crash path, confirming #9 closed on seed 7320765962232, and the copier bugs (#1 prepared
   cards crash lookahead, #9 null-source copy). Concurrency and Forge-internals reasoning; root causes only, no fallbacks.

## Tier 2: analysis that needs judgment

4. **Fishpond data layer, step 1** (memory: fishpond-data-roadmap; the user said wait, so *propose, don't start*): per-seat turn
   snapshots, then the card ledger (drawn/cast/stuck → win rate when drawn). First settle the open question (card-advantage
   definition: token = 1 card or less?). This is a schema design that every later metric inherits; worth getting right once.
5. **Baseline-driven pilot review.** After the 01-123 baseline: mine `fishpond pilot` and `held` lists, cluster the dead-card
   and idle-mana holds (Shadowborn Apostle, Perpetual Timepiece, Toxic Deluge/Black Sun's Zenith, Regrowth), and decide which are
   AI gaps versus correct holds. Output is a ranked, *evidence-backed* fix list, not tuning.
6. **Sim-vs-yardstick calibration audit.** The sim inverts big-turn decks (Yusri, Klauth, Zur, Chulane). Diagnose why
   (pilot, engine, or the yardstick itself) with controlled experiments and a written causal account.
7. **Win-probability model over snapshots** (data-roadmap #5) once snapshots exist: turning points, mulligan and going-first
   value.

## Tier 3: build-out with a design pass up front

8. **Mana-base optimizer** (after the swap tester; reuse `landbase.py`/`manasim.py`). Design the search space and metrics with
   Fable; implementation can drop a tier.
9. **`--sim full` usable** (shared node budget, stop free repeatables like equip {0} inside the search, cheaper late positions;
   FORGE_ISSUES #5).
10. **Gauntlet beyond 16 decks** — the pod-design math (order-5 plane does not fit 4-seat pods) plus choosing a replacement
    scheme; small but a real combinatorial design problem.

## Standing "juice" tasks, anytime, any leftover budget

- **Adversarial review** of recent engine patches 107-123 and the tutor/threat/sequencing code against the user's written rules
  (pilot symmetry, root-cause fixes, tool-output preferences). Fable as the skeptical reviewer finds what tests don't.
- **Statistical audit** of `stats_math.py` and every interval the reports print (are paired-seed comparisons using paired
  statistics? multiple-comparison handling in the sortable tester output?).
- **Watch-list triage**: the one-offs (Enter the Infinite x11, Hybrid "could not simulate" counts, Felidar Sovereign unanswered).
  Cheap to reproduce, occasionally exposes a systemic bug.

## Suggested order and budget shape

1. Settle two small design questions with the user (lock marking; card-advantage definition) — minutes, no Fable needed.
2. Item 1 (swap tester) as the main Fable block; keep one session per stage (design → estimator+validation → runner → report).
3. Item 2 + 3 as a second block; they share the same Java profiling context, so run them back to back.
4. Fill remaining budget with the standing review/audit tasks.

Practical notes: a long run on this Windows box shares the working tree (see memory: shared tree, default `--jobs`, check
`--out` before launching). Commit per stage so a long autonomous session can't strand uncommitted work; run `fishpond check`
before each push.
