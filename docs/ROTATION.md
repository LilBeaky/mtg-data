# Rotation map (`scripts/rotation.py`)

The user's three filters for a new deck concept, as a tool, run against the paper decks (`decks/paper_decks.txt`):

1. **Table feel**: does it play differently from the decks already built?
2. **Card-pool overlap**: does it bleed staples from same-color decks at a similar power level?
3. **Rotation room**: is there room in the rotation for another deck at this speed and bracket?

```bash
python3 scripts/rotation.py                          # the map of the paper decks
python3 scripts/rotation.py --concept LIST           # a concept list through the three filters
python3 scripts/rotation.py --runs RUN [RUN...]      # sim speeds from Fishpond runs, not the snapshot
```
`--min-shared N` (staple table threshold, default 2), `--top N` (pairs shown, default 8). About a second; no network.

## Sections

**0 Decks**: colors, bracket (list header), the user's rank and uninterrupted win turn (`fishpond/yardstick.json`), the sim's
win turn median (fastest), commander turn and win rate. Sim numbers come from the yardstick's `_sim` snapshot (2026-10-17,
predates the turn plan) unless `--runs` is given. Speed tier is the user's win turn: fast T5 or less, mid T6-7, slow T8+. A
deck with no win turn reads "no estimate"; a concept can set one with a `# speed: N` header.

**1 Table feel**: two scores per pair, both relative to this set of decks (> 0 more alike than the typical pair, < 0 less,
1 identical), so read the order and the sign, not the size.
- *tags*: nonland cards' Scryfall oracle tags plus their parent tags, each weighted by how rare it is in the whole card pool,
  quantity ignored. Leads the sort.
- *shape*: card-type mix, average MV, share of MV 2 or less, and role counts (categories.py: strict mana producers, draw
  engines, spot removal, wipes, counters, tutors, recursion, protection, sac outlets). Half weight.
"Leans on" lists each deck's most distinctive tags against the others. Role counts are oracle-tag counts (candidate lists that
overcount, §5 step 4), fine for comparing decks, not for K.

**2 Card-pool overlap**: nonbasic cards shared by pairs that share a color and sit within one bracket, spells and lands split,
priced at the cheapest printing. Then every card in 2+ paper decks at any color or power, with the cost of the extra copies:
physical copies are the constraint, so each line is a copy to own twice or a card that moves between decks.

**3 Rotation room**: decks per speed tier and bracket; with a concept, how many paper decks share its cell.

## Limits

Static reads from the lists. Tag similarity sees what cards do, not how the deck sequences them (two decks can share tags and
still feel different at the table); the plan lines in each list's header are the tiebreak. The sim speeds are a snapshot from
an older pilot. Sanar has no yardstick entry yet: add its rank and win turn to `fishpond/yardstick.json` when the user gives them.
