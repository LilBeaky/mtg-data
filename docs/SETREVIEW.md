# Set reviews

`scripts/setreview.py`: which new cards matter to each of the user's paper decks. It has two parts: a daily watch, so no set drop or preview batch goes unnoticed, and per-deck review packets light enough to review every deck in parallel, one session per deck.

Scope: only the decks in `decks/paper_decks.txt` (the decks the user has built). Concepts and other people's lists stay out unless they're named with `--decks`.

## The watch (daily, automatic)

The refresh workflow (USE_INSTRUCTIONS §12) runs `setreview.py check` every day. It asks Scryfall for every paper first printing released in the last 150 days or not yet released (previews), and writes `data/new_cards.json`: per set, each new card and the date it was first seen. The day's commit message lists what arrived (`new cards: trk +12`).

- `mtg.py` and `audit.py` print `! set review pending, N new cards: ...` in every session while a set has cards no review covers. Tell the user when you see it.
- They print `! new-card watch last ran N days ago` if the check stops running for more than 3 days. Tell the user; the cause is the same as a stale refresh (§12).
- `setreview.py status` lists every watched set: release date, new-card count, previews, and review state.
- Reviews are recorded in `decks/set_reviews.txt` by `setreview.py done SET [--note TEXT]`, with the card count at the time. A set gains cards during preview season. Once its count passes the recorded one, it's pending again, and `build SET --since-review` packs only the cards that arrived after the review.
- A set the user doesn't want reviewed (a single promo, playtest cards): `done SET --note skipped`.
- An unreviewed set stays in the file after it ages out of the 150-day window, so nothing drops off unseen.

## Running a review

1. `python3 scripts/setreview.py status` and agree with the user on the set.
2. `python3 scripts/setreview.py build SET` (seconds). It fetches the set fresh from Scryfall, then writes one packet per paper deck to `runs/setreview/SET/<deck>.md` and the session prompts to `runs/setreview/SET/BRIEF.md`.
3. One session per deck, each started with its prompt from BRIEF.md. Start them in the repo folder itself, not in worktrees: `runs/` is gitignored, so a worktree can't see the packets. The sessions only write their own review file.
4. When the reviews are in, summarize across decks for the user (a card that several decks want, a card that's only good in one), then `setreview.py done SET`.

### What a packet holds

The deck's header (commander, color identity, bracket, plan, key cards, loops, packages), then **every** new card in the deck's color identity that the deck doesn't already run, with full oracle text (reminder text stripped). Nothing is filtered out except cards outside the color identity, banned cards, and released cards that aren't Commander-legal. Previews show `preview, legal from DATE`: Scryfall marks them not legal until release, so they're kept.

Cards are sorted into five sections. Each card carries a `why:` line with every label that applied:

1. **Search effects**, always shown: tutors and land searches, read by tutors.py's parser (what it finds and where it goes), plus any other "search ... library" wording.
2. **Nonbasic lands**, always shown: fixing (which of the deck's colors), utility, enters tapped, modal DFC land backs.
3. **Fits this deck**: shares engine words with the commander or the key/loop cards (their keyword abilities, the types they name, and deck-wide theme words), is or mentions a tribe the deck runs at 3x the usual share, matches a theme word the deck uses far more than average, or matches a header `package` rule (`text:` or `^name` parts).
4. **Role players**: ramp, card draw, removal, board wipes, counterspells, protection, recursion, graveyard hate, token makers, drain/win cards (oracle-text patterns; oracle tags and EDHREC lag new sets, so the packet doesn't use them).
5. **Everything else** in color identity.

The header also prints the filter's read of the deck (engine words, themes, tribes). The sections are a reading order, not a verdict. A card in section 5 can still be the best card for the deck.

## The review procedure (for each deck session)

The user wants generous reviews: a few cards too many is better than one missed.

1. Read `docs/USE_INSTRUCTIONS.md` (CLAUDE.md requires it), then the packet top to bottom, every card, then the deck file. If you have a memory note on how the user plays this deck, read it too: it overrides what the header implies.
2. Judge every card against the deck as the user plays it. Does it beat a card in the deck at its job? Does it add to the engine, open a new line, or cover a weakness (mana, card flow, interaction, protection)? Note bracket fit (Game Changers, combos, extra turns) per §8.
3. Tools, as in §2 and §6:
   - `mtg.py card -f` to batch-check any card you'll name, `rulings --grep` / `rule` for rules questions, `combos` / `near` on a scratch copy of the deck with the card added. Brand-new previews may be missing from the local card data until the next daily refresh: use the packet's text and say so.
   - For finalists only (the 2-3 cards you'd actually recommend), run the tool that measures the claim on a scratch copy of the deck with the swap made: `tutors.py` for a tutor (key-card access before vs after), `manasim.py` for ramp (commander on curve), `landbase.py` for a land (sources, count), `stats_math.py` for a role count. These take minutes each.
   - Not `audit.py` (too slow per candidate), `explorer.py` (EDHREC lags new sets), or Fishpond (Forge often lags new cards, and a swap test is a separate job; list candidates for it instead).
4. Scratch copies go in your scratchpad, never in `decks/`. Don't edit deck files or commit: the user builds their decks.
5. Write the review to the path in your prompt (`runs/setreview/SET/<deck>_review.md`):
   - **Headline**: one or two lines. Does this set matter to this deck, and how much?
   - **Strong adds**: card, what it would replace or which role it fills, why, and the tool evidence.
   - **Worth a look**: generous. Cards with a real case that you're less sure of.
   - **Search effects and lands**: one line each, with a verdict, including the ones you'd pass on.
   - **Passed over but notable**: one line each on why (cards the user might expect to see here).
   - **Swap-test list**: cards worth a Fishpond swap test once Forge supports them.
   Follow §5 step 10's tone: challenge the plan and pet cards with questions, not cut lists.

## Limits

- The packet's labels are text patterns. They over-label (a "removal" tag on a fight creature) more than they miss, and they never drop a card.
- Oracle tags and EDHREC data arrive weeks after a set. The review leans on oracle text and the repo's own tools.
- The watch covers paper first printings. A set's reprints only appear with `build SET --reprints`.
