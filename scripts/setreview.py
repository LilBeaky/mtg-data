#!/usr/bin/env python3
"""
setreview.py — new-card watch and per-deck set-review packets (docs/SETREVIEW.md).

  python3 scripts/setreview.py check [--days N] [--summary FILE]
        Ask Scryfall for every first printing released in the last N days (default 150)
        or not yet released (previews), and update data/new_cards.json. The daily
        refresh workflow runs this, so a set drop or a new batch of previews shows up
        within a day.
  python3 scripts/setreview.py status
        Sets with new cards, and which are reviewed (decks/set_reviews.txt).
  python3 scripts/setreview.py build SET [--decks DECK...] [--since-review] [--reprints] [--out DIR] [--from FILE] [--why]
        One packet per deck in runs/setreview/SET/: every new card in the deck's color
        identity, none dropped, sorted into sections (search effects, lands, fits this
        deck, role players, everything else). Decks default to decks/paper_decks.txt.
        --since-review keeps only cards first seen after the set's last recorded review
        (previews that arrived later). --reprints adds the set's reprints. --from FILE
        reads Scryfall card objects from a JSON file instead of the API (offline / tests).
  python3 scripts/setreview.py done SET [--note TEXT]
        Record a finished (or deliberately skipped) review in decks/set_reviews.txt.
        A set is pending again once it gains new cards after the recorded count.
"""
import datetime, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(ROOT)
NEW_CARDS = os.path.join(REPO, "data", "new_cards.json")
REVIEWS = os.path.join(REPO, "decks", "set_reviews.txt")
PAPER = os.path.join(REPO, "decks", "paper_decks.txt")
UA = {"User-Agent": "mtg-data-setreview/1.0", "Accept": "application/json"}
DROP_LAYOUTS = {"art_series", "token", "double_faced_token", "emblem", "front_card", "planar", "scheme", "vanguard"}
WATCH_STALE_DAYS = 3


def utf8_stdio():
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError): pass


def today():
    return datetime.date.today().isoformat()


# ------------------------------------------------------------------ Scryfall
def fetch_cards(query, unique="cards"):
    """Every card matching a Scryfall search (all pages). [] when nothing matches."""
    url = "https://api.scryfall.com/cards/search?" + urllib.parse.urlencode(
        {"q": query, "unique": unique, "order": "released", "dir": "asc"})
    out = []
    while url:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                page = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404 and not out:          # Scryfall answers "no cards found" with a 404
                return []
            raise
        out += page.get("data", [])
        url = page.get("next_page")
        time.sleep(0.12)                           # Scryfall asks for 50-100 ms between requests
    return out


def deckable(c):
    return c.get("layout") not in DROP_LAYOUTS and "Token" not in (c.get("type_line") or "")


# ------------------------------------------------------------------ watch state
def load_watch():
    try:
        return json.load(open(NEW_CARDS, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_reviews():
    """{SET: (date, count, note)} from decks/set_reviews.txt; the last line for a set wins."""
    out = {}
    if os.path.exists(REVIEWS):
        for raw in open(REVIEWS, encoding="utf-8"):
            s = raw.split("#", 1)[0].strip()
            parts = s.split(None, 3)
            if len(parts) >= 3 and parts[2].isdigit():
                out[parts[0].upper()] = (parts[1], int(parts[2]), parts[3] if len(parts) > 3 else "")
    return out


def pending_sets(watch=None, reviews=None):
    """[(code, entry, reviewed_count or None)] for sets with cards not covered by a review."""
    watch = load_watch() if watch is None else watch
    reviews = load_reviews() if reviews is None else reviews
    out = []
    for code, e in sorted(watch.get("sets", {}).items(), key=lambda kv: kv[1].get("released", "")):
        n = len(e.get("cards", {}))
        done = reviews.get(code.upper())
        if done is None or n > done[1]:
            out.append((code, e, done[1] if done else None))
    return out


def pending_line():
    """Warning line(s) for mtg.py / audit.py: unreviewed new cards, or a watch that stopped
    running. None when there's nothing to say."""
    watch = load_watch()
    if not watch:
        return None
    out = []
    try:
        age = (datetime.date.today() - datetime.date.fromisoformat(watch.get("checked", ""))).days
    except ValueError:
        age = None
    if age is not None and age > WATCH_STALE_DAYS:
        out.append(f"! new-card watch last ran {age} days ago (refresh workflow's setreview step); "
                   f"set drops may be missed")
    pend = pending_sets(watch)
    if pend:
        items = sorted(((len(e.get("cards", {})) - (done or 0), code.upper(), done) for code, e, done in pend), reverse=True)
        shown = ", ".join(f"{code} {n}" + (" new since review" if done else "") for n, code, done in items[:4])
        more = f" (+{len(items) - 4} more sets)" if len(items) > 4 else ""
        out.append(f"! set review pending, {sum(n for n, _, _ in items)} new cards: {shown}{more}; "
                   f"`python3 scripts/setreview.py status`")
    return "\n".join(out) or None


def cmd_check(args):
    days = int(args[args.index("--days") + 1]) if "--days" in args else 150
    summary_path = args[args.index("--summary") + 1] if "--summary" in args else None
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    cards = [c for c in fetch_cards(f"not:reprint date>={since} game:paper") if deckable(c)]
    if not cards:
        print("check: Scryfall returned no first printings at all; keeping the existing file")
        sys.exit(1)
    old = load_watch()
    old_sets = old.get("sets", {})
    reviews = load_reviews()
    sets, added = {}, {}
    for c in cards:
        code = c["set"]
        e = sets.setdefault(code, {"name": c.get("set_name", code), "type": c.get("set_type", ""),
                                   "released": c.get("released_at", ""), "cards": {}})
        e["released"] = min(e["released"], c.get("released_at", e["released"]))
        prev = old_sets.get(code, {}).get("cards", {})
        if c["name"] not in e["cards"]:
            e["cards"][c["name"]] = prev.get(c["name"], today())
            if c["name"] not in prev:
                added[code] = added.get(code, 0) + 1
    # A set that aged out of the window stays until it's reviewed, so nothing is missed.
    for code, e in old_sets.items():
        if code not in sets:
            done = reviews.get(code.upper())
            if done is None or len(e.get("cards", {})) > done[1]:
                sets[code] = e
    for e in sets.values():
        e["cards"] = dict(sorted(e["cards"].items()))
    watch = {"checked": today(), "since": since,
             "note": "First printings (paper) per set, card -> date first seen. Written by "
                     "scripts/setreview.py check in the daily refresh; reviews are recorded in "
                     "decks/set_reviews.txt.",
             "sets": dict(sorted(sets.items(), key=lambda kv: (kv[1]["released"], kv[0])))}
    with open(NEW_CARDS, "w", encoding="utf-8") as fh:
        json.dump(watch, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    first_run = not old_sets
    msg = ("new-card watch started: " + ", ".join(f"{k} {len(v['cards'])}" for k, v in sets.items())) if first_run else \
          ("new cards: " + ", ".join(f"{k} +{n}" for k, n in sorted(added.items()))) if added else ""
    print(f"check: {len(cards)} first printings since {since} in {len(sets)} sets" + (f"; {msg}" if msg else "; nothing new"))
    if summary_path and msg:
        open(summary_path, "w", encoding="utf-8").write(msg[:200])


def cmd_status(args):
    watch = load_watch()
    if not watch:
        print("no data/new_cards.json yet: run `python3 scripts/setreview.py check`"); return
    reviews = load_reviews()
    print(f"NEW-CARD WATCH (checked {watch.get('checked')}; first printings since {watch.get('since')})")
    for code, e in watch.get("sets", {}).items():
        n = len(e.get("cards", {}))
        done = reviews.get(code.upper())
        if done and n <= done[1]:
            state = f"reviewed {done[0]}" + (f" ({done[2]})" if done[2] else "")
        elif done:
            state = f"{n - done[1]} new since the {done[0]} review"
        else:
            state = "not reviewed"
        pre = f"previewing, releases {e['released']}; " if e.get("released", "") > today() else ""
        print(f"  {code.upper():5s} {e['name'][:40]:40s} {e.get('type', '')[:16]:16s} {e.get('released', '')}  {n:4d} new  {pre}{state}")
    released = [(code, e) for code, e, _ in pending_sets(watch, reviews) if e.get("released", "") <= today()]
    out = [code for code, e in released if len(e.get("cards", {})) >= 20] or [code for code, _ in released]
    if out:
        print(f"build packets: python3 scripts/setreview.py build {out[-1].upper()}   "
              f"(record a review or a skip: setreview.py done SET [--note skipped])")


def cmd_done(args):
    if not args:
        print("usage: setreview.py done SET [--note TEXT]"); sys.exit(1)
    code = args[0].lower()
    note = args[args.index("--note") + 1] if "--note" in args else ""
    e = load_watch().get("sets", {}).get(code)
    if e is None:
        print(f"{code.upper()} isn't in data/new_cards.json (run `status` for the list)"); sys.exit(1)
    if not os.path.exists(REVIEWS):
        with open(REVIEWS, "w", encoding="utf-8") as fh:
            fh.write("# Set reviews: SET  DATE  NEW-CARD-COUNT  [note]. Written by `setreview.py done`.\n"
                     "# A set is pending again when data/new_cards.json lists more cards than the count here.\n")
    with open(REVIEWS, "a", encoding="utf-8") as fh:
        fh.write(f"{code.upper()}  {today()}  {len(e['cards'])}" + (f"  {note}" if note else "") + "\n")
    print(f"recorded: {code.upper()} reviewed with {len(e['cards'])} new cards")


# ------------------------------------------------------------------ card text helpers
REMINDER_RX = re.compile(r"\s*\([^()]*\)")


def faces(c):
    return c.get("card_faces") or [c]


def full_text(c):
    return "\n".join(f.get("oracle_text") or "" for f in faces(c))


def all_types(c):
    return " // ".join(f.get("type_line") or "" for f in faces(c)) if c.get("card_faces") else (c.get("type_line") or "")


def selfless(c, text):
    """Replace the card's own name(s) with ~ so a card's name never reads as a theme word."""
    for f in faces(c):
        for n in {f.get("name") or "", (f.get("name") or "").split(",")[0]}:
            if len(n) > 2:
                text = text.replace(n, "~")
    return text


WORD_RX = re.compile(r"[a-z][a-z'\-]+")
STOP = {"this", "that", "with", "from", "your", "their", "they", "them", "then", "each", "when", "whenever",
        "into", "onto", "until", "under", "other", "another", "only", "also", "have", "has", "control",
        "controls", "card", "cards", "target", "player", "opponent", "turn", "mana", "cost", "costs", "spell",
        "spells", "creature", "creatures", "battlefield", "graveyard", "library", "hand", "put", "return",
        "may", "can't", "don't", "does", "would", "instead", "where", "there", "those", "these", "which",
        "less", "more", "than", "equal", "number", "time", "times", "first", "next", "step", "phase", "end",
        "beginning", "unless", "except", "among", "random", "top", "bottom", "owner", "owner's", "any",
        "enters", "gets", "gains", "until", "plus", "while", "as", "long"}


def stem(w):
    w = w.strip("'-")
    if w.endswith("'s"): w = w[:-2]
    if len(w) > 4 and w.endswith("ies"): return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")): return w[:-1]
    return w


def terms(c, types=True):
    text = selfless(c, full_text(c)) + ("\n" + all_types(c) if types else "")
    text = re.sub(r"\{[^}]*\}", " ", text.lower())
    return {t for t in (stem(w) for w in WORD_RX.findall(text)) if len(t) >= 4 and t not in STOP}


_DF = _SUB = None
TYPE_WORDS = {"artifact", "enchantment", "aura", "equipment", "vehicle", "instant", "sorcery", "planeswalker",
              "saga", "class", "room", "case", "shrine", "food", "treasure", "clue", "blood", "token", "legendary", "land",
              "historic", "snow", "kindred", "battle", "spacecraft"}


def doc_freq():
    """{term: share of commander-legal cards whose text or type line has it}."""
    global _DF
    if _DF is None:
        import mtg
        cards = [c for c in mtg.cards() if mtg.legal(c) == "legal"]
        counts = {}
        for c in cards:
            for t in terms(c):
                counts[t] = counts.get(t, 0) + 1
        _DF = {t: n / len(cards) for t, n in counts.items()}
    return _DF


def subtype_share():
    """{subtype (lowercase): share of commander-legal creatures with it}: the baseline for tribes."""
    global _SUB
    if _SUB is None:
        import mtg
        counts, n = {}, 0
        for c in mtg.cards():
            tl = faces(c)[0].get("type_line") or ""
            if mtg.legal(c) != "legal" or "Creature" not in tl: continue
            n += 1
            for s in set(tl.split("—", 1)[1].split()) if "—" in tl else ():
                counts[s.lower()] = counts.get(s.lower(), 0) + 1
        _SUB = {s: k / max(1, n) for s, k in counts.items()}
    return _SUB


def type_words():
    """Every subtype and card-type word, stemmed: the vocabulary engine words come from."""
    return {stem(s) for s in subtype_share()} | {stem(s) for s in TYPE_WORDS}


# ------------------------------------------------------------------ deck profile
class Deck:
    def __init__(self, path):
        import mtg
        self.path, self.stem = path, os.path.splitext(os.path.basename(path))[0]
        self.meta = mtg.parse_deck_meta(path)
        self.commanders, self.cards, self.names = [], [], set()
        for sec, _qty, name in mtg.parse_deck(path):
            if sec in ("sideboard", "maybeboard", "considering"): continue
            c, _how = mtg.find(name)
            if not c: continue
            (self.commanders if sec in ("commander", "commanders") else self.cards).append(c)
            self.names |= {mtg.norm(c["name"]), mtg.norm(c["name"].split(" // ")[0])}
        self.ci = set().union(*(set(c.get("color_identity", [])) for c in self.commanders)) if self.commanders else set("WUBRG")
        self.name = self.meta.get("name") or self.stem.replace("_", " ")
        self._profile()

    def _profile(self):
        df = doc_freq()
        nonland = [c for c in self.commanders + self.cards if "Land" not in (faces(c)[0].get("type_line") or "")]
        n = max(1, len(nonland))
        # Themes: words this deck uses far more often than Commander cards in general.
        tf = {}
        for c in nonland:
            for t in terms(c):
                tf[t] = tf.get(t, 0) + 1
        themes = [(t, k, (k / n) / df.get(t, 1e-4)) for t, k in tf.items()
                  if k >= 4 and df.get(t, 1) < 0.10 and (k / n) / df.get(t, 1e-4) >= 3]
        themes.sort(key=lambda x: -(x[1] * min(x[2], 20)))
        self.themes = {t: f"{k} deck cards" for t, k, _ in themes[:30]}
        # Tribes: creature types the deck runs five or more of, at 3x their usual share
        # (so the Humans every deck has don't count).
        sub, ncre = {}, 0
        for c in self.commanders + self.cards:
            tl = faces(c)[0].get("type_line") or ""
            if "Creature" in tl:
                ncre += 1
                for s in set(tl.split("—", 1)[1].split()) if "—" in tl else ():
                    sub[s.lower()] = sub.get(s.lower(), 0) + 1
        base = subtype_share()
        self.tribes = {s: k for s, k in sub.items() if k >= 5 and k / max(1, ncre) >= 3 * base.get(s, 0)}
        # Engine words, from the commander(s) and the header's key / loop cards: their keyword
        # abilities, the types they name, and their words that are also deck-wide themes.
        import mtg
        key_names = [x.strip() for x in re.split(r";", self.meta.get("key", "")) if x.strip()]
        for lp in self.meta.get("loop", []):
            key_names += [x.strip() for x in re.split(r"[>|]", lp) if x.strip()]
        keys = list(self.commanders)
        for nm in key_names:
            c, _ = mtg.find(nm)
            if c and c not in keys: keys.append(c)
        self.key_cards = [c["name"] for c in keys]
        self.engine, tw = {}, type_words()
        for c in keys:
            short = c["name"].split(",")[0].split(" // ")[0]
            kw = {stem(k.lower()) for k in c.get("keywords", [])}
            for t in terms(c, types=False):          # what the card says, not what it is
                if t != "legendary" and ((t in tw and df.get(t, 1) < 0.15) or
                                         (df.get(t, 1) < 0.10 and (t in kw or t in self.themes))):
                    self.engine.setdefault(t, short)
        # Package rules from the header: text:<regex> and ^name-pattern parts.
        self.package_rx = []
        for p in self.meta.get("package", []):
            if "=" not in p: continue
            pname, parts = p.split("=", 1)
            for part in parts.split("+"):
                part = part.strip()
                try:
                    if part.startswith("text:"):
                        self.package_rx.append((pname.strip(), part, re.compile(part[5:], re.I), "text"))
                    elif part.startswith("^"):
                        self.package_rx.append((pname.strip(), part, re.compile(part, re.I), "name"))
                except re.error:
                    pass

    def has(self, c):
        import mtg
        return mtg.norm(c["name"]) in self.names or mtg.norm(c["name"].split(" // ")[0]) in self.names

    def fits(self, c):
        """Reasons this card matches the deck, strongest first, and a sort score."""
        df = doc_freq()
        ts = terms(c)
        reasons, score = [], 0.0
        eng = sorted((t for t in ts if t in self.engine), key=lambda t: df.get(t, 0))
        if eng:
            reasons.append("shares engine words with " + "; ".join(
                f"{self.engine[t]} ({t})" for t in eng[:4]))
            score += 2 * len(eng)
        tl = all_types(c)
        tribe = [s for s in self.tribes if re.search(rf"\b{re.escape(s)}", tl.lower())]
        if tribe:
            reasons.append("is a " + ", ".join(s.title() for s in tribe) + f" ({', '.join(str(self.tribes[s]) for s in tribe)} in deck)")
            score += 2
        mentions = [s for s in self.tribes if s not in tribe and stem(s) in ts]
        if mentions:
            reasons.append("mentions " + ", ".join(s.title() for s in mentions))
            score += 1.5
        th = sorted((t for t in ts if t in self.themes and t not in eng), key=lambda t: df.get(t, 0))
        if th:
            reasons.append("deck themes: " + ", ".join(f"{t} ({self.themes[t]})" for t in th[:5]))
            score += len(th)
        for pname, part, rx, kind in self.package_rx:
            if rx.search(c["name"] if kind == "name" else full_text(c)):
                reasons.append(f"package {pname} ({part})")
                score += 3
        return reasons, score


# ------------------------------------------------------------------ card classification
ROLES = [
    ("ramp", r"\badd \{|\badd (?:one|two|three|x) mana|\badd an amount of|search[^.]*\bland cards?\b[^.]*battlefield|"
             r"play an additional land|spells? you cast cost \{\d\} less|\bcreate (?:a|two|three|x) treasure"),
    ("card draw", r"\bdraws? (?:a|an additional|two|three|four|five|x|that many|cards equal)\b|\binvestigate\b|"
                  r"create (?:a|two|three) clue|exile the top [^.]*\. (?:until|you may play|you may cast)"),
    ("removal", r"\b(?:destroy|exile) (?:target|up to (?:one|two|three|x) target|another target)|"
                r"deals? (?:\d+|x|that much) damage to (?:any target|target|each creature|each opponent's)|"
                r"(?:target|each) (?:player|opponent) sacrifices|\bgets? -\d+/-\d+|"
                r"return (?:target|up to one target) (?:nonland )?(?:permanent|creature|artifact|enchantment)[^.]*owner's hand|"
                r"\bfights?\b"),
    ("board wipe", r"\b(?:destroy|exile) all\b|\beach (?:other )?creature gets -|deals? \d+ damage to each creature|"
                   r"return all (?:nonland )?(?:permanents|creatures)"),
    ("counterspell", r"\bcounter (?:target|that|it|up to)"),
    ("protection", r"\bhexproof\b|\bindestructible\b|\bprotection from\b|\bphases? out\b|\bward\b|can't be countered"),
    ("recursion", r"(?:return|put)[^.]*\bfrom (?:your|a) graveyard (?:to|into|onto)|\bfrom your graveyard\b[^.]*\b(?:cast|play)\b|"
                  r"you may (?:cast|play) [^.]*from your graveyard"),
    ("graveyard hate", r"exile (?:target player's|each opponent's|all cards from|all graveyards|each graveyard|"
                       r"target card from a graveyard|up to \w+ target cards? from (?:a|an opponent's|graveyards))"),
    ("token maker", r"\bcreate (?:a|an|two|three|four|five|x|that many)\b[^.]*\btokens?\b"),
    ("wincon / drain", r"\bloses? (?:\d+|x|that much) life\b|\bwins? the game\b|each opponent loses"),
]
ROLES = [(n, re.compile(rx, re.I)) for n, rx in ROLES]
SEARCH_ANY = re.compile(r"\bsearch(?:es)?\b[^.]*\blibrar(?:y|ies)\b", re.I)


def roles(c):
    t = full_text(c)
    return [n for n, rx in ROLES if rx.search(t)]


def search_labels(c):
    import tutors
    out = []
    try:
        ts = tutors.card_tutors(c)
    except Exception:                         # a brand-new wording the parser chokes on is still a search card
        ts = []
    for t in ts:
        what = t.target.describe() if hasattr(t.target, "describe") else "a card"
        kind = "land search" if re.search(r"\b(?:lands?|basic|plains|island|swamp|mountain|forest|wastes)\b", what, re.I) else "tutor"
        dest = {"battlefield": "onto the battlefield", "hand": "to hand", "top": "to the top",
                "graveyard": "to the graveyard"}.get(t.dest, t.dest)
        out.append(f"{kind}: {what} {dest} ({t.kind}{', repeatable' if t.repeatable else ''})")
    if not out and SEARCH_ANY.search(full_text(c)):
        out.append("search effect (other players' libraries, or a wording the tutor parser doesn't read)")
    return list(dict.fromkeys(out))


def land_labels(c, ci):
    fs = faces(c)
    land_faces = [f for f in fs if "Land" in (f.get("type_line") or "")]
    if not land_faces or "Basic" in (land_faces[0].get("type_line") or ""):
        return []
    out = []
    if "Land" not in (fs[0].get("type_line") or ""):
        out.append("modal DFC: land back")
    made = set(c.get("produced_mana") or []) & (ci or set("WUBRG"))
    if len(made) >= 2: out.append("fixing (" + "".join(sorted(made, key="WUBRG".index)) + ")")
    lf = land_faces[0]
    text = REMINDER_RX.sub("", lf.get("oracle_text") or "")
    if re.search(r"enters (?:the battlefield )?tapped", text, re.I) and not re.search(r"tapped unless|untapped if|you may pay", text, re.I):
        out.append("enters tapped")
    other = [ln for ln in text.split("\n") if ln.strip() and not re.match(
        r"^\s*(?:\{T\}(?:, pay \d+ life)?: Add [^.]*\.|.*enters (?:the battlefield )?tapped.*|As .* enters.*choose a color.*)\s*$", ln, re.I)]
    if other: out.append("utility")
    return out


def render(c, why):
    lines = []
    for i, f in enumerate(faces(c)):
        nm = f.get("name") or c["name"]
        cost = f.get("mana_cost") or ""
        pt = f" {f['power']}/{f['toughness']}" if f.get("power") is not None else ""
        head = f"### {nm} {cost}".rstrip() if i == 0 else f"// {nm} {cost}".rstrip()
        lines.append(f"{head} — {f.get('type_line') or c.get('type_line', '')}{pt}")
        if i == 0:
            ci = "".join(c.get("color_identity", [])) or "C"
            tags = [f"[{ci}]", c.get("rarity", "")]
            rel = c.get("released_at", "")
            if rel > today(): tags.append(f"preview, legal from {rel}")
            if c.get("game_changer"): tags.append("Game Changer")
            lines.append("_" + " · ".join(t for t in tags if t) + "_")
            if why: lines.append("why: " + " | ".join(why))
        body = REMINDER_RX.sub("", f.get("oracle_text") or "").strip()
        if body: lines.append(body)
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ build
def paper_decks():
    out = []
    for raw in open(PAPER, encoding="utf-8"):
        s = raw.split("#", 1)[0].strip()
        if s: out.append(os.path.join(os.path.dirname(PAPER), s))
    return out


def cmd_build(args):
    sets, deck_args, opts, flag = [], [], {}, None
    for a in args:
        if a.startswith("--"):
            flag = a
            if a in ("--reprints", "--since-review", "--why"): opts[a], flag = True, None
        elif flag == "--decks":
            deck_args.append(a)
        elif flag in ("--out", "--from"):
            opts[flag], flag = a, None
        else:
            sets.append(a.lower())
    src, reprints = opts.get("--from"), opts.get("--reprints", False)
    if not sets:
        print("usage: setreview.py build SET [--decks DECK...] [--reprints] [--out DIR] [--from FILE]"); sys.exit(1)
    code = sets[0]
    out_dir = opts.get("--out") or os.path.join(REPO, "runs", "setreview", code)
    if src:
        cards = json.load(open(src, encoding="utf-8"))
    else:
        since = load_watch().get("since", "1993-01-01")
        q = f"e:{code} game:paper" + ("" if reprints else f" not:reprint date>={since}")
        cards = fetch_cards(q)
    cards = [c for c in cards if deckable(c)]
    if opts.get("--since-review"):
        done = load_reviews().get(code.upper())
        seen = load_watch().get("sets", {}).get(code, {}).get("cards", {})
        if done:
            cards = [c for c in cards if seen.get(c["name"], "9999") > done[0]]
            print(f"--since-review: {len(cards)} cards first seen after the {done[0]} review")
    if not cards:
        print(f"no cards found for set {code.upper()}"); sys.exit(1)
    playable, unplayable = [], []
    for c in cards:
        leg = (c.get("legalities") or {}).get("commander", "legal")
        if leg == "banned" or (leg == "not_legal" and c.get("released_at", "") <= today()):
            unplayable.append(c["name"])
        else:
            playable.append(c)
    decks = [Deck(p) for p in (deck_args or paper_decks())]
    os.makedirs(out_dir, exist_ok=True)
    set_name = next((c.get("set_name") for c in cards if c.get("set_name")), code.upper())
    print(f"=== SET REVIEW PACKETS: {set_name} ({code.upper()}) | {len(playable)} playable new cards"
          + (f" incl. reprints" if reprints else "") + (f" | {len(unplayable)} not legal: {', '.join(unplayable[:6])}" if unplayable else ""))
    written = []
    for d in decks:
        in_ci = [c for c in playable if set(c.get("color_identity", [])) <= d.ci]
        already = [c["name"] for c in in_ci if d.has(c)]
        pool = [c for c in in_ci if not d.has(c)]
        sections = {k: [] for k in ("search", "lands", "fits", "roles", "rest")}
        for c in pool:
            s_lab, l_lab = search_labels(c), land_labels(c, d.ci)
            fit, score = d.fits(c)
            r = [x for x in roles(c) if not (l_lab and x == "ramp")]     # every land makes mana
            why =s_lab + l_lab + fit + ([("roles: " + ", ".join(r))] if r else [])
            key = "search" if s_lab else "lands" if l_lab else "fits" if fit else "roles" if r else "rest"
            sections[key].append((score, c, why))
        for k in sections:
            sections[k].sort(key=lambda x: (-x[0], x[1]["name"]))
        path = os.path.join(out_dir, d.stem + ".md")
        with open(path, "w", encoding="utf-8") as fh:
            w = fh.write
            w(f"# Set review packet: {set_name} ({code.upper()}) for {d.name}\n\n")
            w(f"Generated {today()} by `scripts/setreview.py build`. Procedure: docs/SETREVIEW.md. "
              f"Deck file: {os.path.relpath(d.path, REPO).replace(os.sep, '/') if os.path.abspath(d.path).startswith(REPO) else d.path}.\n\n")
            w(f"- commander: {' + '.join(c['name'] for c in d.commanders)} [{''.join(sorted(d.ci, key='WUBRG'.index)) or 'C'}]"
              + (f" | bracket {d.meta['bracket']}" if d.meta.get("bracket") else "") + "\n")
            for k in ("plan", "key"):
                if d.meta.get(k): w(f"- {k}: {d.meta[k]}\n")
            for lp in d.meta.get("loop", []): w(f"- loop: {lp}\n")
            for p in d.meta.get("package", []): w(f"- package: {p}\n")
            w(f"- filter's read of the deck (sorting only, nothing was dropped for missing these):\n"
              f"  - engine words: {', '.join(sorted(d.engine)) or 'none'}\n"
              f"  - themes: {', '.join(sorted(d.themes)) or 'none'}\n"
              f"  - tribes: {', '.join(f'{s.title()} ({k})' for s, k in sorted(d.tribes.items())) or 'none'}\n\n")
            w(f"{len(pool)} new cards in color identity ({len(playable) - len(in_ci)} outside it skipped"
              + (f"; already in the deck: {', '.join(already)}" if already else "") + ").\n\n")
            titles = {"search": "1. Search effects (always shown: ramp, fixing, tutors)",
                      "lands": "2. Nonbasic lands (always shown)",
                      "fits": "3. Fits this deck (engine words, tribes, themes, packages)",
                      "roles": "4. Role players (ramp, draw, removal, protection...)",
                      "rest": "5. Everything else in color identity"}
            for k, title in titles.items():
                w(f"## {title}: {len(sections[k])}\n\n")
                for _s, c, why in sections[k]:
                    w(render(c, why) + "\n")
        written.append((d, path, {k: len(v) for k, v in sections.items()}, len(pool)))
        print(f"  {d.stem:32s} {len(pool):4d} cards  search {len(sections['search']):2d} | lands {len(sections['lands']):2d} | "
              f"fits {len(sections['fits']):3d} | roles {len(sections['roles']):3d} | rest {len(sections['rest']):3d}  "
              f"{os.path.getsize(path) / 1024:.0f} KB")
        if opts.get("--why"):                       # debugging the filter: each card's section and labels
            for k, rows in sections.items():
                for _s, c, why in rows:
                    print(f"      [{k}] {c['name']}: {' | '.join(why) or '-'}")
    brief = os.path.join(out_dir, "BRIEF.md")
    with open(brief, "w", encoding="utf-8") as fh:
        fh.write(f"# {set_name} ({code.upper()}) set review: one session per deck\n\n"
                 f"Packets built {today()}. Procedure: docs/SETREVIEW.md. Start each session in the repo folder "
                 f"itself (no worktree: runs/ is gitignored, so a worktree can't see these packets).\n\n")
        for d, path, _counts, _n in written:
            rel = os.path.relpath(path, REPO).replace(os.sep, "/")
            fh.write(f"## {d.name}\n\n> Set review of {set_name} ({code.upper()}) for {d.name}. Follow docs/SETREVIEW.md. "
                     f"Packet: {rel}. Write the review to {rel[:-3]}_review.md. Don't edit decks/ or commit.\n\n")
    print(f"packets: {os.path.relpath(out_dir, REPO)} | session prompts: {os.path.relpath(brief, REPO)}")


CMDS = {"check": cmd_check, "status": cmd_status, "build": cmd_build, "done": cmd_done}

if __name__ == "__main__":
    utf8_stdio()
    sys.path.insert(0, ROOT)
    if len(sys.argv) < 2 or sys.argv[1] not in CMDS:
        print(__doc__); sys.exit(1)
    CMDS[sys.argv[1]](sys.argv[2:])
