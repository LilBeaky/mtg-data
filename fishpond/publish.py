"""Publishing a run's game page as an artifact (docs/FISHPOND.md "Publishing"): two stable artifacts per deck.

The user, 2026-12-04: one artifact per deck, republished every run, "it makes stat-tracking these decks easier", and variant
tests must not overwrite the deck's baseline. So each deck has two artifacts, both republished in place (the artifact's
version history keeps every earlier run):

  baseline  "Fishpond: <deck>"      runs of the saved list as it is, at the standard settings, against real decks only
  lab       "Fishpond lab: <deck>"  everything else: --variant, swap tests, other AI profiles or lookahead, the pilot off or on
                                    one seat, FISHPOND_JVM switches, a --commander override, the cli engine, dummy seats
A study (several decks) gets a new artifact of its own each time.

The registry (fishpond/artifacts.json, committed) maps each deck to its two artifacts and keeps a row per published run:
date, games, record, the pod, the list's hash (so a changed list shows) and the pilot build. Each published page carries
that history above the games, so the baseline page is the deck's stat sheet.

  python3 -m fishpond publish RUN_DIR [--lab]       prepare: RUN_DIR/publish/ and the plan (JSON: kind, files, title, slug)
  python3 -m fishpond publish RUN_DIR --record --slug S --version V --url U   after the artifact tool published it
  python3 -m fishpond publish --list                each deck's artifacts and its last runs

The assistant publishes (a hook can't call the artifact tool): prepare, publish the files with the artifact tool (slug and the
live version as base_version when the plan names a slug; a new artifact otherwise), then --record and commit the registry.
"""
import datetime, glob, hashlib, html, json, math, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
REGISTRY = os.path.join(HERE, "artifacts.json")
STANDARD = {"hero_ai": "Default", "sim": "hybrid", "opp_sim": "hybrid", "engine": "harness", "pilot_seats": "all"}


# ------------------------------------------------------------------------------------------------------------- registry
def load():
    if os.path.exists(REGISTRY):
        return json.load(open(REGISTRY, encoding="utf-8"))
    return {"decks": {}, "studies": []}


def save(reg):
    with open(REGISTRY, "w", encoding="utf-8") as fh:
        json.dump(reg, fh, indent=1, ensure_ascii=False)
        fh.write("\n")


# ------------------------------------------------------------------------------------------------------------ the run
def _json(path):
    return json.load(open(path, encoding="utf-8"))


def _records(run_dir):
    p = os.path.join(run_dir, "games.jsonl")
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()] if os.path.exists(p) else []


def _deck_path(deck):
    return deck if os.path.isabs(deck) else os.path.join(REPO, deck)


def deck_key(deck):
    return os.path.splitext(os.path.basename(deck))[0]


def deck_name(deck):
    try:
        for line in open(_deck_path(deck), encoding="utf-8"):
            m = re.match(r"#\s*name:\s*(.+)", line)
            if m:
                return m.group(1).strip()
    except OSError:
        pass
    return deck_key(deck).replace("_", " ")


def deck_sha(deck):
    """The list's cards (comments and tags ignored), so a header edit isn't a list change."""
    try:
        cards = []
        for line in open(_deck_path(deck), encoding="utf-8"):
            line = line.split("#", 1)[0].strip()
            if re.match(r"\d+\s+\S", line):
                cards.append(line)
        return hashlib.sha1("\n".join(sorted(cards)).encode()).hexdigest()[:8]
    except OSError:
        return ""


def _repo_rev():
    try:
        return subprocess.run(["git", "-C", REPO, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def classify(run_dir, force_lab=False):
    """(kind, deck, why) for a run folder: kind is baseline, lab or study; why lists what made a run a lab run."""
    if os.path.exists(os.path.join(run_dir, "design.json")):                   # a swap test
        d = _json(os.path.join(run_dir, "design.json"))
        return "lab", d["deck"], ["swap test " + os.path.basename(d.get("spec", ""))]
    if not os.path.exists(os.path.join(run_dir, "meta.json")):
        if glob.glob(os.path.join(run_dir, "*", "meta.json")):
            return "study", None, []
        sys.exit(f"fishpond publish: {run_dir} is not a run, swap test or study folder")
    m = _json(os.path.join(run_dir, "meta.json"))
    if not m.get("complete"):
        sys.exit(f"fishpond publish: {run_dir} is a partial run; finish it first (python3 -m fishpond run --resume {run_dir})")
    why = []
    if force_lab: why.append("published as lab")
    if m.get("variants"): why.append("variants: " + "; ".join(v.split("|", 1)[0] for v in m["variants"]))
    for k, std in STANDARD.items():
        if m.get(k, std) != std: why.append(f"{k} {m.get(k)}")
    if any(a != "Default" for a in m.get("opp_ai") or []): why.append("opponent AI " + ",".join(m["opp_ai"]))
    if not m.get("pilot", True): why.append("pilot off")
    if m.get("jvm"): why.append("JVM switches " + m["jvm"])
    if m.get("commander_opt"): why.append("commander " + m["commander_opt"])
    if any(s.get("kind") != "opponent" for r in _records(run_dir) for s in r.get("pod") or []):
        why.append("dummy seats")
    return ("lab" if why else "baseline"), m["deck"], why


def _wilson(k, n):
    if not n: return 0.0, 0.0
    z, p = 1.96, k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, c - h), min(1.0, c + h)


def summary(run_dir, kind, why):
    """One registry row for a run (or a swap test)."""
    row = {"run": os.path.relpath(os.path.abspath(run_dir), REPO), "kind": kind, "date": datetime.date.today().isoformat(),
           "repo": _repo_rev(), "why": "; ".join(why)}
    if os.path.exists(os.path.join(run_dir, "design.json")):
        d = _json(os.path.join(run_dir, "design.json"))
        row.update(games=d.get("games", 0), deck_sha=deck_sha(d["deck"]), builds={}, pod="3 dummies (swap test)")
        return row
    m, recs = _json(os.path.join(run_dir, "meta.json")), _records(run_dir)
    builds = {}
    for r in recs:
        b = builds.setdefault(r.get("build") or "base", {"won": 0, "lost": 0, "draw": 0})
        b[{"win": "won", "loss": "lost"}.get(r.get("result"), "draw")] += 1
    opps = sorted({s["deck"].split(",")[0] for r in recs for s in r.get("pod") or [] if s.get("kind") == "opponent"})
    dummies = max([sum(s.get("kind") != "opponent" for s in r.get("pod") or []) for r in recs] or [0])
    pod = ", ".join(opps) or "dummies"
    if opps and dummies: pod += f" (+ up to {dummies} dummies)"
    row.update(games=len(recs), builds=builds, pod=pod, deck_sha=deck_sha(m["deck"]), seed=m.get("seed"),
               forge=m.get("forge"), patches=m.get("patches"))
    return row


# ---------------------------------------------------------------------------------------------------------- the page
def _record_text(b):
    n = b["won"] + b["lost"] + b["draw"]
    lo, hi = _wilson(b["won"], n)
    s = f'{b["won"]}-{b["lost"]}' + (f'-{b["draw"]}' if b["draw"] else "")
    return s, (f"{100 * b['won'] / n:.0f}% ({100 * lo:.0f}-{100 * hi:.0f})" if n else "-")


def history_html(entry, kind, row, other_url):
    """The run-history section the page carries above its games: every run of this kind for the deck, this one first."""
    e = html.escape
    rows = [r for r in entry.get("runs", []) if r["kind"] == kind and r["run"] != row["run"]] + [row]
    rows.reverse()
    body = []
    for i, r in enumerate(rows):
        prev = rows[i + 1] if i + 1 < len(rows) else None
        changed = prev is not None and prev.get("deck_sha") and r.get("deck_sha") != prev.get("deck_sha")
        builds = r.get("builds") or {}
        rec = "; ".join(f"{e(k)} {_record_text(v)[0]}" if len(builds) > 1 else _record_text(v)[0] for k, v in builds.items()) or "-"
        pct = "; ".join(_record_text(v)[1] for v in builds.values()) or "-"
        note = " · ".join(x for x in [("list changed" if changed else ""), e(r.get("why", ""))] if x)
        this = " (this run)" if r is row else ""
        body.append(f'<tr><td>{e(r["date"])}{this}</td><td class=n>{r.get("games", 0)}</td><td class=n>{rec}</td>'
                    f'<td class=n>{pct}</td><td class=opp>{e(r.get("pod", ""))}</td><td>{note}</td>'
                    f'<td><code>{e(r.get("deck_sha", ""))}</code> <code>{e(r.get("repo", ""))}</code></td></tr>')
    label = "Baseline: the saved list, standard settings, real decks" if kind == "baseline" else \
        "Lab: experiments (variants, swap tests, changed settings). The baseline is the deck's real record"
    link = f' · <a href="{e(other_url)}">{"lab runs" if kind == "baseline" else "baseline"}</a>' if other_url else ""
    return f"""
<style>
.fp-hist {{ margin: 0 0 18px; padding: 14px 16px; background: var(--panel, #fff); border: 1px solid var(--line, #ddd); border-radius: 10px; min-width: 0; max-width: 100% }}
.fp-hist h2 {{ margin: 0 0 4px; font: 600 1.15rem var(--display, sans-serif) }}
.fp-hist p {{ margin: 0 0 10px; color: var(--muted, #666); font-size: .9rem }}
.fp-hist .scroll {{ overflow-x: auto; max-width: 100% }}
.fp-hist table {{ border-collapse: collapse; width: 100%; min-width: 640px; table-layout: auto; font-size: .88rem }}
.fp-hist th, .fp-hist td {{ text-align: left; padding: 5px 8px; border: 0; border-top: 1px solid var(--line, #ddd); vertical-align: top }}
.fp-hist th {{ font: 600 .82rem var(--body, sans-serif); letter-spacing: 0; color: var(--muted, #666); border-top: 0; position: static; background: none }}
.fp-hist .n {{ text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums }}
.fp-hist td.opp {{ max-width: 260px }}
.fp-hist code {{ font: .78rem var(--mono, monospace); color: var(--muted, #666); white-space: nowrap }}
</style>
<section class="fp-hist" aria-label="Run history">
  <h2>Run history</h2>
  <p>{label}{link}. Win rate with its 95% interval; the codes are the list's hash and the repo's commit.</p>
  <div class="scroll"><table>
    <thead><tr><th>Date</th><th class=n>Games</th><th class=n>Record</th><th class=n>Win rate</th><th>Opponents</th><th>Notes</th><th>List · build</th></tr></thead>
    <tbody>{"".join(body)}</tbody>
  </table></div>
</section>
"""


def _inject(page, section, title):
    page = re.sub(r"<title>.*?</title>", f"<title>{html.escape(title)}</title>", page, count=1, flags=re.S)
    if "</header>" in page:
        return page.replace("</header>", "</header>" + section, 1)
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + section, page, count=1)


def prepare(run_dir, force_lab=False):
    run_dir = os.path.abspath(run_dir)
    kind, deck, why = classify(run_dir, force_lab)
    out = os.path.join(run_dir, "publish")
    os.makedirs(out, exist_ok=True)
    reg = load()
    if kind == "study":
        files = [{"as": "index.html", "path": os.path.join(run_dir, "index.html")}]
        if not os.path.exists(files[0]["path"]):
            sys.exit(f"fishpond publish: no index.html in {run_dir}; write it with python3 -m fishpond page {run_dir}")
        for p in sorted(glob.glob(os.path.join(run_dir, "*", "games.html"))):
            files.append({"as": os.path.relpath(p, run_dir), "path": p})
        return {"kind": "study", "title": "Fishpond study: " + os.path.basename(run_dir), "slug": None, "files": files,
                "record": f"python3 -m fishpond publish {os.path.relpath(run_dir, REPO)} --record --slug SLUG --version VERSION --url URL"}
    key, name = deck_key(deck), deck_name(deck)
    entry = reg["decks"].get(key, {})
    title = ("Fishpond: " if kind == "baseline" else "Fishpond lab: ") + name
    src = os.path.join(run_dir, "swaptest.html" if os.path.exists(os.path.join(run_dir, "design.json")) else "games.html")
    if not os.path.exists(src):
        sys.exit(f"fishpond publish: {src} is missing; write it with python3 -m fishpond page {run_dir}")
    other = entry.get("lab" if kind == "baseline" else "baseline", {}).get("url")
    page = _inject(open(src, encoding="utf-8").read(), history_html(entry, kind, summary(run_dir, kind, why), other), title)
    dest = os.path.join(out, "index.html")
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(page)
    art = entry.get(kind) or {}
    return {"kind": kind, "deck": key, "why": why, "title": title, "slug": art.get("slug"),
            "files": [{"as": "index.html", "path": dest}],
            "next": ("republish: get_artifact(slug) for the live version and its read mode, then publish_files with slug, "
                     "base_version (and shared_live when read isn't owner), omitting title unless it changed")
            if art.get("slug") else "new artifact: publish_files with this title and icon 'chart'",
            "record": f"python3 -m fishpond publish {os.path.relpath(run_dir, REPO)} --record --slug SLUG --version VERSION --url URL"
                      + (" --lab" if force_lab else "")}


def record(run_dir, slug, version, url, force_lab=False):
    run_dir = os.path.abspath(run_dir)
    kind, deck, why = classify(run_dir, force_lab)
    reg = load()
    if kind == "study":
        reg["studies"] = [s for s in reg["studies"] if s.get("dir") != os.path.relpath(run_dir, REPO)]
        reg["studies"].append({"dir": os.path.relpath(run_dir, REPO), "slug": slug, "url": url, "version": version,
                               "date": datetime.date.today().isoformat()})
    else:
        e = reg["decks"].setdefault(deck_key(deck), {"name": deck_name(deck), "runs": []})
        e["name"] = deck_name(deck)
        e[kind] = {"slug": slug, "url": url, "title": ("Fishpond: " if kind == "baseline" else "Fishpond lab: ") + e["name"]}
        row = summary(run_dir, kind, why)
        row["version"] = version
        e["runs"] = [r for r in e["runs"] if not (r["run"] == row["run"] and r["kind"] == kind)] + [row]
    save(reg)
    print(f"fishpond publish: recorded {kind} {url} in {os.path.relpath(REGISTRY, REPO)}; commit and push it")


def listing():
    reg = load()
    for key, e in sorted(reg["decks"].items()):
        print(f"{e.get('name', key)}")
        for kind in ("baseline", "lab"):
            if e.get(kind): print(f"  {kind:8} {e[kind]['url']}")
        for r in [r for r in e.get("runs", [])][-5:]:
            rec = "; ".join(f"{k} {_record_text(v)[0]}" for k, v in (r.get("builds") or {}).items())
            print(f"    {r['date']} {r['kind']:8} {r.get('games', 0):>4} games  {rec}  {r.get('pod', '')}")
    for s in reg.get("studies", []):
        print(f"study {s['dir']}: {s['url']}")


def main(args):
    if args.list:
        return listing()
    if not args.run:
        sys.exit("fishpond publish: name a run folder (or --list)")
    if args.record:
        if not (args.slug and args.version and args.url):
            sys.exit("fishpond publish --record needs --slug, --version and --url from the publish result")
        return record(args.run, args.slug, args.version, args.url, args.lab)
    print(json.dumps(prepare(args.run, args.lab), indent=1))
