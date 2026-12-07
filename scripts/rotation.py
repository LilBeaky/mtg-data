"""rotation.py: the paper-deck rotation map (Ian's three filters for a new deck concept).

    python3 scripts/rotation.py                       map of the paper decks (decks/paper_decks.txt)
    python3 scripts/rotation.py --concept LIST        the three filters for a concept against the paper decks
    python3 scripts/rotation.py --runs RUN [RUN...]   speeds from Fishpond runs instead of the yardstick snapshot
    options: --min-shared N (staple table: cards in at least N decks, default 2)  --top N (similar pairs shown, default 8)

Filters (docs/ROTATION.md):
  1 Table feel: does it play differently? Two reads per pair of decks. "tags" is the cosine of the decks' Scryfall oracle-tag
    profiles (every card's tags plus their parent tags, weighted by how rare the tag is across all cards, so 'removal' counts
    for little and 'reanimate' for a lot). "shape" is the cosine of the card-type mix, curve and role counts. Both 0-1.
  2 Card-pool overlap: nonbasic cards shared with decks that share a color and sit within one bracket. Physical copies are the
    constraint, so each shared card is a copy to buy or a card to move between decks; prices are the cheapest printing.
  3 Rotation room: decks per speed tier and bracket. Speed is the user's yardstick (fishpond/yardstick.json, uninterrupted win
    turn) beside the sim's win turn (the yardstick's _sim snapshot, or --runs). A concept's speed comes from a '# speed: N' header
    (its uninterrupted win turn) or is left blank.
Static reads from the lists: they say what overlaps, not which deck should give a card up.
"""
import json, math, os, re, sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mtg
from categories import CATEGORIES

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAPER = os.path.join(REPO, "decks", "paper_decks.txt")
YARD = os.path.join(REPO, "fishpond", "yardstick.json")
TYPES = ["Creature", "Instant", "Sorcery", "Enchantment", "Artifact", "Planeswalker", "Battle"]
ROLES = ["mana_producers", "draw_engine", "spot_removal", "board_wipes", "counterspells", "tutors", "recursion", "protection", "sac_outlets"]
WUBRG = "WUBRG"
TRIVIA = re.compile(r"\bname\b|\bword\b|flavor|vanilla|\bart\b|reprint|\bpun\b|\breference\b", re.I)   # tags about names/art, not play


def tiers(t):
    if t is None: return "unknown"
    return "fast (T5 or less)" if t <= 5 else "mid (T6-7)" if t <= 7 else "slow (T8+)"


def paper_lists():
    out = []
    for raw in open(PAPER, encoding="utf-8"):
        s = raw.split("#", 1)[0].strip()
        if s: out.append(os.path.join(os.path.dirname(PAPER), s))
    return out


def load_deck(path):
    meta = mtg.parse_deck_meta(path)
    cmd, cards, missing = [], [], []
    for sec, qty, name in mtg.parse_deck(path):
        if sec in ("sideboard", "maybeboard"): continue
        c, how = mtg.find(name)
        if not c or how not in ("exact", "alias"):
            missing.append(name); continue
        (cmd if sec in ("commander", "commanders") else cards).append((qty, c))
    if not cmd and meta.get("commander"):
        c, _ = mtg.find(meta["commander"])
        if c: cmd.append((1, c))
    ci = set()
    for _, c in cmd: ci |= set(c.get("color_identity") or [])
    name = meta.get("name") or os.path.splitext(os.path.basename(path))[0]
    short = re.sub(r"^Ian'?s?\s+", "", name.replace("_", " ")).strip()
    short = short.split()[0] if short else name
    return dict(path=path, name=short, meta=meta, cmd=[c for _, c in cmd], cards=cmd + cards, ci=ci,
                bracket=meta.get("bracket"), missing=missing)


def front_type(c):
    return (c.get("card_faces") or [c])[0].get("type_line") or c.get("type_line", "")


def is_basic(c):
    return "Basic" in (c.get("type_line") or "") and "Land" in (c.get("type_line") or "")


def is_land(c):
    return "Land" in front_type(c)


# ---------- oracle tags: one pass, deck cards only, parents included ----------
def tag_profiles(decks):
    oids = {c.get("oracle_id") for d in decks for _, c in d["cards"]}
    tags, parents, size, total = {}, {}, {}, 0
    with open(mtg.TAGS_FILE, encoding="utf-8") as fh:
        for l in fh:
            t = json.loads(l)
            tag_oids = {x.get("oracle_id") for x in t.get("taggings", [])}
            size[t["id"]] = len(tag_oids)
            tags[t["id"]] = (t["label"], tag_oids & oids)
            parents[t["id"]] = t.get("parent_ids", [])
    card_tags = defaultdict(set)
    for tid, (label, hit) in tags.items():
        if not hit: continue
        stack, seen = [tid], set()
        while stack:                                  # a card tagged 'reanimate-creature' also counts for its parents
            i = stack.pop()
            if i in seen or i not in tags: continue
            seen.add(i)
            for o in hit: card_tags[o].add(i)
            stack.extend(parents.get(i, []))
    # IDF over the whole card pool, with each tag's subtree folded in (a parent covers at least its biggest child)
    n_cards = len(mtg.cards())
    sub = defaultdict(int)
    for tid, ps in parents.items():
        for p in ps: sub[p] = max(sub[p], size.get(tid, 0))
    idf = {tid: math.log(n_cards / (1 + max(size.get(tid, 0), sub.get(tid, 0)))) for tid in tags}
    for d in decks:
        v = Counter()
        for qty, c in d["cards"]:
            if is_land(c): continue            # the mana base doesn't set how a deck plays
            for tid in card_tags.get(c.get("oracle_id"), ()):
                v[tid] += idf[tid]          # quantity ignored: 30 Shadowborn Apostles are one idea, not thirty
        d["tagvec"] = v
    return {tid: lab for tid, (lab, _) in tags.items()}


def role_counts(decks):
    labels = sorted({l for r in ROLES for l in ((CATEGORIES[r],) if isinstance(CATEGORIES[r], str) else CATEGORIES[r])})
    tree = mtg.load_tags_multi(labels)
    role_oids = {}
    for r in ROLES:
        ls = (CATEGORIES[r],) if isinstance(CATEGORIES[r], str) else CATEGORIES[r]
        role_oids[r] = set().union(*(o for l in ls for o in tree.get(l, {}).values())) if ls else set()
    for d in decks:
        nonland = [c for _, c in d["cards"] if not is_land(c)]
        d["roles"] = {r: sum(1 for c in nonland if c.get("oracle_id") in role_oids[r]) for r in ROLES}


def shape(d):
    nonland = [(q, c) for q, c in d["cards"] if not is_land(c)]
    n = sum(q for q, _ in nonland) or 1
    v = [sum(q for q, c in nonland if t in front_type(c)) / n for t in TYPES]
    mvs = [c.get("cmc", 0) for q, c in nonland for _ in range(q)]
    v.append(sum(mvs) / len(mvs) / 6 if mvs else 0)                       # average MV, scaled so 6 reads as 1
    v.append(sum(q for q, c in nonland if c.get("cmc", 0) <= 2) / n)       # share of cheap spells
    v += [d["roles"][r] / n for r in ROLES]
    return v


def cos(a, b):
    if isinstance(a, dict):
        num = sum(a[k] * b.get(k, 0) for k in a)
        na, nb = math.sqrt(sum(x * x for x in a.values())), math.sqrt(sum(x * x for x in b.values()))
    else:
        num = sum(x * y for x, y in zip(a, b))
        na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return num / (na * nb) if na and nb else 0.0


def distinctive(d, decks, labels, n=6):
    """Tags this deck leans on most relative to the other decks."""
    others = [o for o in decks if o is not d]
    score = {}
    for tid, w in d["tagvec"].items():
        mean = sum(o["tagvec"].get(tid, 0) for o in others) / max(1, len(others))
        score[tid] = w - mean
    top = [t for t in sorted(score, key=score.get, reverse=True) if not TRIVIA.search(labels[t])]
    out, seen = [], set()
    for tid in top:
        lab = labels[tid]
        stem = lab.split("-")[0]
        if stem in seen: continue
        seen.add(stem); out.append(lab)
        if len(out) == n: break
    return out


# ---------- speeds ----------
def speeds(decks, runs):
    yard = json.load(open(YARD, encoding="utf-8"))
    sim = {k: v for k, v in yard.get("_sim", {}).items() if not k.startswith("_")}
    sim_src = "yardstick _sim snapshot (2026-10-17)"
    if runs:
        sys.path.insert(0, REPO)
        from fishpond import sequencing
        import statistics as st
        sim, sim_src = {}, "runs: " + ", ".join(runs)
        for k, d in sequencing.summarize(runs).items():
            sim[k] = dict(wins=d["wins"], seats=d["seats"],
                          win_turn=round(st.median(d["win_turns"])) if d["win_turns"] else None,
                          fastest=min(d["win_turns"]) if d["win_turns"] else None,
                          cmd=round(st.median(d["cmd"])) if d["cmd"] else None)
    for d in decks:
        key = d["cmd"][0]["name"] if d["cmd"] else ""
        y, s = yard.get(key, {}), sim.get(key, {})
        d["rank"], d["win_turn"], d["cmd_target"] = y.get("rank"), y.get("win_turn"), y.get("cmd_turn")
        if d["meta"].get("speed"):
            m = re.search(r"\d+", d["meta"]["speed"])
            if m: d["win_turn"] = int(m.group())
        d["sim"] = s
        d["tier"] = tiers(d["win_turn"]) if d["win_turn"] else "no estimate"
    return sim_src


# ---------- report ----------
def colors(d):
    return "".join(x for x in WUBRG if x in d["ci"]) or "C"


def contested(a, b):
    """Same-color, similar-power: share a color and sit within one bracket."""
    if not (a["ci"] & b["ci"]): return False
    if a["bracket"] and b["bracket"]: return abs(a["bracket"] - b["bracket"]) <= 1
    return True


def shared(a, b):
    na = {c["name"]: c for _, c in a["cards"] if not is_basic(c)}
    nb = {c["name"] for _, c in b["cards"] if not is_basic(c)}
    return [na[n] for n in sorted(na.keys() & nb)]


def price(c):
    p = c.get("usd")
    return float(p) if p not in (None, "") else 0.0


def print_overview(decks):
    print("## 0 Decks\n")
    print(f"{'deck':10s} {'colors':6s} {'brk':>3s} {'rank':>4s} {'win T (you)':>11s} {'sim win T':>9s} {'sim cmd T':>9s} {'sim win%':>8s}  tier")
    for d in sorted(decks, key=lambda d: (d["rank"] or 99, d["name"])):
        s = d["sim"]
        wr = f"{100 * s['wins'] / s['seats']:.0f}%" if s.get("seats") else "-"
        wt = f"{s['win_turn']} ({s['fastest']})" if s.get("win_turn") else "-"
        print(f"{d['name'][:10]:10s} {colors(d):6s} {str(d['bracket'] or '-'):>3s} {str(d['rank'] or '-'):>4s} "
              f"{str(d['win_turn'] or '-'):>11s} {wt:>9s} {str(s.get('cmd') or '-'):>9s} {wr:>8s}  {d['tier']}")
    miss = [(d["name"], d["missing"]) for d in decks if d["missing"]]
    for n, m in miss:
        print(f"  ! {n}: not found, left out: {'; '.join(m)}")
    print()


def centered(decks):
    """Each deck's tag and shape vectors minus the average deck (shape dimensions also scaled to unit spread), so the
    cosine reads 'more alike than the typical pair' (> 0) or 'less alike' (< 0) instead of every pair landing near 0.8."""
    n = len(decks)
    keys = set().union(*(d["tagvec"] for d in decks))
    norm = {d["name"]: math.sqrt(sum(x * x for x in d["tagvec"].values())) or 1 for d in decks}
    mean = {k: sum(d["tagvec"].get(k, 0) / norm[d["name"]] for d in decks) / n for k in keys}
    shp = [shape(d) for d in decks]
    m = [sum(col) / n for col in zip(*shp)]
    sd = [math.sqrt(sum((x - mu) ** 2 for x in col) / n) or 1 for col, mu in zip(zip(*shp), m)]
    for d, v in zip(decks, shp):
        d["tagc"] = {k: d["tagvec"].get(k, 0) / norm[d["name"]] - mean[k] for k in keys}
        d["shapec"] = [(x - mu) / s for x, mu, s in zip(v, m, sd)]


def print_feel(decks, labels, top, focus=None):
    print("## 1 Table feel (tags = what the nonland cards do, shape = type mix / curve / roles)")
    print("   Scores are relative to these decks: > 0 more alike than the typical pair, < 0 less, 1 identical.\n")
    centered(decks)
    for d in decks:
        r = d["roles"]
        print(f"  {d['name'][:10]:10s} leans on: {', '.join(distinctive(d, decks, labels))}")
        print(f"  {'':10s} roles: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in r.items()))
    pairs = []
    for i, a in enumerate(decks):
        for b in decks[i + 1:]:
            if focus and focus not in (a, b): continue
            pairs.append((cos(a["tagc"], b["tagc"]), cos(a["shapec"], b["shapec"]), a, b))
    pairs.sort(key=lambda p: -(p[0] + 0.5 * p[1]))       # tags lead: what the cards do beats the type mix
    print(f"\n  {'most alike':21s} {'tags':>6s} {'shape':>6s}")
    for t, s, a, b in pairs[:top]:
        print(f"  {a['name'][:10]:10s} ~ {b['name'][:10]:8s} {t:6.2f} {s:6.2f}")
    if not focus:
        print(f"  {'least alike':21s}")
        for t, s, a, b in pairs[-3:]:
            print(f"  {a['name'][:10]:10s} ~ {b['name'][:10]:8s} {t:6.2f} {s:6.2f}")
    print()
    return pairs


def print_overlap(decks, min_shared, focus=None):
    print("## 2 Card-pool overlap (shares a color, within one bracket)\n")
    rows = []
    for i, a in enumerate(decks):
        for b in decks[i + 1:]:
            if focus and focus not in (a, b): continue
            if not contested(a, b): continue
            sh = shared(a, b)
            if sh: rows.append((a, b, sh))
    rows.sort(key=lambda r: -len(r[2]))
    for a, b, sh in rows:
        lands = [c for c in sh if is_land(c)]
        spells = [c for c in sh if not is_land(c)]
        cost = sum(price(c) for c in sh)
        print(f"  {a['name']} ({colors(a)}, B{a['bracket']}) ~ {b['name']} ({colors(b)}, B{b['bracket']}): "
              f"{len(spells)} spells + {len(lands)} lands, ${cost:.0f} at cheapest printings")
        if spells: print("    spells: " + "; ".join(c["name"] for c in sorted(spells, key=lambda c: -price(c))))
        if lands: print("    lands:  " + "; ".join(c["name"] for c in sorted(lands, key=lambda c: -price(c))))
    if not rows: print("  none")
    if focus: print(); return
    # every card in min_shared+ decks, regardless of power: the physical-copy view
    where = defaultdict(list)
    card = {}
    for d in decks:
        for _, c in d["cards"]:
            if is_basic(c): continue
            where[c["name"]].append(d["name"]); card[c["name"]] = c
    multi = sorted((n for n in where if len(where[n]) >= min_shared), key=lambda n: (-len(where[n]), -price(card[n])))
    print(f"\n  Cards in {min_shared}+ paper decks (any color/power): {len(multi)} cards, copies beyond the first "
          f"${sum(price(card[n]) * (len(where[n]) - 1) for n in multi):.0f}")
    for n in multi:
        print(f"    {len(where[n])}x {n} (${price(card[n]):.2f}): {', '.join(where[n])}")
    print()


def print_rotation(decks, concept=None):
    print("## 3 Rotation room (decks per speed tier x bracket; speed = your uninterrupted win turn)\n")
    grid = defaultdict(list)
    for d in decks:
        grid[(d["tier"], d["bracket"])].append(d["name"])
    order = ["fast (T5 or less)", "mid (T6-7)", "slow (T8+)", "no estimate"]
    brs = sorted({d["bracket"] for d in decks if d["bracket"]})
    print(f"  {'tier':20s} " + " ".join(f"{'B' + str(b):24s}" for b in brs))
    for t in order:
        if not any(grid.get((t, b)) for b in brs): continue
        print(f"  {t:20s} " + " ".join(f"{', '.join(grid.get((t, b), [])) or '-':24s}" for b in brs))
    if concept:
        same = grid.get((concept["tier"], concept["bracket"]), [])
        same = [n for n in same if n != concept["name"]]
        print(f"\n  {concept['name']} lands in {concept['tier']} / B{concept['bracket']}: "
              f"{len(same)} paper deck(s) already there" + (f" ({', '.join(same)})" if same else ""))
    print()


def main(argv):
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__); return
    concept, runs, min_shared, top = None, [], 2, 8
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--concept": concept = argv[i + 1]; i += 2
        elif a == "--min-shared": min_shared = int(argv[i + 1]); i += 2
        elif a == "--top": top = int(argv[i + 1]); i += 2
        elif a == "--runs":
            i += 1
            while i < len(argv) and not argv[i].startswith("--"): runs.append(argv[i]); i += 1
        else: sys.exit(f"unknown argument: {a}\n{__doc__}")
    mtg.utf8_stdio()
    paths = paper_lists()
    decks = [load_deck(p) for p in paths]
    con = None
    if concept:
        if os.path.abspath(concept) in {os.path.abspath(p) for p in paths}:
            sys.exit("that list is already a paper deck; pass a concept list")
        con = load_deck(concept)
        decks.append(con)
    labels = tag_profiles(decks)
    role_counts(decks)
    src = speeds(decks, runs)
    print(f"# Paper-deck rotation map: {len(decks) - bool(con)} paper decks" + (f" + concept {con['name']}" if con else ""))
    print(f"  sim speeds: {src}\n")
    print_overview(decks)
    print_feel(decks, labels, top, focus=con)
    print_overlap(decks, min_shared, focus=con)
    print_rotation(decks, concept=con)


if __name__ == "__main__":
    main(sys.argv[1:])
