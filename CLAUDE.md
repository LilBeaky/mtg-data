# CLAUDE.md

## Read docs/USE_INSTRUCTIONS.md first. This is not optional.

Before you answer any card, rules, deck, audit, odds, combo, bracket or simulation question, read `docs/USE_INSTRUCTIONS.md` in full and follow it. It is the operating manual for this repo: which tool answers which question (§2), the audit procedure (§5), and the rules for reading the data. The user relies on it for everything that matters here.

- Never answer a card question from memory. The repo is the source of truth.
- Run every audit through §5, step by step and in order. Running `audit.py` and reporting its output is not an audit.
- When a tool in the §2 table answers the question, use it. Don't write a custom query.
- When a task uses a tool that has its own doc (Fishpond, goldfish, tutors, stats math, land base), read the doc that §2 points to before running the tool. `docs/README.md` indexes every doc and its status (live, active plan, frozen).
- After the conversation is compacted or summarized, read USE_INSTRUCTIONS.md again. A summary of it is not a substitute.

## Where this machine differs from USE_INSTRUCTIONS.md

These lines override USE_INSTRUCTIONS.md only where the two conflict. Everything else in it applies as written.

- The repo is already local. Skip the re-clone in §1. Instead, `git fetch` and compare with origin/main.
- This is Windows. Run `python`, not `python3`, for scripts and for `python -m fishpond`. Inline `python -c` commands and scratch scripts need `PYTHONIOENCODING=utf-8`; the repo's own scripts set it themselves.
- Push with `git push origin HEAD:main`. Other sessions commit in this same working tree, so stage only your own files, fetch and rebase before pushing, and never force-push.
- The first `java` on PATH is a 32-bit Java 8. Fishpond picks the modern JDK itself; a hand-run `java` command must not use the one on PATH.

## Fishpond working rules

- Before any run, print the resolved `--out` folder and confirm that it doesn't exist yet.
- Test a change with targeted runs: the 2-3 pods that hold the affected decks, about 15 games each. Ask before launching a full 150-game study.
- A paired A/B run on a subset of pods must reuse each pod's seed from the baseline's `meta.json` (pod i gets S+100*i).
- Keep the default `--jobs`. Higher values starve each JVM of heap.
- Pilot rules apply to every seat, never only to the deck under test.
- Fix Forge bugs at the root, with a patch in `fishpond/forge_patches` and an entry in `docs/FORGE_ISSUES.md`. Don't accept fallbacks. Ask before posting anything upstream.
- Don't edit `fishpond/` while a run is in progress.
