"""Fishpond report: goldfish's layout (scripts/sim_report.py) first, then Fishpond's own sections."""
import os, re, sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import sim_report as sr  # noqa: E402
from . import metrics as mx  # noqa: E402

PILOT_ERRORS = {"surge_trap", "oracle_trap"}      # tags that mark a pilot decision, not the deck or the rules
DEATH_LABELS = {"decked": "drew from an empty library", "life": "life total reached 0", "poison": "poison",
                "commander damage": "commander damage", "conceded": "conceded", "opponent alternate win": "an opponent's alternate win",
                "spell effect": "a spell's lose-the-game effect", "unknown": "unknown"}

def pct(v): return sr.pct(v).strip()
def share(k, n): return pct(k / n) if n else "-"
def ci(k, n):
    lo, hi = sr.ci95(k, n)
    return f"95% CI {100 * lo:.0f}-{100 * hi:.0f}%"

def pod_line(records, engine="harness"):
    pods = Counter(" | ".join(f"seat {p['seat']} {p['deck']}" + (f" (B{p['bracket']})" if p.get("bracket") else "") +
                              (f" [{p['ai']}]" if p.get("ai") and p["ai"] != "Default" else "") for p in r["pod"]) for r in records)
    if len(pods) == 1: return "pod: " + next(iter(pods))
    return f"pods ({len(pods)} different seat orders/lineups, sampled per {'game' if engine == 'harness' else 'chunk of 5'}): " + "; ".join(f"{k} ×{v}" for k, v in pods.most_common(4)) + ("; ..." if len(pods) > 4 else "")

def mode_of(records):
    kinds = {p["kind"] for r in records for p in r["pod"]}
    if kinds == {"dummy"}: return "vacuum: 3 dummies"
    if "dummy" in kinds: return "mixed pod: real decks + dummies"
    return "real pod: 3 opponent decks"

def groups_for(meta_track, extra_track, key, hero):
    groups, seen = [], set()
    for t in list(dict.fromkeys(list(meta_track or []) + list(extra_track or []))):
        label, sep, rx = t.partition("=")
        if not sep: label, rx = t, "^" + re.escape(t) + "$"
        try: groups.append((label, re.compile(rx, re.I)))
        except re.error as ex: sys.exit(f"fishpond: --track {t!r}: bad pattern ({ex})")
    for k in key:
        ln = hero.forge.get(k, k)
        if not any(rx.search(ln) for _, rx in groups) and k in hero.names():
            groups.append((k, re.compile("^" + re.escape(ln) + "$")))
    return groups

PILOT_TAG_LABELS = {"surge_trap": "decked in the turn Primal Surge resolved (surge_trap)",
                    "oracle_trap": "win-the-game card cast while draw triggers decked you first (oracle_trap)"}
HEADLINE_REFS = 6                                  # game references shown per pilot-error line

def _refs(xs, k=HEADLINE_REFS):
    return ", ".join(xs[:k]) + (f", +{len(xs) - k} more" if len(xs) > k else "")

def _ref(x, strip):
    """pilot.py's example 'POD gG s1 tT (own N) detail' as 'gG T N (t T) detail'; the pod name is kept for studies."""
    if strip and x.startswith(strip + " "): x = x[len(strip) + 1:]
    x = re.sub(r" s1\b", "", x, count=1)
    x = re.sub(r"\bt(\d+) \(own (\d+)\)", r"T\2 (t\1)", x)
    return re.sub(r"\bown (\d+)-(\d+)\b", r"T\1-T\2", x)

def hero_pilot_errors(runs, records, strip_tag=True):
    """Seat 1's pilot failures (fishpond/pilot.py) in these records: [(label, [refs])], or None when the logs can't be read."""
    from . import pilot
    from collections import defaultdict
    if not runs: raise FileNotFoundError("no run folder")
    ev = defaultdict(list)
    for run in runs:
        meta = __import__("json").load(open(os.path.join(run, "meta.json"), encoding="utf-8"))
        hero = meta.get("commander") or os.path.basename(meta.get("deck", "you"))
        tag = os.path.basename(os.path.normpath(run))
        logs = pilot.game_logs(run)
        for r in records:
            if r.get("_pod") not in (None, tag): continue      # a study's records carry their pod
            g = logs.get(r.get("log_id"), defaultdict(list, life0={}))
            for f in pilot._seats_of(r, g, hero, tag):
                if f["seat"] != "1": continue
                for name, xs in f["ev"].items(): ev[name].extend(_ref(x, tag if strip_tag else None) for x in xs)
    return [(label, ev[name]) for name, label, _ in pilot.FAILURES if ev.get(name)]

def print_headline(label, records, runs, meta=None, strip_tag=True):
    """The top-of-report summary: win rate with its interval, how the deck wins and loses, and its pilot errors with
    game and turn references (goldfish's report layout follows it unchanged)."""
    n = len(records)
    if not n: return
    w = sum(1 for r in records if r["result"] == "win")
    los = [r for r in records if r["result"] == "loss"]
    unf = [r for r in records if r["result"] == "draw"]
    mode = mode_of(records)
    sim = (meta or {}).get("sim")
    print(f"## HEADLINE: {label} | {n} games | {mode}" + (f" | lookahead {sim}" if sim else ""))
    tagged = [r for r in los if set(r.get("tags", [])) & PILOT_ERRORS]
    line = f"win rate      {share(w, n)} ({w} of {n}), {ci(w, n)}"
    if tagged and n > len(tagged):
        rest = n - len(tagged)
        line += f"; {share(w, rest)} ({w} of {rest}, {ci(w, rest)}) without the {len(tagged)} pilot-error loss(es)"
    if tagged and len(tagged) / len(los) > 0.2: line += ". Pilot-sensitive: read the headline rate as a floor"
    print(line)
    if w:
        routes = Counter(r.get("route") or "?" for r in records if r["result"] == "win")
        wt = sorted(r["end_t"] for r in records if r["result"] == "win" and r.get("end_t") is not None)
        print(f"how it wins   {w}: " + " | ".join(f"{k} {v} ({share(v, w)})" for k, v in routes.most_common(6))
              + (f"; on your turn P10 T{sr.q(wt, .1)} / median T{sr.q(wt, .5)} / P90 T{sr.q(wt, .9)}" if wt else ""))
    else:
        print("how it wins   no wins")
    if los:
        seat_deck = lambda r, k: next((p["deck"] for p in r.get("pod") or [] if p["seat"] == k), f"seat {k}")
        by_route, killers = Counter(), {}
        for r in los:
            l = r["loss"]
            rt = l.get("route") or l.get("why") or "?"
            if l.get("src") and l.get("why") in ("alternate win", "spell effect", "opponent alternate win"): rt += f": {l['src']}"
            by_route[rt] += 1
            k = "you" if l.get("by") == 1 else seat_deck(r, l["by"]) if l.get("by") else None
            if k: killers.setdefault(rt, Counter())[k] += 1
        lt = sorted(r["loss"]["t"] for r in los if r["loss"].get("t") is not None)
        parts = []
        for k, v in by_route.most_common(6):
            kl = killers.get(k)
            parts.append(f"{k} {v} ({share(v, len(los))}" + (f"; by " + ", ".join(f"{d.split(',')[0]} {c}" for d, c in kl.most_common(3)) if kl else "") + ")")
        print(f"how it loses  {len(los)}: " + " | ".join(parts)
              + (f"; on your turn P10 T{sr.q(lt, .1)} / median T{sr.q(lt, .5)} / P90 T{sr.q(lt, .9)}" if lt else ""))
        src = Counter(r["loss"]["src"] for r in los if r["loss"].get("by") not in (None, 1) and r["loss"].get("src"))
        if src: print("  killing blows: " + " | ".join(f"{k} {v}" for k, v in src.most_common(5)))
    else:
        print("how it loses  no losses")
    if unf:
        why = Counter({"cap": "turn cap"}.get(r.get("stop"), r.get("stop")) if r.get("stop") not in (None, "natural")
                      else "no winner" for r in unf)
        print(f"unfinished    {len(unf)}: " + " | ".join(f"{k} {v}" for k, v in why.most_common()))
    pod = "" if strip_tag else "POD "
    print(f"pilot errors  (your seat only; {pod}gGAME TYOUR-TURN (tTABLE-TURN); open one: python3 -m fishpond show "
          f"{'POD_DIR' if pod else 'RUN_DIR'} GAME --log)")
    rows = []
    for t in sorted(PILOT_ERRORS):
        xs = [f"{(r['_pod'] + ' ') if r.get('_pod') and not strip_tag else ''}g{r['game']} T{r['loss']['t']}"
              for r in tagged if t in r.get("tags", [])]
        if xs: rows.append((PILOT_TAG_LABELS.get(t, t), xs))
    try:
        rows += [(lab, xs) for lab, xs in hero_pilot_errors(runs, records, strip_tag) if lab != "decked itself"]
        read = True
    except Exception as e:                    # an old run without logs: say so, never print a false "none"
        read = False
        print(f"  failure scan not read ({type(e).__name__}: {e}); only the record's tags are shown")
    for lab, xs in rows:
        games = len({x.split(" ")[0] if strip_tag else " ".join(x.split(" ")[:2]) for x in xs})
        print(f"  {lab} x{len(xs)}" + (f" in {games} games" if games != len(xs) else "") + f": {_refs(xs)}")
    if not rows and read: print("  none found")
    print()

def print_header(meta, records, ex):
    n = ex["n"]
    print(f"=== FISHPOND: {meta['commander']} | {meta['cards']} cards | {n} games | {mode_of(records)} | Forge {meta['forge']} | "
          f"engine {meta['engine']} | seed {meta['seed']} ===")
    sim = f", lookahead {meta.get('sim', 'off')}" if meta.get("engine") == "harness" else ", no lookahead (cli engine)"
    osim = f"; real opponents' lookahead {meta.get('opp_sim', 'off')}" if any(p["kind"] != "dummy" for r_ in records for p in r_["pod"]) else ""
    print(pod_line(records, meta.get("engine", "harness")) + f"  (you: seat 1, AI {meta.get('hero_ai', 'Default')}{sim}{osim}; every player at 40 life)")
    if "pilot" in meta:
        print("pilot: " + (f"on{' for your seat only (opponents on stock Forge AI)' if meta.get('pilot_seats') == 'you' else ''} (tutor policy, {len(meta.get('pilot_patches') or [])} AI patch(es), {meta.get('overrides', 0)} card override(s); docs/FORGE_PLAN.md 'Pilot policy')"
                           if meta["pilot"] else "off (FISHPOND_PILOT=off: stock Forge AI, for A/B runs)"))
    if meta.get("engine") == "harness" and meta.get("sim", "off") != "off":
        pt = sum((r_.get("end") or {}).get("sim_paused_turns", 0) for r_ in records)
        pg = sum(1 for r_ in records if (r_.get("end") or {}).get("sim_pauses"))
        fb = sum(1 for r_ in records if (r_.get("end") or {}).get("sim_fallback"))
        ht = sum(r_.get("hero_turns", 0) for r_ in records)
        why = {}
        for r_ in records:
            for k, v in ((r_.get("end") or {}).get("sim_pause_why") or {}).items(): why[k] = why.get(k, 0) + v
        labels = {"prepared": "a prepared card on the battlefield, #1",      # older runs also paused for #2 (now patched)
                  "eliminated_owner": "an eliminated player's leftover object, #2", "eliminated_in_combat": "a combat naming an eliminated player, #2",
                  "stale_combat_card": "a combat holding a card that has moved, #2"}
        whys = "; ".join(f"{labels.get(k, k)}: {v}" for k, v in sorted(why.items())) or "Forge states its lookahead can't copy"
        dfb = sum((r_.get("end") or {}).get("sim_decision_fallbacks", 0) for r_ in records)
        dfg = sum(1 for r_ in records if (r_.get("end") or {}).get("sim_decision_fallbacks"))
        print(f"lookahead: paused in {pg} game(s), {pt} of {ht} of your turns ({whys}; docs/FORGE_ISSUES.md); "
              f"{dfb} decision(s) in {dfg} game(s) remade without lookahead after Forge's search threw; "
              f"{fb} game(s) replayed without lookahead after a crash in Forge's simulation code")
        srch = {"n": 0, "capped": 0, "games": 0, "max_nodes": 0, "max_ms": 0}
        for r_ in records:
            hs = [v for k, v in ((r_.get("end") or {}).get("searches") or {}).items() if k.startswith("Ai(1)-")]
            for v in hs:
                srch["n"] += v["n"]; srch["capped"] += v["capped"]; srch["games"] += bool(v["capped"])
                srch["max_nodes"] = max(srch["max_nodes"], v["max_nodes"]); srch["max_ms"] = max(srch["max_ms"], v["max_ms"])
        if srch["n"]:
            print(f"  your searches: {srch['n']}, {srch['capped']} cut by the position budget (in {srch['games']} game(s); "
                  f"-Dfishpond.simMaxNodes, docs/FORGE_ISSUES.md #5); largest {srch['max_nodes']} positions, longest {srch['max_ms'] / 1000:.0f}s")
            dec = [(r_.get("game"), d) for r_ in records for k, v in ((r_.get("end") or {}).get("searches") or {}).items()
                   if k.startswith("Ai(1)-") for d in v.get("decisions") or []]
            for g, d in sorted(dec, key=lambda x: -x[1]["positions"])[:5]:      # the biggest decisions, each in full
                b, ru = d["best"], d["runner_up"]
                print(f"  game {g} table turn {d['t']} {d['phase']}: {d['positions']} positions, {d['ms'] / 1000:.0f}s"
                      + (" (budget hit)" if d["capped"] else ""))
                print(f"    chose {d['chosen']} ({b['score']}); runner-up {ru['play']} ({ru['score']})")
                if len(d["line"]) > 1: print(f"    planned line: {' -> '.join(d['line'])}")
                for o in d["cut"]:
                    print(f"    cut by the budget: {o['play']} ({o['score']}, {o['depth']}: "
                          + ("searched partway" if o["depth"] == "partial" else "scored one play ahead only") + ")")
        kinds = {}
        for r_ in records:
            for d in (r_.get("end") or {}).get("sim_decision_log") or []:
                at = (d.get("at") or "").split(" < ")
                key = (d.get("exc", "").split(":")[0].split(".")[-1] + " at " + (at[0] if at else "?"))
                k = kinds.setdefault(key, {"n": 0, "seats": {}, "ex": d, "game": r_.get("game")})
                k["n"] += 1; k["seats"][d.get("seat", "?")] = k["seats"].get(d.get("seat", "?"), 0) + 1
        for key, k in sorted(kinds.items(), key=lambda x: -x[1]["n"]):
            eg = k["ex"]
            seats = ", ".join(f"{s.split('-', 1)[-1]} {n}" for s, n in k["seats"].items())
            print(f"  search fallback x{k['n']} ({seats}): {key}; e.g. game {k['game']} table turn {eg.get('t')} {eg.get('phase')}, "
                  f"stack [{eg.get('stack') or 'empty'}], played {eg.get('played')}")
    gm = [m / 1000 for m in ex["game_ms"] if m]
    if gm:
        print(f"game time (one CPU per game): median {sr.q(gm, .5):.0f}s, P90 {sr.q(gm, .9):.0f}s, max {max(gm):.0f}s; "
              f"{len(gm)} games = {sum(gm) / 60:.0f} CPU-minutes, {meta.get('wall', 0) / 60:.1f} min wall on {meta.get('jobs', 1)} worker(s)")
    r = ex["results"]
    w, l, d = r.get("win", 0), r.get("loss", 0), r.get("draw", 0)
    print(f"results: won {w} ({share(w, n)}, {ci(w, n)}) | lost {l} ({share(l, n)}) | unfinished {d} ({share(d, n)}"
          + (": " + ", ".join(f"{k} {v}" for k, v in ex["draws"].items()) if d else "") + ")")
    if ex["routes"]: print("wins by route: " + " | ".join(f"{k} {v}" for k, v in ex["routes"].most_common()))
    if ex["losses"]: print("losses by reason: " + " | ".join(f"{k} {v}" for k, v in ex["losses"].most_common()))
    dl = Counter(r_["loss"].get("last_cast") or "-" for r_ in records if r_["result"] == "loss" and r_["loss"]["why"] == "decked")
    if dl: print("decked after casting (your last spell before the loss): " + " | ".join(f"{k} {v}" for k, v in dl.most_common(6)))
    wt = sorted(r_["end_t"] for r_ in records if r_["result"] == "win")
    lt = sorted(r_["loss"]["t"] for r_ in records if r_["result"] == "loss")
    if wt or lt:
        print("game length in your turns: " + (f"wins P10 T{sr.q(wt, .1)} / median T{sr.q(wt, .5)} / P90 T{sr.q(wt, .9)}" if wt else "no wins")
              + (f" | losses P10 T{sr.q(lt, .1)} / median T{sr.q(lt, .5)} / P90 T{sr.q(lt, .9)}" if lt else ""))
    mg = [r_.get("mulligans", 0) for r_ in records]
    if mg:
        ks = Counter(r_.get("kept") or 7 for r_ in records)
        print(f"mulligans: took at least one in {share(sum(1 for x in mg if x), n)} of games (the first is free in multiplayer, rule "
              f"103.5c; Forge's own keep logic); kept " + ", ".join(f"{k}: {share(v, n)}" for k, v in sorted(ks.items(), reverse=True)))
    order = ex["order"]
    if order:
        print("turn order: " + " | ".join(f"{('1st', '2nd', '3rd', '4th')[o - 1]} {v[0]} games (won {share(v[1], v[0])})"
                                          for o, v in sorted(order.items())))
    tags = ex["tags"]
    if tags:
        print("pilot tags: " + " | ".join(f"{k} {v}" for k, v in tags.most_common())
              + "  (self_decked = you drew from an empty library; surge_trap = decked in the turn Primal Surge resolved: the AI "
                "takes every optional put until the library is empty; oracle_trap = an empty-library win card was cast while draw "
                "triggers decked you first. Tagged losses are pilot decisions inside real rules, not rules errors)")
    pilot = sum(1 for r_ in records if r_["result"] == "loss" and set(r_.get("tags", [])) & PILOT_ERRORS)
    if pilot:
        rest = n - pilot
        print(f"excluding {pilot} loss(es) tagged as pilot errors ({', '.join(sorted(PILOT_ERRORS))}): won {w} of {rest} "
              f"({share(w, rest)}, {ci(w, rest)})" + (f". {share(pilot, l)} of losses are pilot errors: the deck is pilot-sensitive, "
              "read the headline win rate as a floor" if l and pilot / l > 0.2 else ""))
    to = [r_.get("ai_timeouts", 0) for r_ in records]
    if any(to):
        hu = sum(r_.get("ai_hurried", 0) for r_ in records)
        print(f"WARNING: {sum(to)} AI decision(s) ran past Forge's time limit in {sum(1 for x in to if x)} game(s)"
              + (f" ({hu} finished in hurry mode without the one-move check, Forge patch 45; {sum(to) - hu} given up as a pass)" if hu else "")
              + ": those games depend on machine load and won't replay exactly (the harness raises the limit to 120 s; the cli engine can't)")
    if ex["dummy"]:
        print(f"WARNING: dummies acted in {len(ex['dummy'])} game(s), e.g. game {ex['dummy'][0][0]}: {ex['dummy'][0][1][:3]}. "
              "A dummy must never cast; check the dummy deck.")
    elif "dummy" in {p["kind"] for r_ in records for p in r_["pod"]}:
        print("dummies: never cast or attacked (checked every game)")

def print_opponents(label, records):
    """Real-opponent pods: who won the pod, and per opponent deck how the user's deck did against it."""
    if all(p["kind"] == "dummy" for r in records for p in r["pod"]): return
    n = len(records)
    seat_deck = lambda r, k: next((p["deck"] for p in r["pod"] if p["seat"] == k), "?")
    win = Counter("you" if r.get("winner") == 1 else seat_deck(r, r["winner"]) if r.get("winner") else "nobody (cap or clock)" for r in records)
    print(f"\n## {label}: opponents (real decks play on after you die, so the pod winner is known when one emerged)")
    print("pod won by: " + " | ".join(f"{k} {v} ({share(v, n)})" for k, v in win.most_common()))
    decks = sorted({p["deck"] for r in records for p in r["pod"] if p["kind"] != "dummy"})
    rows = []
    for d in decks:
        rs = [r for r in records if any(p["deck"] == d for p in r["pod"])]
        seats = lambda r: {p["seat"] for p in r["pod"] if p["deck"] == d}
        killed = sum(1 for r in rs if r["result"] == "loss" and r["loss"].get("by") in seats(r))
        killed_by_you = sum(1 for r in rs for x in r["deaths"] if x["seat"] in seats(r) and x["by"] == 1)
        won = sum(1 for r in rs if r.get("winner") in seats(r))
        bk = next((p.get("bracket") for r in rs for p in r["pod"] if p["deck"] == d), None)
        rows.append(f"{d}" + (f" (B{bk})" if bk else "") + f": in {len(rs)} games, you won {share(sum(1 for r in rs if r['result'] == 'win'), len(rs))}, "
                    f"it killed you {killed}, you killed it {killed_by_you}, it won the pod {won}")
    print("by opponent deck: " + " | ".join(rows))
    how = Counter(f"{r['loss']['route']}" + (f" ({seat_deck(r, r['loss']['by'])})" if r["loss"].get("by") not in (None, 1) else "")
                  for r in records if r["result"] == "loss")
    if how: print("how you died: " + " | ".join(f"{k} {v}" for k, v in how.most_common(8)))
    src = Counter(r["loss"]["src"] for r in records if r["result"] == "loss" and r["loss"].get("by") not in (None, 1) and r["loss"].get("src"))
    if src: print("killing blow (biggest share of the final life change): " + " | ".join(f"{k} {v}" for k, v in src.most_common(8)))

def wincons(hero):
    """The hero's cards whose Oracle text can win the game outright (watch list for pilot blind spots)."""
    import mtg
    out = []
    for n in sorted(hero.names()):
        c = mtg.find(n)[0]
        if c and "win the game" in mtg.text_of(c).lower(): out.append(c["name"])
    return out

def print_cards(label, ex, hero, meta, T):
    n = ex["n"]
    print(f"\n## {label}: cards (share of games cast; median first cast turn; avg casts per game)")
    top = sorted(ex["cast_games"].items(), key=lambda kv: (-kv[1], kv[0]))[:15]
    print("cast most: " + " | ".join(f"{c} {share(k, n)} T{sr.q(ex['cast_turn'][c], .5)} ×{ex['cast_n'][c] / n:.1f}" for c, k in top))
    keys = meta.get("key") or []
    if keys:
        L = lambda c: hero.forge.get(c, c)
        print("key cards: " + " | ".join(f"{c} cast {share(ex['cast_games'][L(c)], n)}" + (f" (median T{sr.q(ex['cast_turn'][L(c)], .5)})" if ex['cast_turn'][L(c)] else "")
                                         + (f", won {share(ex['win_with'][L(c)], ex['games_with'][L(c)])} of games it was cast or entered"
                                            if ex['games_with'][L(c)] else "") for c in keys))
    tu = ex.get("tutor") or {}
    if tu.get("games"):
        print(f"tutoring (your library searches that put a card into hand or play; avg per game): {tu['searches'] / n:.2f} searches "
              f"({tu['lands'] / n:.2f} for lands), {tu['digs'] / n:.2f} digs")
        if tu["nonland"]:
            print("  tutor targets (times fetched, avg per game): " + " | ".join(f"{c} {k / n:.2f}" for c, k in tu["nonland"].most_common(10)))
            top = sorted(tu["by_src"].items(), key=lambda kv: -sum(kv[1].values()))[:4]
            print("  by tutor: " + "; ".join(f"{src}: " + ", ".join(f"{c} {k}" for c, k in picks.most_common(4)) for src, picks in top))
        po = tu.get("policy") or {}
        if po.get("n"):
            print(f"  pilot policy (harness/PilotPolicy.java): {po['n']} of your searches/digs decided, Forge's own pick kept in "
                  f"{share(po['agree'], po['n'])}" + (f"; {po['full']} by full lookahead among the policy's top 3" if po.get("full") else "")
                  + (f"; opponents' decisions {po['opp_n']}" if po.get("opp_n") else ""))
            if po["layers"]:
                print("  policy overrode Forge because of: " + ", ".join(f"{k} {v}" for k, v in po["layers"].most_common()))
            if po["swaps"]:
                print("  biggest changes (tutor: Forge's pick -> policy's pick, times): " + " | ".join(
                    f"{src}: {f} -> {p} {k}" for (src, f, p), k in po["swaps"].most_common(6)))
        elif po.get("on") is False and tu.get("games"):
            pass
        if meta.get("key"):
            print(f"  '# key:' cards fetched in {tu['key_picked']} of {tu['searches']} searches; {tu['key_left']} other searches happened "
                  "while a key card was still in the library (it may not have been a legal target for that tutor)")
    wc = wincons(hero)
    if wc:
        print("win-condition cards (Oracle text says 'win the game'): " + " | ".join(
            f"{c}: cast in {ex['cast_games'][hero.forge.get(c, c)]} games, won with it in "
            f"{sum(1 for r in ex.get('records', []) if r.get('route') and hero.forge.get(c, c) in r['route'])}" for c in wc))
    eh = ex.get("end_hand")
    if eh: print("left in hand when the game ended (share of games; dead-card candidates): "
                  + " | ".join(f"{c} {share(k, n)}" for c, k in eh.most_common(10) if k / n >= 0.1))
    never = sorted(c for c in hero.names() if not ({c, hero.forge.get(c, c)} | {f.strip() for f in c.split(" // ")}) & ex["seen"])
    if never: print(f"never cast, played or seen entering in {n} games ({len(never)}): " + "; ".join(never))
    ai = sorted(c for c, f in hero.flags.items() if "All" in f)
    print("Forge AI can't play well (card script AI:RemoveDeck:All): " + ("; ".join(ai) if ai else "none")
          + ". Numbers involving these cards are a floor.")
    if ex["trig"]:
        print("your triggers (avg per game): " + " | ".join(f"{c} {v / n:.2f}" for c, v in ex["trig"].most_common(10) if v / n >= 0.05))
    cc = ex["cmd_casts"]
    if cc: print(f"commander casts per game: avg {sr.mean(cc):.2f}, max {max(cc)} (recasts pay tax)")

def print_all(meta, builds, approx_notes=None, run_dir=None):
    """builds: [(label, records, hero Deck)]. run_dir: the run's folder (its logs feed the headline's pilot errors)."""
    T = meta["turns"]
    approx_notes = approx_notes if approx_notes is not None else (mx.APPROX_CLI if meta["engine"] == "cli" else mx.APPROX_HARNESS)
    summaries = []
    for i, (label, records, hero) in enumerate(builds):
        groups = groups_for(meta.get("track"), meta.get("extra_track"), meta.get("key") or [], hero)
        res = mx.bundle(records, T, groups, [hero.forge.get(c, c) for c in hero.commanders], produced=hero.produced, identity=hero.identity)
        ex = mx.extras(records, hero, T)
        ex["records"] = records
        sm = sr.summary(res, groups)
        if "hand" in res["rec"]:
            for t in sm["turns"]: sm["turns"][t]["hand"]["leq1"] = round(sr.mean([1 if h <= 1 else 0 for h in res["rec"]["hand"][t]]), 4)
        summaries.append((label, sm, ex))
        if i == 0:
            rd = run_dir or meta.get("run_dir")
            for lab, recs, _ in builds:
                print_headline(meta.get("commander") or lab if len(builds) == 1 else f"{meta.get('commander') or ''} [{lab}]".strip(),
                               recs, [rd] if rd and os.path.isdir(rd) else [], meta)
            print_header(meta, records, ex)
        stops = [x for r in records for x in r.get("loops") or [] if x.get("event") == "stop"]
        if stops:
            from collections import Counter
            print(f"loop shortcuts (Forge patch 15, any seat): {len(stops)} stopped in {sum(1 for r in records if any(x.get('event') == 'stop' for x in r.get('loops') or []))} game(s): "
                  + " | ".join(f"{k} {v}" for k, v in Counter(f"{x['play']} ({x['player']}, {x['reason']}, {x['iterations']}x)" for x in stops).most_common(6)))
        else:
            r = ex["results"]
            print(f"\n=== {label}: won {r.get('win', 0)} of {ex['n']} ({share(r.get('win', 0), ex['n'])}, {ci(r.get('win', 0), ex['n'])}) ===")
            if ex["routes"]: print("wins by route: " + " | ".join(f"{k} {v}" for k, v in ex["routes"].most_common()))
            if ex["losses"]: print("losses by reason: " + " | ".join(f"{k} {v}" for k, v in ex["losses"].most_common()))
        pod = mode_of(records)
        sr.print_report(label, sm, T, groups, approx=set(approx_notes),
                        dev_title="development (P10/median/P90 over games; your turns; lands at end of turn, mana/colors/cmdr out "
                                  "at the start of your main phase with this turn's land drop, the rest cumulative; ≈ = see notes)",
                        opp_n=3, start_life=40,
                        title=f"combat and damage (3 opponents at 40 life; {pod}; cumulative, end of your turn)",
                        tail=f"attacked on {res['atk_turns']:.1f} of your turns per game (T1-T{T}). Opponents dead counts every "
                             f"opponent death (by you or another seat). A game that ended before T{T} repeats its final state.",
                        death_labels=DEATH_LABELS)
        kb = ex["kills_by"]
        if kb: print("opponent deaths by killer: " + " | ".join(f"{k} {v}" for k, v in kb.most_common()))
        print_opponents(label, records)
        from . import held
        held.print_section(records, meta.get("commander") or label)
        print_cards(label, ex, hero, meta, T)
    if len(summaries) > 1:
        extra = []
        def row(name, f): extra.append((name, [f(sm, ex) for _, sm, ex in summaries]))
        row("won", lambda sm, ex: share(ex["results"].get("win", 0), ex["n"]))
        row("lost: decked", lambda sm, ex: share(sum(v for k, v in ex["losses"].items() if k.startswith("decked")), ex["n"]))
        row("unfinished", lambda sm, ex: share(ex["results"].get("draw", 0), ex["n"]))
        sr.compare_table([(l, sm) for l, sm, _ in summaries], groups, T, title="Builds compared (same seeds and pods)", extra=extra)
    print("\nnotes:")
    for m, note in approx_notes.items(): print(f"  ≈ {note}")
    print(f"  pilot: Forge's AI plays every seat (decent at fair Magic, weak at combo sequencing). Read win rates with the loss "
          f"reasons and the AI-flag list; a win rate from {len(builds[0][1])} games is ±{50 * 1.96 / max(1, len(builds[0][1])) ** .5:.0f} pts at worst.")
    if meta["engine"] == "harness":
        print(f"  engine harness: every game is its own Forge match with its own seed (replayable alone); a game ends when the table "
              f"dies, when you've lost (with real opponents left it plays on for the pod result), or after your turn {meta.get('cap')} "
              "(unfinished: turn cap). Mulligans are Forge's own keep logic.")
    if meta["engine"] == "cli":
        print("  engine cli: Forge's stock sim, games chained in chunks of 5 per JVM (a game can't be replayed alone); "
              "when you die the other seats play on to the clock; mulligans are Forge's own keep logic.")
    total = sum(len(b[1]) for b in builds)
    print(f"  Forge {meta['forge']} | {total} games in {meta['wall']:.0f}s on {meta['jobs']} JVM(s) = {60 * total / max(1, meta['wall']):.1f} games/min "
          f"| seed {meta['seed']} | run saved in {meta['run_dir']} "
          f"(python3 -m fishpond show {meta['run_dir']} GAME --log)")
