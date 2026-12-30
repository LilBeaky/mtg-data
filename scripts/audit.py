#!/usr/bin/env python3
"""
audit.py — the default full deck audit for mtg-data. One command, every check.

USAGE
  python3 audit.py DECK.txt [options]

OPTIONS
  --commander NAME     if the list has no Commander section
  --bracket N          target bracket (default: read from a "bracket: N" header line)
  --play               skip your turn 1 draw (two-player games). Default: draw it, as every
                       player does in multiplayer (CR 103.8c); --draw is still accepted
  --k ROLE=N           confirmed count for a role; overrides tags. Repeatable:
                       --k protection=7 --k ramp=11
  --snapshot PATH      EDHREC snapshot to diff (default: newest match in snapshots/)
  --no-edhrec          skip the EDHREC section
  --min N / --limit N  passed to edhrec_diff.py diff
  --all-combos         passed to mtg.py deck
  --no-lists           hide the card list under each role (default: shown)
  --no-landbase        skip the landbase.py summary in section 2 (it adds ~10s, ~25s for 3+ colors)
  --no-sim             no manasim.py games: section 3 and landbase.py's count table use the exact
                       land-only formulas (faster; ramp only as a rough +1), and 4c gives tutors.py's
                       best-case odds only (no played columns, no tutor worth in games, no tutors to add)
  --no-tutors          skip section 4c (tutors.py; the played games take a few minutes)

SECTIONS
  1 Legality & bracket  mtg.py deck + GC allowance, 2-card combos, Permanent Fast Mana, extra-turn / MLD flags,
                        combos one card away (top 5; full list: mtg.py near DECK)
  2 Mana base           lands, tapped lands, MDFCs, ramp, opening-hand odds, landbase.py's land
                        count and swap plan (summary), colors: sources
                        per color and every card's odds of having its colors on curve
                        (flagged under 90% for the commander and package pieces, 80% otherwise)
  3 Commander on curve  lands-only floor, with 1-MV accelerants, and its colors; then manasim.py games
                        with every accelerant (rocks, dorks, land search, cost reducers that match
                        the commander, rituals) and tapped lands: on curve, a turn early, median
  4 Roles & odds        K per role from YOUR #tags > --k overrides > Scryfall oracle tags.
                        Flags K-SENSITIVE roles, where the count source moves the odds >= 15 pts
  4b Packages          Spellbook combos (<= 3 cards) and '# package:' header lines:
                        odds by T4/T6, natural draws vs. with tutors (a ceiling), as a table
  4c Tutors & key cards tutors.py on the same list: a headline (key cards, best case vs played,
                        widest gaps, the biggest dependency, strongest and weakest tutor, the best
                        tutor to add and the swap), then tutors.py's full report, every table and list:
                        tutors, chains, coverage, dependencies, key cards (yours and inferred),
                        packages with chains, tutor worth, tutors to add
  5 Density & flood     action vs mana in the first 12 cards
  6 EDHREC              edhrec_diff.py against the newest matching snapshot
  7 Manual checklist    what no script here can verify

Odds: exact hypergeometric, 7-card hand, London mulligan (see STATS_MATH.md).
"""
import os, re, sys, glob, subprocess, datetime

ACCEL_RESTRICT_RX = re.compile(r"spend this mana only")
ACCEL_VARIABLE_RX = re.compile(r"add [^.]*\bfor each\b|add x\b|add an amount of mana")
GENERIC_RX = re.compile(r"\{(\d+|X)\}")
HYBRID_GENERIC_RX = re.compile(r"\{\d+/[WUBRG]\}")

ROOT = os.path.dirname(os.path.abspath(__file__))       # .../scripts
REPO_ROOT = os.path.dirname(ROOT)                        # repo root
SNAPSHOTS_DIR = os.path.join(REPO_ROOT, "snapshots")
sys.path.insert(0, ROOT)
import mtg
import stats_math as sm
import tutors as tu
from categories import CATEGORIES, STRICT, AUDIT_ROLES, USER_SYNONYMS

SENSITIVE_PTS = 15
STALE_DAYS = 30
MLD_RX = re.compile(
    r"(destroy|exile)s? all [\w, ]*?lands\b|sacrifices? (all|half|x|that many) (of their |nonbasic )?lands"
    r"|lands (don't|do not) untap|can't untap more than|each (player|opponent) sacrifices .{0,25}lands", re.I)
FLAG_ONLY = {"extra_turns"}          # reported in section 1, not as a role row
SUBSET_ROLES = {"spot_removal", "reanimation", "mana_producers"}   # narrower copies of removal/recursion; shown only on request


# ---------- helpers ----------
def pct(p):
    return f"{100 * p:5.1f}%"

def is_land(c):
    return "Land" in c.get("type_line", "").split("//")[0]

def is_mdfc_land(c):
    faces = c.get("card_faces") or []
    return (not is_land(c)) and c.get("layout") == "modal_dfc" and len(faces) > 1 and "Land" in (faces[1].get("type_line") or "")

def tapped_kind(c):
    """'always' / 'conditional' / None, from oracle text."""
    if "Basic" in c.get("type_line", ""):
        return None
    t = mtg.text_of(c)
    if re.search(r"enters( the battlefield)? tapped", t):
        return "conditional" if re.search(r"tapped unless|if you don't|if you do not|unless you", t, re.I) else "always"
    if "onto the battlefield tapped" in t and "earch" in t:     # tapped fetches (Evolving Wilds)
        return "conditional" if "untap that land" in t else "always"
    return None

def slug(name):
    """EDHREC slug, the same as explorer.py's (front face only: a prepare commander like
    'Sanar, Unfinished Genius // Wild Idea' is 'sanar-unfinished-genius')."""
    import explorer
    return explorer.slug(name)

PETS = set()
def names_str(items):
    """Every name, sorted (nothing cut)."""
    return "; ".join(n + (" [pet]" if n in PETS else "") for n in sorted(items))

def parse_args(argv):
    o, pos, i = {"k": {}}, [], 0
    while i < len(argv):
        a = argv[i]
        if a in ("--commander", "--bracket", "--snapshot", "--min", "--limit", "--k"):
            if i + 1 >= len(argv):
                sys.exit(f"{a} needs a value")
            v = argv[i + 1]; i += 2
            if a == "--k":
                r, _, n = v.partition("=")
                o["k"][r.strip()] = int(n)
            else:
                o[a[2:]] = v
            continue
        if a in ("--play", "--draw", "--no-edhrec", "--all-combos", "--no-lists", "--no-landbase", "--no-sim", "--no-tutors"):
            o[a[2:]] = True; i += 1; continue
        pos.append(a); i += 1
    if not pos:
        print(__doc__); sys.exit(1)
    o["path"] = pos[0]
    return o


def print_colors(r, lists=True):
    if "error" in r:
        print(f"  colors: not computed ({r['error']})"); return
    print("  colors (lands that make it; fetches count what they can find | + rocks/dorks/MDFCs):")
    for col, (ln, alln, ref) in r["per_color"].items():
        extra = f" (+{alln - ln})" if alln > ln else ""
        print(f"    {col}: {ln:>2} lands{extra:<6} | 1 pip on T1 {pct(ref[0][1])} | 2 pips on T2 {pct(ref[1][1])} | 3 pips on T3 {pct(ref[2][1])}")
    if r.get("restricted"):
        print(f"    not counted (restricted mana, spendable only on some spells): {'; '.join(r['restricted'])} — add them back mentally for the spells they can pay for")
    fl = r["flagged"]
    if not fl:
        print("  on-curve colors: nothing flagged (every colored card ≥ 80%, commander and package pieces ≥ 90%)")
        return
    print(f"  on-curve colors flagged ({len(fl)}; given enough lands: lands only / with cheap rocks, dorks, MDFCs):")
    for row in fl:
        tag = " [commander]" if row["cmdr"] else " [package]" if row["key"] else ""
        fix = row.get("fix")
        hint = (f" — ~{fix[0]} more {fix[1]} source{'s' if fix[0] > 1 else ''} for {int(row['threshold'] * 100)}%" if fix
                else " — no single-color land swap of ≤8 fixes it" if "fix" in row else "")
        print(f"    {row['name']} {row['cost']} on T{row['mv']}{tag}: {pct(row['lands'])} / {pct(row['rocks'])}{hint}")

def print_packages(r, on_play):
    print(f"\n## 4b. Packages (static: natural draws, then with tutors counted as the piece they find, so a ceiling)")
    if "error" in r:
        print(f"  not computed ({r['error']})"); return
    pks = r["packages"]
    if not pks:
        print("  none: no Spellbook combo of ≤3 cards in the list, and no '# package:' header lines "
              "(e.g. '# package: Engine = ^Myojin of + text:proliferate')")
        return
    turns = sorted({T for pk in pks for T in pk["odds"]})
    def tutor_and_target(pk):
        """A Spellbook 'combo' that's a tutor plus a card it finds (Approach of the Second Sun + Mystical Tutor)."""
        if pk["source"] != "combo": return False
        cs = [mtg.find(x)[0] for x in pk["parts"]]
        return any(a and b and a is not b and any(t.target.matches(b) for t in tu.card_tutors(a)) for a in cs for b in cs)
    rows, tt = [], []
    for pk in pks:
        is_tt = tutor_and_target(pk)
        if is_tt: tt.append(pk["label"])
        row = [pk["label"], "yours" if pk["source"] == "header" else "Spellbook" + (" (tutor + target)" if is_tt else "")]
        for T in turns:
            a, b = pk["odds"].get(T, (None, None))
            row += [pct(a).strip() if a is not None else "—", pct(b).strip() if b is not None else "—"]
        rows.append(row)
    tu.Out().table(["Package", "From"] + [h for T in turns for h in (f"T{T} drawn", f"T{T} with tutors")], rows,
                   right=tuple(range(2, 2 + 2 * len(turns))))
    if tt:
        print(f"  tutor + target: {len(tt)} Spellbook 'combo(s)' are a tutor and a card it finds (the real combo is the target;")
        print("  4c leaves them out of its packages and counts the target as a key card instead)")
    print("  each package's pieces and the tutors that find them:")
    for pk in pks:
        print(f"    {pk['label']}")
        if pk["unresolved"]:
            print(f"      no card in the deck matches: {'; '.join(pk['unresolved'])} (odds not computed)"); continue
        if pk["overlap"]:
            print("      parts share cards, so the odds aren't computed; make each part distinct"); continue
        cm = [p for p, inc in zip(pk["parts"], pk["in_cmd"]) if inc]
        if cm: print(f"      commander covers: {'; '.join(cm)}")
        for part, ts in pk["tutors"].items():
            members = next(m for p, m in zip(pk["parts"], pk["members"]) if p == part)
            shown = part if part in members else f"{part} ({len(members)}: {'; '.join(sorted(members))})"
            print(f"      {shown}: tutors {'; '.join(ts) if ts else 'none'}")
        for part, who in (pk.get("commander_tutors") or {}).items():
            print(f"      {part}: also fetchable by commander {'; '.join(who)} (not in the odds; 4c's +cmdr and played columns count it)")
        v = pk.get("combo")
        if v and v.get("templates"):
            print(f"      also needs: {'; '.join(v['templates'])}")
    print("  direct library tutors only, no mana; 4c plays the chains, the commander's tutoring and card draw in games")


def print_tutors(path, o, lists):
    """Section 4c: tutors.py on the same list. A headline from its --json numbers, then its whole report."""
    print("\n## 4c. Tutors & key cards (tutors.py: the tutor graph, best case, then played games)")
    if o.get("no-tutors"):
        print(f"  skipped (--no-tutors); run tutors.py {path}"); return
    import json, tempfile
    fd, jpath = tempfile.mkstemp(suffix=".json"); os.close(fd)
    cmd = [sys.executable, os.path.join(ROOT, "tutors.py"), path, "--json", jpath]
    if o.get("commander"): cmd += ["--commander", o["commander"]]
    if o.get("play") and not o.get("draw"): cmd += ["--play"]
    if o.get("no-lists"): cmd += ["--no-lists"]
    if o.get("no-sim"): cmd += ["--no-played"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            print(f"  ! tutors.py failed: {(r.stderr.strip().splitlines() or ['?'])[-1]}"); return
        try:
            s = json.load(open(jpath, encoding="utf-8"))
        except Exception:
            s = None
    finally:
        try: os.remove(jpath)
        except OSError: pass
    if s: print_tutor_headline(s)
    print("\n  tutors.py's full report (python3 scripts/tutors.py " + path + " --md for the same tables in Markdown):")
    for line in r.stdout.splitlines():
        if line.startswith("=== ") and line.endswith(" ==="):
            print("  " + line[4:-4]); continue
        m = re.match(r"## (\d+)\. (.*)", line)
        print(f"### 4c.{m.group(1)} {m.group(2)}" if m else line)
    if r.stderr.strip():
        for line in r.stderr.strip().splitlines(): print("  (tutors.py) " + line)


def print_tutor_headline(s):
    """The few numbers to read first, each pointing at the 4c table it comes from."""
    T = s["turns"][-1]
    out, rows = tu.Out(), []
    yours, inferred = s["yours"], s["inferred"]
    kk = f"{len(yours) + len(inferred)}: {len(yours)} yours ({'; '.join(yours) or 'none'}), {len(inferred)} inferred ({'; '.join(inferred) or 'none'})"
    if s.get("agree") is not None:
        kk += f"; inference also picks {s['agree']} of your {len(yours)}"
    rows.append(["Key cards (4c.5)", kk])
    if s.get("bad_keys"): rows.append(["⚠ '# key:' not in the library", "; ".join(s["bad_keys"])])
    keys = s["keys"]
    pl = [k for k in keys if k.get("played")]
    if keys:
        best = sum(k["best"][str(T)] for k in keys) / len(keys)
        if pl:
            play = sum(k["played"][str(T)] for k in pl) / len(pl)
            rows.append([f"Key cards by T{T} (4c.5)", f"best case {100 * best:.0f}% → played {100 * play:.0f}% (mean over "
                         f"{len(pl)} key cards; {s['played_trials']:,} games)"])
        else:
            rows.append([f"Key cards by T{T} (4c.5)", f"best case {100 * best:.0f}% (mean over {len(keys)}; no played games)"])
    deps = s["deps"]
    for view in dict.fromkeys(d["view"] for d in deps):
        top = sorted((d for d in deps if d["view"] == view and d["card"]), key=lambda d: -len(d["lost"]))
        if not top:
            rows.append([f"Biggest dependency, {view} (4c.4)", "none: every tutorable card has two independent starting points"])
        else:
            d = top[0]
            rows.append([f"Biggest dependency, {view} (4c.4)",
                         f"without {d['card']}{' (commander)' if d['commander'] else ''}: {len(d['lost'])} card(s) lose all tutor access"
                         + (f" (next: {top[1]['card']}, {len(top[1]['lost'])})" if len(top) > 1 else "")])
    w = [x for x in s["worth"] if x["played"] is not None]
    if w:
        w.sort(key=lambda x: -x["played"])
        sig = lambda x: "" if abs(x["played"]) >= max(2 * x["se"], 0.01) else " ≈ noise"
        rows.append(["Strongest tutor, played (4c.7)", f"{w[0]['tutor']}: {100 * w[0]['played']:+.0f} key cards per 100 games{sig(w[0])}"])
        rows.append(["Weakest tutor, played (4c.7)", f"{w[-1]['tutor']}: {100 * w[-1]['played']:+.0f} key cards per 100 games{sig(w[-1])}"])
    elif s["worth"]:
        x = max(s["worth"], key=lambda x: x["best_keys"]); y = min(s["worth"], key=lambda x: x["best_keys"])
        rows.append(["Strongest / weakest tutor, best case (4c.7)",
                     f"{x['tutor']} {100 * x['best_keys']:+.1f} / {y['tutor']} {100 * y['best_keys']:+.1f} points of key-card access"])
    for label, grp in (("specific", [x for x in s["add"] if not x.get("anything")]),
                       ("find-anything", [x for x in s["add"] if x.get("anything")])):
        if grp:
            b = max(grp, key=lambda x: x["played"])
            rows.append([f"Best {label} tutor to add (4c.8)", f"{b['tutor']} (MV {b['mv']}, {b['price']}{', GC' if b['gc'] else ''}): "
                         f"{100 * b['played']:+.0f} key cards per 100 games"
                         + (f"; finds {b['finds']}" if not b.get("anything") else "")])
    if s.get("swap"):
        sw = s["swap"]
        rows.append(["Swap (4c.8)", f"{sw['out']} → {sw['in']}: {100 * sw['played']:+.0f} key cards per 100 games"
                     + ("" if abs(sw["played"]) >= max(2 * sw["se"], 0.01) else " (≈ noise)")])
    if s.get("fidelity"): rows.append(["Fidelity (what the games play)", s["fidelity"]])
    if s.get("played_trials") is None:
        rows.append(["Played games", "off (--no-sim): best case only; no played columns, no tutor worth in games, "
                     "no tutors to add (4c.8)"])
    print("  headline:")
    out.table(["What", "Finding"], rows)
    if pl:
        g = sorted(pl, key=lambda k: -(k["best"][str(T)] - k["played"][str(T)]))
        print(f"  best case vs played by T{T}, every key card, widest gap first (best case: every chain free, no mana;")
        print("  played: found in the games, mana paid):")
        out.table(["Key card", "Key", f"T{T} best", f"T{T} played", "Gap"],
                  [[k["card"], k["key"], pct(k["best"][str(T)]).strip(), pct(k["played"][str(T)]).strip(),
                    f"{100 * (k['played'][str(T)] - k['best'][str(T)]):+.0f}"] for k in g], right=(2, 3, 4))

def print_landbase(path, o, lists):
    """landbase.py's recommendation, plan and headline before -> after, run with the audit's options."""
    if o.get("no-landbase"):
        print(f"  land count and swaps: skipped (--no-landbase); run landbase.py {path}"); return
    cmd = [sys.executable, os.path.join(ROOT, "landbase.py"), path]
    if o.get("commander"): cmd += ["--commander", o["commander"]]
    if o.get("play") and not o.get("draw"): cmd += ["--play"]
    if o.get("no-sim"): cmd += ["--no-sim"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print(f"  ! landbase.py failed: {(r.stderr.strip().splitlines() or ['?'])[-1]}"); return
    out, sec = [], None
    for line in r.stdout.splitlines():
        if line.startswith("## "): sec = line[3:5]; continue
        if sec == "1." and re.match(r"\s+(recommendation|no count|⚠ flood|ramp: )", line): out.append(line.strip())
        elif sec == "1b" and re.match(r"\s+verdict, ", line): out.append("land or ramp " + line.strip())
        elif sec == "3." and line.strip() and not line.lstrip().startswith("never cut"): out.append(line.strip())
        elif sec == "4." and re.match(r"\s+(lands \d+ → |cards under)", line): out.append(line.strip())
    print("  land base (landbase.py; full table and every card's odds: landbase.py " + path + "):")
    for line in out:
        if not lists and line.startswith(("+ ", "− ")) : continue
        print("    " + line)


# ---------- main ----------
def main():
    o = parse_args(sys.argv[1:])
    path = o["path"]
    on_play = bool(o.get("play")) and not o.get("draw")
    seen = lambda t: sm.cards_seen(t, on_play)
    lists = not o.get("no-lists")

    entries = mtg.parse_deck(path, with_tags=True)
    meta = mtg.parse_deck_meta(path)
    N, cmd_names, comp_names = sm.count_population(path, o.get("commander"))
    cmdrs = [c for c in (mtg.find(n)[0] for n in cmd_names) if c]

    lib, notfound = [], []          # lib: (qty, name, card, [normalized user tags])
    for s, q, n, tags in entries:
        if s in sm.EXCLUDED_FROM_POPULATION:
            continue
        c, how = mtg.find(n)
        if not c:
            notfound.append(n); continue
        lib.append((q, c["name"], c, [sm.norm_label(t) for t in tags]))
    qty_of = {}
    for q, n, c, t in lib:
        qty_of[n] = qty_of.get(n, 0) + q
    K_of = lambda names: sum(qty_of[n] for n in names)

    bracket = int(o["bracket"]) if o.get("bracket") else meta.get("bracket")
    pets = {c["name"] for c in (mtg.find(p)[0] for p in meta.get("pets", [])) if c}
    PETS.update(pets)

    # ----- roles: oracle sets, user sets, label mapping -----
    trees = mtg.load_tags_multi(sorted({l for v in CATEGORIES.values() for l in sm._as_labels(v)}))
    oids = {r: sm.tag_oids(v, trees) for r, v in CATEGORIES.items()}
    subtree = {r: {sm.norm_label(l) for l in sm.tag_labels(v, trees)} for r, v in CATEGORIES.items()}
    roots = {r: {sm.norm_label(l) for l in ((v,) if isinstance(v, str) else v)} for r, v in CATEGORIES.items()}
    role_labels = {r: subtree[r] | {sm.norm_label(r)} | USER_SYNONYMS.get(r, set()) for r in CATEGORIES}
    for r in CATEGORIES:                       # nested categories inherit synonyms (wipe -> removal too)
        for r2 in CATEGORIES:
            if r2 != r and roots[r2] <= subtree[r]:
                role_labels[r] |= USER_SYNONYMS.get(r2, set())

    def in_scope(r, c):
        return not (r == "ramp" and is_land(c))    # land ramp is counted in the mana base, not here
    oset = {r: {n for q, n, c, t in lib if c.get("oracle_id") in oids[r] and in_scope(r, c)} for r in CATEGORIES}
    uset = {r: {n for q, n, c, t in lib if set(t) & role_labels[r] and in_scope(r, c)} for r in CATEGORIES}

    nonland = [(q, n, c, t) for q, n, c, t in lib if not is_land(c)]
    nl_total = sum(q for q, *_ in nonland) or 1
    tagged_nl = sum(q for q, n, c, t in nonland if t)
    any_user = any(t for *_, t in lib)
    coverage = tagged_nl / nl_total
    user_primary = coverage >= 0.5

    def primary(r):
        if r in o["k"]:
            return o["k"][r], "confirmed", oset[r]
        if user_primary and uset[r]:
            return K_of(uset[r]), "your tags", uset[r]
        if user_primary:
            # The user tagged nothing for this role: that means "untagged", not "zero cards".
            # Printing K=0 / 0.0% here read as a real result (Sept 2026 Erebos audit).
            return K_of(oset[r]), "oracle*", oset[r]
        return K_of(oset[r]), "oracle tags", oset[r]

    def alt_ks(r, K, src):
        """Other plausible counts for role r: oracle tags, your tags, the strict mapping."""
        alts = []
        if src != "oracle tags": alts.append(("oracle tags", K_of(oset[r])))
        if any_user and src not in ("your tags", "oracle*"): alts.append(("your tags", K_of(uset[r])))
        if r in STRICT and src != "confirmed": alts.append((f"strict {STRICT[r]}", K_of(oset[STRICT[r]])))
        seen_k, out = {K}, []
        for lab, K2 in alts:
            if K2 not in seen_k:
                seen_k.add(K2); out.append((lab, K2))
        return out

    def odds(K):
        return (sm.hyper_at_least(N, K, 7, 1), sm.hyper_at_least(N, K, seen(3), 1),
                sm.hyper_at_least(N, K, seen(4), 1), sm.hyper_at_least(N, K, seen(6), 2))

    # ----- header -----
    today = datetime.date.today()
    _w = mtg.stale_warning()
    if _w: print(_w)
    print(f"=== AUDIT: {' + '.join(c['name'] for c in cmdrs) or 'no commander'} | N={N} library cards | "
          f"{'on the play, no turn 1 draw' if on_play else 'drawing on turn 1'} | {today} ===")
    if any_user:
        print(f"role source: {'YOUR TAGS' if user_primary else 'oracle tags'} "
              f"(#tags on {100 * coverage:.0f}% of nonland cards"
              f"{'' if user_primary else '; under 50%, so shown for comparison only'})"
              + ("\n  (roles you didn't tag at all fall back to oracle tags, marked oracle* — untagged isn't zero)" if user_primary else ""))
    else:
        print("role source: Scryfall oracle tags (no #tags in this list) — broad counts are candidates, not truth")
    if o["k"]:
        print("confirmed overrides: " + ", ".join(f"{r}={k}" for r, k in o["k"].items()))

    # ----- 1. legality & bracket -----
    print("\n## 1. Legality & bracket")
    cmd = [sys.executable, os.path.join(ROOT, "mtg.py"), "deck", path]
    if o.get("commander"): cmd += ["--commander", o["commander"]]
    if o.get("all-combos"): cmd += ["--all-combos"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    for line in (r.stdout + r.stderr).strip().splitlines():
        if not line.startswith("note: MLD and extra-turn"):     # audit.py flags these itself below
            print("  " + line)
    gcs = sorted({c["name"] for c in cmdrs if c.get("game_changer")} |
                 {n for q, n, c, t in lib if c.get("game_changer")})
    comp_cards = [c for c in (mtg.find(n)[0] for n in comp_names) if c]
    ts, dc = mtg.deck_combos([n for q, n, c, t in lib] + [c["name"] for c in cmdrs + comp_cards])
    two = [v for v in (dc or []) if len(v["cards"]) == 2]
    xturn = sorted(oset["extra_turns"])
    mld = sorted(n for q, n, c, t in lib if MLD_RX.search(mtg.text_of(c)))
    if bracket:
        allow = mtg.bracket_limit("game_changers_allowed", bracket)
        pfm = [n for n in gcs if mtg.is_pfm({"name": n})]
        pallow = mtg.bracket_limit("permanent_fast_mana_allowed", bracket)
        gc_v = "unlimited" if allow is None else ("OK" if len(gcs) <= allow else f"OVER by {len(gcs) - allow}")
        print(f"  bracket target {bracket} ({mtg.bracket_name(bracket)}): Game Changers {len(gcs)}/{'∞' if allow is None else allow} — {gc_v}")
        if pfm or (pallow is not None and allow):
            pv = "unlimited" if pallow is None else ("OK" if len(pfm) <= pallow else f"OVER by {len(pfm) - pallow}")
            print(f"  Permanent Fast Mana {len(pfm)}/{'∞' if pallow is None else pallow} — {pv}"
                  + (f": {'; '.join(pfm)}" if pfm else ""))
        if two and not (mtg.bracket_rules().get("two_card_combos_allowed") or {}).get(str(bracket), True):
            print(f"  ⚠ {len(two)} two-card combo(s) that loop, lock or win — not allowed at B{bracket} (any turn); "
                  "an accidental one off an opponent's cards doesn't count")
        if xturn:
            xa = mtg.bracket_limit("intentional_extra_turns_allowed", bracket)
            rule = "fine at this bracket" if xa is None else f"B{bracket} allows {xa} intentional extra turn per game, no chaining"
            print(f"  extra-turn cards ({rule}): {'; '.join(xturn)}")
        if mld and not (mtg.bracket_rules().get("mass_land_denial_allowed") or {}).get(str(bracket), True):
            print(f"  ⚠ possible MLD (none allowed at B{bracket}; B5 only) — review: {'; '.join(mld)}")
    else:
        print(f"  no target bracket (add 'bracket: N' to the list or pass --bracket) — "
              f"GCs {len(gcs)}, two-card combos {len(two)}, extra turns {len(xturn)}, MLD flags {len(mld)}")
        if xturn: print(f"  extra-turn cards: {'; '.join(xturn)}")
        if mld: print(f"  possible MLD — review: {'; '.join(mld)}")

    # one card away: combos a single addition would complete (mtg.py near)
    nts, near, _ = mtg.near_combos([n for q, n, c, t in lib] + [c["name"] for c in comp_cards],
                                   [c["name"] for c in cmdrs], set().union(*(c.get("color_identity", []) for c in cmdrs)) if cmdrs else None)
    if near:
        ntwo = [r for r in near if r["two"]]
        print(f"  one card away: {len(near)} card(s) would complete a Spellbook combo, {len(ntwo)} of them a 2-card combo"
              + (" — adding one changes the bracket read above" if ntwo and bracket and bracket <= 3 else ""))
        if lists:
            for r in near: print("    " + mtg.near_line(r, bracket))
        print(f"    full list: mtg.py near {path}")

    # ----- colors + packages (stats_math): computed up front, printed in 2, 3 and 4b -----
    cmd_over = o.get("commander")
    try:
        pkr = sm.packages_report(path, cmd_over, on_play, max_combos=None)
    except Exception as ex:
        pkr = {"error": f"{type(ex).__name__}: {ex}"}
    key_cards = set()
    for pk in pkr.get("packages", []):
        if not pk["unresolved"]:
            for m in pk["members"]: key_cards |= m
    try:
        colr = sm.color_report(path, cmd_over, on_play, key_names=key_cards)
    except Exception as ex:
        colr = {"error": f"{type(ex).__name__}: {ex}"}

    # ----- 2. mana base -----
    print("\n## 2. Mana base")
    lands = [(q, n, c) for q, n, c, t in lib if is_land(c)]
    L = sum(q for q, *_ in lands)
    basics = sum(q for q, n, c in lands if "Basic" in c.get("type_line", ""))
    always = sorted(n for q, n, c in lands if tapped_kind(c) == "always")
    cond = sorted(n for q, n, c in lands if tapped_kind(c) == "conditional")
    mdfc = sorted(n for q, n, c, t in lib if is_mdfc_land(c))
    RK, rsrc, rset = primary("ramp")
    # One-MV accelerants for the curve math. Restricted mana ("Spend this mana only ...",
    # e.g. Master of Dark Rites) and graveyard/board-scaled mana (Songs of the Damned)
    # can't be counted on to cast the commander early, so they're listed, not counted.
    accel, accel_x = [], []
    for n in sorted(rset or oset["ramp"]):
        c1 = mtg.find(n)[0]
        if c1.get("cmc", 99) > 1: continue
        t1 = mtg.text_of(c1).lower()
        (accel_x if (ACCEL_RESTRICT_RX.search(t1) or ACCEL_VARIABLE_RX.search(t1)) else accel).append(n)
    A = K_of(accel)
    M = L + RK
    ramp_alts = alt_ks("ramp", RK, rsrc)
    print(f"  lands {L} ({basics} basic) | nonland ramp {RK} ({rsrc}) | mana sources ~{M} of {N}"
          + ("".join(f" | alt ramp {K2} ({lab})" for lab, K2 in ramp_alts)))
    print(f"  always tapped ({len(always)}): {'; '.join(always) or 'none'}")
    if cond: print(f"  conditionally tapped ({len(cond)}): {'; '.join(cond)}")
    cr = sorted(oset["cost_reducers"])
    if cr:
        print(f"  cost reducers ({K_of(cr)}, not counted as ramp — they still speed the deck up): {'; '.join(cr)}")
        # Reducers only cut generic mana; a {B} or {U}{U} spell gets nothing from a Medallion.
        def _cost(c): return "".join(f.get("mana_cost", "") for f in (c.get("card_faces") or [c])[:1])
        # {2/B}-style hybrid is left out: whether a generic reducer can hit its "2" half isn't settled here
        nogen = sorted(((q, n) for q, n, c, t in lib if not is_land(c) and not GENERIC_RX.search(_cost(c))
                        and not HYBRID_GENERIC_RX.search(_cost(c))),
            key=lambda x: (-x[0], x[1]))
        if nogen:
            ng = sum(q for q, _ in nogen)
            print(f"      reducers can't touch {ng} nonland cards with no generic cost: "
                  + "; ".join(f"{q}x {n}" if q > 1 else n for q, n in nogen[:12])
                  + (" …" if len(nogen) > 12 else ""))
    if mdfc: print(f"  MDFC land backs ({len(mdfc)}, not counted as lands): {'; '.join(mdfc)}")
    p01 = sm.hyper_pmf(N, L, 7, 0) + sm.hyper_pmf(N, L, 7, 1)
    p24 = sum(sm.hyper_pmf(N, L, 7, k) for k in (2, 3, 4))
    line = f"  opener: 0–1 lands {pct(p01)} | 2–4 lands {pct(p24)} | 5+ lands {pct(sm.hyper_at_least(N, L, 7, 5))}"
    if mdfc:
        line += f" | 2–4 counting MDFCs {pct(sum(sm.hyper_pmf(N, L + len(mdfc), 7, k) for k in (2, 3, 4)))}"
    print(line)
    print(f"  opener: ≤2 non-mana cards {pct(sm.hyper_at_least(N, M, 7, 5))} | "
          f"≥1 one-MV accelerant ({A}: {'; '.join(accel) or 'none'}) {pct(sm.hyper_at_least(N, A, 7, 1))}")
    if accel_x:
        print(f"      not counted as accelerants (restricted or scaling mana): {'; '.join(accel_x)}")
    print_colors(colr, lists)
    print_landbase(path, o, lists)

    # ----- 3. commander on curve -----
    sim, sim_err = None, None
    if cmdrs and not o.get("no-sim"):
        try:
            import manasim
            sim = manasim.simulate(path, o.get("commander"), on_play, 2000,
                                   max(4, max(int(c.get("cmc", 0)) for c in cmdrs) + 1), 1)
        except Exception as e:
            sim_err = f"{type(e).__name__}: {e}"
    if cmdrs:
        print(f"\n## 3. Commander on curve (treats every land as untapped; {len(always)} always-tapped lands make this slightly optimistic)")
        for c in cmdrs:
            m = int(c.get("cmc", 0))
            if m < 1:
                print(f"  {c['name']}: MV 0 — n/a"); continue
            n = seen(m)
            floor = sm.hyper_at_least(N, L, n, m)
            msg = f"  {c['name']} (MV {m}) on T{m}: lands only {pct(floor)}"
            if m >= 2 and A:
                extra = sm.multivariate_at_least(N, [(L, m - 1), (A, 1)], n) - sm.multivariate_at_least(N, [(L, m), (A, 1)], n)
                msg += f" | with a 1-MV accelerant {pct(floor + extra)}"
            print(msg)
            row = next((r for r in colr.get("rows", []) if r["cmdr"] and r["name"] == c["name"]), None)
            if row:
                print(f"      colors {row['cost']} on T{row['mv']} (given enough lands): {pct(row['lands'])} lands only | "
                      f"{pct(row['rocks'])} with cheap rocks/dorks/MDFCs" + ("  ⚠ under 90%" if row["flag"] else ""))
            r = (sim or {}).get("targets", {}).get(c["name"]) if m >= 1 else None
            if r:
                early = f" | by T{m - 1} {pct(r['by'][m - 1]).strip()}" if m >= 2 else ""
                print(f"      with ramp (manasim.py, {sim['trials']:,} games: rocks, dorks, land search, matching cost reducers, "
                      f"rituals, tapped lands): on T{m} {pct(r['by'][m]).strip()}{early} | median "
                      + (f"T{r['median']}" if r["median"] else f"after T{sim['turns']}"))
        if sim:
            part = [x[0] for x in sim["coverage"]["rows"] if x[2] != "modeled"]
            print(f"  ramp the games use: {len(sim['coverage']['rows'])} cards"
                  + (f" ({len(part)} read partially: {'; '.join(part)})" if part else "")
                  + f". Full list, key cards and a hand-checkable line: manasim.py {path}")
        elif sim_err:
            print(f"  ! manasim.py failed: {sim_err}")

    # ----- 4. roles & odds -----
    t = "on the play, no turn 1 draw" if on_play else "drawing on turn 1"
    print(f"\n## 4. Roles & odds ({t}: opener = 7 cards, T3 = {seen(3)}, T4 = {seen(4)}, T6 = {seen(6)})")
    report = AUDIT_ROLES + [r for r in CATEGORIES if r not in AUDIT_ROLES and r not in FLAG_ONLY
                            and (r not in SUBSET_ROLES or uset[r] or r in o["k"])
                            and (oset[r] or uset[r] or r in o["k"])]
    flagged = []
    for r in report:
        K, src, names = primary(r)
        a = odds(K)
        print(f"  {r:<15} K={K:<3} {src:<11} | opener ≥1 {pct(a[0])} | T3 ≥1 {pct(a[1])} | "
              f"T4 ≥1 {pct(a[2])} | T6 ≥2 {pct(a[3])}")
        if lists and names:
            label = "candidates" if src == "confirmed" else "cards"
            print(f"      {label}: {names_str(names)}")
        if any_user and src != "confirmed":
            extra_o, extra_u = oset[r] - uset[r], uset[r] - oset[r]
            if user_primary and extra_o and src != "oracle*": print(f"      oracle tags also flag: {names_str(extra_o)}")
            if user_primary and extra_u: print(f"      only your tags: {names_str(extra_u)}")
        for lab, K2 in alt_ks(r, K, src):
            b = odds(K2)
            swing = 100 * max(abs(a[2] - b[2]), abs(a[3] - b[3]))
            warn = "  ⚠ K-SENSITIVE — confirm the real count" if swing >= SENSITIVE_PTS and src != "confirmed" else ""
            if warn: flagged.append(r)
            print(f"      alt K={K2} ({lab}): T4 ≥1 {pct(b[2])} | T6 ≥2 {pct(b[3])}{warn}")
    known = set().union(*role_labels.values())
    custom = {}
    for q, n, c, tags in lib:
        for tg in tags:
            if tg not in known: custom.setdefault(tg, set()).add(n)
    if custom:
        print("  your custom tags:")
        for tg, names in sorted(custom.items(), key=lambda kv: -K_of(kv[1])):
            a = odds(K_of(names))
            print(f"  #{tg:<14} K={K_of(names):<3} | opener ≥1 {pct(a[0])} | T4 ≥1 {pct(a[2])} | T6 ≥2 {pct(a[3])}"
                  + (f"  — {names_str(names)}" if lists else ""))

    # ----- 4b. packages -----
    print_packages(pkr, on_play)

    # ----- 4c. tutors & key cards -----
    print_tutors(path, o, lists)

    # ----- 5. density & flood -----
    print(f"\n## 5. Density & flood (first 12 cards = T{6 if on_play else 5})")
    def density(Mx):
        return sm.hyper_at_least(N, N - Mx, 12, 4), sm.hyper_at_least(N, Mx, 12, 8)
    d = density(M)
    print(f"  ≥4 non-mana cards in 12: {pct(d[0])} | 8+ mana sources in 12 (flood): {pct(d[1])} | "
          f"expected mana cards in 12: {12 * M / N:.1f}  [ramp K={RK}, {rsrc}]")
    for lab, K2 in ramp_alts:
        d2 = density(L + K2)
        swing = 100 * max(abs(d[0] - d2[0]), abs(d[1] - d2[1]))
        warn = "  ⚠ K-SENSITIVE — confirm the ramp count" if swing >= SENSITIVE_PTS and rsrc != "confirmed" else ""
        if warn: flagged.append("ramp")
        print(f"      alt ramp K={K2} ({lab}): ≥4 non-mana in 12 {pct(d2[0])} | flood {pct(d2[1])}{warn}")
    print(f"  ≤2 lands by T4 (screw): {pct(1 - sm.hyper_at_least(N, L, seen(4), 3))} | "
          f"opener ≤1 non-mana card: {pct(sm.hyper_at_least(N, M, 7, 6))}")

    # ----- 6. EDHREC -----
    print("\n## 6. EDHREC")
    if o.get("no-edhrec"):
        print("  skipped (--no-edhrec)")
    elif not cmdrs:
        print("  no commander — skipped")
    else:
        slugs = {"-".join(slug(c["name"]) for c in cmdrs)}
        if len(cmdrs) == 2:
            slugs.add("-".join(slug(c["name"]) for c in reversed(cmdrs)))
        snap = o.get("snapshot")
        if not snap:
            found = []
            for f in glob.glob(os.path.join(SNAPSHOTS_DIR, "*.txt")):
                parts = os.path.basename(f)[:-4].split("__")
                if len(parts) == 3 and parts[0] in slugs:
                    found.append((parts[1], parts[2], f))
            want = mtg.BRACKET_VARIANT.get(bracket)
            for pick in ([v for v in found if v[0] == want], [v for v in found if v[0] == "all"], found):
                if pick:
                    snap = max(pick, key=lambda v: v[1])[2]; break
        if not snap:
            v = mtg.BRACKET_VARIANT.get(bracket, "all")
            print(f"  NO SNAPSHOT for {' / '.join(sorted(slugs))}. Fetch per USE_INSTRUCTIONS §9 "
                  f"(try /{v}; fall back to the all-decks page under ~200 decks), transcribe, run "
                  f"`edhrec_diff.py check`, then re-run this audit.")
        else:
            m = re.search(r"(\d{4}-\d{2}-\d{2})\.txt$", snap)
            if m:
                age = (today - datetime.date.fromisoformat(m.group(1))).days
                print(f"  snapshot: {os.path.basename(snap)} ({age} days old"
                      + (" — STALE, refetch recommended)" if age > STALE_DAYS else ")"))
            cmd = [sys.executable, os.path.join(ROOT, "edhrec_diff.py"), "diff", snap, path]
            for k in ("min", "limit", "commander"):
                if o.get(k): cmd += [f"--{k}", o[k]]
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            for line in (r.stdout + r.stderr).strip().splitlines():
                print("  " + line)

    # ----- 7. manual checklist -----
    print("\n## 7. Manual checklist")
    if notfound:
        print(f"  - NOT FOUND in repo (new set? typo? reskin?): {'; '.join(notfound)} — verify externally")
    if flagged:
        print(f"  - K-SENSITIVE roles: {', '.join(dict.fromkeys(flagged))}. Confirm which cards really do the job, "
              f"then re-run with --k ROLE=N (or tag them in Moxfield)")
    elif not any_user:
        print("  - Role counts come from oracle tags. Skim each role's card list for cards that don't fill "
              "that role in THIS deck; re-run with --k if any are off")
    print("  - Bracket items no script sees: chained or repeated extra turns, whether a 2-card combo is intentional "
          "and 'requires' pieces on listed combos")
    rules_date = re.search(r"(\d{8})", os.path.basename(mtg.RULES_FILE or ""))
    print(f"  - Comprehensive Rules file is dated {rules_date.group(1) if rules_date else '?'} — "
          f"mechanics newer than that need an outside rules check")
    print("  - Sections 4, 4b and 5 are static draws. 4c's played columns add tutor chains, the commander's tutoring and card "
          "draw in games; untap engines, cascade and recursion still aren't modeled, so engine decks can run higher after T3")


if __name__ == "__main__":
    main()
