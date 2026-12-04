#!/usr/bin/env python3
"""Offline checks for Fishpond's log parser (run by tests/smoke.py; Forge is not needed).

The fixtures in tests/fishpond/ are real Forge 2.0.15 game logs, trimmed of phase and mana lines:
  vacuum_win.log     Chulane vs 3 dummies (stock sim): combat win
  vacuum_decked.log  Chulane vs 3 dummies (stock sim): Primal Surge empties the library, a draw decks it; the dummies
                     play on to the wall clock
  real_pod.log       Chulane vs Yusri / Zur / Klauth (stock sim): Yusri's Aetherflux Reservoir kills seats 3 and 4,
                     then Yusri kills Chulane in combat
  harness_cap.log    Chulane vs 3 dummies (harness): stopped after hero turn 4 (--cap 4), with #FP snapshot and end lines

  python3 tests/fishpond_units.py     # prints failures + "units: all N passed"; exit 1 on failure
"""
import os, sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO); sys.path.insert(0, os.path.join(REPO, "scripts"))
import mtg  # noqa: E402
from fishpond import logparse as lp  # noqa: E402

FIX = os.path.join(REPO, "tests", "fishpond")
fails, count = [], 0

def check(name, got, want):
    global count
    count += 1
    if got != want: fails.append(f"{name}: got {got!r}, want {want!r}")

def seat_from(path, k, kind, tag):
    names, cmds = set(), []
    for s, q, n in mtg.parse_deck(path):
        c = mtg.find(n)[0]
        if not c: continue
        names |= {c["name"]} | {f.strip() for f in c["name"].split(" // ")}
        if s in ("commander", "commanders"): cmds.append(c["name"])
    return lp.Seat(k, tag, kind, names, cmds)

HERO = seat_from(os.path.join(REPO, "tests", "forge", "chulane.txt"), 1, "hero", "Chulane")
DUMMY = lambda k: lp.Seat(k, "Dummy", "dummy", {"Isamaru, Hound of Konda", "Wastes"}, ["Isamaru, Hound of Konda"])
VAC = {1: HERO, 2: DUMMY(2), 3: DUMMY(3), 4: DUMMY(4)}
OWN = os.path.join(REPO, "decks")
REAL = {1: HERO, 2: seat_from(os.path.join(OWN, "Ians_Yusri_Omni.txt"), 2, "opponent", "Yusri"),
        3: seat_from(os.path.join(OWN, "Ians_Zur_Wizardcycling.txt"), 3, "opponent", "Zur"), 4: seat_from(os.path.join(OWN, "Ians_Klauth_Dragons.txt"), 4, "opponent", "Klauth")}

def load(name):
    return [l.rstrip("\n") for l in open(os.path.join(FIX, name), encoding="utf-8") if l.strip()]

# ---- vacuum win (log checked by hand: Chulane cast on hero turn 5 = global turn 17; seat 3 dies first)
r = lp.parse_game(load("vacuum_win.log"), VAC)
check("win result", (r["result"], r["route"], r["loss"]), ("win", "combat", None))
check("win order (hero took global turn 1)", r["order"], 1)
check("win commander resolved", r["cmd_resolved"], [5])
check("win first casts", [r["first_cast"].get(c) for c in ("Bloom Tender", "Esper Sentinel", "Shrieking Drake")], [2, 3, 4])
check("win deaths", [(d["seat"], d["t"], d["route"], d["by"]) for d in r["deaths"]], [(3, 11, "combat", 1), (2, 13, "combat", 1), (4, 15, "combat", 1)])
check("win damage per turn T1-T6", [t["dmg"] for t in r["turns"][:6]], [0, 0, 1, 2, 3, 5])
check("win end turn", r["end_t"], 15)
check("win dummies never acted", r["dummy_acts"], [])
check("win kept", r["kept"], 7)

# ---- decked in the Primal Surge turn, dummies play on to the clock
r = lp.parse_game(load("vacuum_decked.log"), VAC)
check("decked result", (r["result"], r["loss"]["why"], r["loss"]["t"]), ("loss", "decked", 9))
check("decked tags", sorted(r["tags"]), ["self_decked", "surge_trap"])
check("decked last cast", r["loss"]["last_cast"], "Primal Surge")
check("decked clock seen", r["stopped"], True)
check("decked order (hero 4th)", r["order"], 4)
check("decked opponents alive", r["deaths"], [])

# ---- real pod: Yusri's Aetherflux kills seats 3 and 4 (noncombat), then Chulane in combat
r = lp.parse_game(load("real_pod.log"), REAL)
check("real result", (r["result"], r["loss"]["why"], r["loss"]["route"], r["loss"]["by"]), ("loss", "life", "combat", 2))
check("real deaths", [(d["seat"], d["t"], d["route"], d["by"], d["src"]) for d in r["deaths"]],
      [(3, 4, "noncombat", 2, "Aetherflux Reservoir"), (4, 4, "noncombat", 2, "Aetherflux Reservoir")])
check("real loss turn", r["loss"]["t"], 5)
check("real killing blow = biggest share (Okaun's coin-flip doubled 12288)", r["loss"]["src"], "Okaun, Eye of Chaos")

# ---- harness: turn cap leaves every survivor marked a winner (a draw for us); snapshots and the end line parse
block = load("harness_cap.log")
snaps, end = lp.harness_lines(block)
r = lp.parse_game([l for l in block if not l.startswith("#FP")], VAC)
check("cap result", r["result"], "draw")
check("cap stop", end["stop"], "cap")
check("cap hero turns", (end["hero_turns"], r["hero_turns"]), (4, 4))
check("cap snapshots", (len(snaps), sorted(snaps["1"])), (4, ["end", "main"]))
check("cap end snapshot fields", all(k in snaps["4"]["end"] for k in ("lands", "hand", "gy", "life", "disc", "recur")), True)
check("cap T1 main phase is before the land drop", snaps["1"]["main"]["lands"], 0)
check("cap hand at the end", end["hand"], ['Drift of Phantasms', 'Silverback Elder', 'Whitemane Lion', 'Forest', 'Lotus Cobra'])
check("cap no deaths", r["deaths"], [])

# ---- outcome strings (Forge's en-US texts)
check("outcome alt win", lp.outcome_kind("has won due to effect of 'Thassa's Oracle'"), ("won", "alternate win", "Thassa's Oracle"))
check("outcome poison", lp.outcome_kind("has lost because of obtaining 10 poison counters")[1], "poison")
check("outcome generals", lp.outcome_kind("has lost due to accumulation of 21 damage from generals")[1], "commander damage")
check("outcome opp alt", lp.outcome_kind("has lost because an opponent has won by spell 'Approach of the Second Sun'"),
      ("lost", "opponent alternate win", "Approach of the Second Sun"))

# ---- pilot policy intel (fishpond/policy.py): pure functions, no Forge needed
from fishpond import policy as po  # noqa: E402
slide = {"name": "Astral Slide", "type_line": "Enchantment", "oracle_text": "Whenever a player cycles a card, you may exile target creature."}
steppe = {"name": "Secluded Steppe", "type_line": "Land", "oracle_text": "Cycling {W} ({W}, Discard this card: Draw a card.)", "colors": []}
step = {"name": "Step Through", "type_line": "Sorcery", "oracle_text": "Return two target creatures to their owners' hands.\nWizardcycling {2}", "colors": ["U"]}
bear = {"name": "Grizzly Bears", "type_line": "Creature — Bear", "oracle_text": "", "colors": ["G"]}
check("policy payoff from synergy tag", po.payoffs_of({"synergy-cycling", "cycle-ons-cycling-matters", "synergy-white"}), {"cycling"})
check("policy 'X matters' payoff", po.payoffs_of({"coin flips matter", "coin flip"}), {"coin flip"})
check("policy activated-only card", (po.activated_only({"oracle_text": "{1}: The next time you would draw a card this turn, you gain 5 life instead."}),
                                     po.activated_only(slide)), (True, False))
check("policy cycling enablers", [po.is_enabler("cycling", c, set()) for c in (steppe, step, bear)], [True, True, False])
check("policy typal enabler", po.is_enabler("typal-bear", bear, set()), True)
check("policy engine strength: specific beats broad", (po.strength(27, 100), po.strength(62, 100)), (1.0, 0.15))
check("policy roles from tags", po.roles_of(slide, {"protection", "repeatable crime"}), ["engine", "protection"])
check("policy roles from text", po.roles_of({"name": "x", "type_line": "Sorcery", "oracle_text": "Search your library for a card"}, set()), ["tutor"])
check("policy priority header", po.priority_list({"priority": ["Astral Slide > Step Through", "Necrodominance; Approach of the Second Sun"]}),
      ["Astral Slide", "Step Through", "Necrodominance", "Approach of the Second Sun"])
_s, _e = lp.harness_lines(['#FP-POLICY {"seat": 1, "gt": 9, "kind": "search", "src": "Zur the Enchanter", "pick": "Astral Slide", "forge": "Grasp of Fate", "layer": "engine", "mode": "policy", "top": []}',
                           '#FP-END {"id": 0, "seed": 1, "stop": "cap", "ms": 1, "hero_turns": 3, "global_turns": 12, "players": {}, "hand": [], "lib": 50}'])
check("policy log parsed", [(p["pick"], p["layer"]) for p in _e["policy_log"]], [("Astral Slide", "engine")])
_s, _e = lp.harness_lines(['#FP-LINE {"seat": "1", "commander": "Heliod, Sun-Crowned", "kind": "closer", "line": "Heliod + Triskelion", "avail": [8, 9], "did": [], "won": true}',
                           '#FP-END {"id": 0, "seed": 1, "stop": "natural", "ms": 1, "hero_turns": 3, "global_turns": 12, "players": {}, "hand": [], "lib": 50}'])
check("win-line audit parsed", [(x["line"], x["avail"], x["did"]) for x in _e["lines"]], [("Heliod + Triskelion", [8, 9], [])])
_s, _e = lp.harness_lines(['#FP-CASTPLAN {"deck": "Xyris, the Writhing Storm", "levels": [40, 3, 2, 0]}',
                           '#FP-END {"id": 0, "seed": 1, "stop": "natural", "ms": 1, "hero_turns": 3, "global_turns": 12, "players": {}, "hand": [], "lib": 50}'])
check("cast-plan counts parsed", _e["castplan"], [{"deck": "Xyris, the Writhing Storm", "levels": [40, 3, 2, 0]}])
import tempfile as _tf, json as _js
from fishpond import lines as _ln
with _tf.TemporaryDirectory() as _d:
    _run = os.path.join(_d, "V05_test"); os.makedirs(_run)
    with open(os.path.join(_run, "games.jsonl"), "w", encoding="utf-8") as _fh:
        for _g, (_av, _did, _won) in enumerate([([8, 9], [], True), ([5], [5], True), ([], [], False)]):
            _fh.write(_js.dumps({"game": _g, "lines": [{"seat": "1", "commander": "Heliod, Sun-Crowned", "kind": "closer",
                                                       "line": "Heliod + Triskelion", "avail": _av, "did": _did, "won": _won}]}) + chr(10))
    _a = _ln.tally([_d])[("Heliod, Sun-Crowned", "closer", "Heliod + Triskelion")]
check("win-line audit tally", (_a["games"], _a["avail_games"], _a["did_games"], _a["avail_turns"], _a["did_turns"], _a["won_did"], _a["misses"]),
      (3, 2, 1, 3, 1, 1, ["V05 g0 s1"]))
with _tf.TemporaryDirectory() as _d:
    _run = os.path.join(_d, "V05_test"); os.makedirs(_run)
    with open(os.path.join(_run, "games.jsonl"), "w", encoding="utf-8") as _fh:
        for _g, (_av, _won, _cf, _t) in enumerate([([8], True, 4, 9), ([], False, -1, 6), ([], False, 5, 7)]):
            _fh.write(_js.dumps({"game": _g, "lines": [
                {"seat": "1", "commander": "Heliod, Sun-Crowned", "kind": "closer", "line": "Heliod + Triskelion", "avail": _av, "did": [], "won": _won},
                {"seat": "1", "commander": "Heliod, Sun-Crowned", "kind": "reach", "line": "reach", "avail": [], "did": [], "won": _won,
                 "cmd_first": _cf, "turns": _t}]}) + chr(10))
    _r = _ln.reach([_d])["Heliod, Sun-Crowned"]
    _t = _ln.tally([_d])
check("reach: lines reached, commander out, turns", (_r["games"], _r["reached"], _r["reached_won"], _r["first"], _r["cmd_first"], _r["cmd_never"], _r["turns"]),
      (3, 1, 1, [8], [4, 5], 1, [9, 6, 7]))
check("reach records stay out of the line tally", sorted(k[1] for k in _t), ["closer"])

# ---- the game page (fishpond/gamepage.py): a two-seat game in a worker log, as the harness writes it
from fishpond import gamepage as _gp  # noqa: E402
import tempfile as _tf2
with _tf2.TemporaryDirectory() as _d2:
    os.makedirs(os.path.join(_d2, "logs"))
    _brd = lambda t, k1, k2: "#FP-BOARD " + _js.dumps({"t": t, "seats": {
        "1": {"life": 40, "out": False, "hand": 6, "lib": 90, "gy": 0, "poison": 0, "lands": t, "creatures": k1, "other": [],
              "cmd": [{"n": "Klauth, Unrivaled Ancient", "zone": "Battlefield" if k1 else "Command", "casts": 1 if k1 else 0}], "cmd_dmg": {}},
        "2": {"life": 40 - 7 * (t >= 3), "out": False, "hand": 7, "lib": 90, "gy": 1 * (t >= 2), "poison": 0, "lands": t, "creatures": k2,
              "other": [], "cmd": [{"n": "Zur the Enchanter", "zone": "Command", "casts": 1 * (t >= 2)}], "cmd_dmg": {}}}})
    _kl = [{"n": "Klauth, Unrivaled Ancient", "p": 7, "t": 7, "cmd": True}]
    open(os.path.join(_d2, "logs", "worker_s1_0.log"), "w", encoding="utf-8").write(chr(10).join([
        '#FP-PLAN {"t": 1, "seat": "Ai(1)-Klauth", "phase": "MAIN1", "budget": 1, "restricted": 0, "reserve": 0, "steps": [], "left_out": [{"card": "Klauth, Unrivaled Ancient", "cost": 7, "value": 1486}]}',
        _brd(1, [], []), _brd(2, [], [{"n": "Zur the Enchanter", "p": 1, "t": 4, "cmd": True}]), _brd(3, _kl, []),
        '#FP-MOVE {"t": 2, "seat": "2", "by": "2", "src": "Step Through", "trigger": false, "card": "Archaeomancer", "from": "Library", "to": "Hand"}',
        '#FP-MOVE {"t": 2, "seat": "2", "by": "2", "src": "Show and Tell", "trigger": false, "card": "Omniscience", "from": "Hand", "to": "Battlefield"}',
        '#FP-MOVE {"t": 2, "seat": "1", "by": "2", "src": "Show and Tell", "trigger": false, "card": "Ghalta, Primal Hunger", "from": "Hand", "to": "Battlefield"}',
        '#FP-WIPE {"t": 2, "seat": "Ai(2)-Zur", "card": "Cyclonic Rift", "self": 0, "opp": {}, "keeps": false, "verdict": "refuse: not enough"}',
        "Turn: Turn 1 (Ai(1)-Klauth)", "Land: Ai(1)-Klauth played Forest (5)",
        "Turn: Turn 2 (Ai(2)-Zur)", "Add To Stack: Ai(2)-Zur cast Zur the Enchanter", "Add To Stack: Ai(2)-Zur activated Step Through",
        "Add To Stack: Ai(2)-Zur cast Show and Tell",
        "Add To Stack: Ai(1)-Klauth cast Beast Within targeting [Zur the Enchanter (60)]",
        "Zone Change: Zur the Enchanter (60) was put into Graveyard from Battlefield.",
        "Turn: Turn 3 (Ai(1)-Klauth)", "Add To Stack: Ai(1)-Klauth cast Klauth, Unrivaled Ancient",
        "Combat: Ai(1)-Klauth assigned Klauth, Unrivaled Ancient (7) to attack Ai(2)-Zur.",
        "Damage: Klauth, Unrivaled Ancient (7) deals 7 combat damage to Ai(2)-Zur.", "Life: Life: Ai(2)-Zur 40 > 33",
        "Game Outcome: Ai(2)-Zur has lost because life total reached 0",
        '#FP-END ' + _js.dumps({"id": 0, "seed": 7, "stop": "natural", "global_turns": 3, "players": {
            "1": {"name": "Ai(1)-Klauth", "outcome": "has won because all opponents have lost", "life": 40},
            "2": {"name": "Ai(2)-Zur", "outcome": "has lost because life total reached 0", "life": 0}}})]) + chr(10))
    _gs = _gp.load_run(_d2)
    _g = _gs[0]
    check("game page: seats, winner, commander first cast on own turn 2", (_g["names"], _g["winner"], _g["stats"][1]["cmd_first"], _g["stats"][2]["cmd_first"]),
          ({1: "Klauth", 2: "Zur"}, 1, 2, 1))
    check("game page: removal names its card and caster", [m["text"] for m in _g["moments"] if m["kind"] == "removed"],
          ["Zur the Enchanter dies to Beast Within (Klauth)"])
    check("game page: a turn's plan, combat damage and end-of-turn board", (_g["rows"][0]["plan"]["budget"], _g["rows"][2]["dmg"], _g["rows"][2]["board"]["creatures"][0]["p"]),
          (1, {2: 7}, 7))
    check("game page: what a tutor found and what Show and Tell put out, on the play that did it", [it[2] for it in _g["rows"][1]["items"] if len(it) > 2],
          ["found Archaeomancer", "Omniscience onto the battlefield; Klauth: Ghalta, Primal Hunger onto the battlefield"])
    check("game page: seats in turn order", _g["order"], [1, 2])
    _col = _gp.deck_colors({"Klauth": ["Klauth, Unrivaled Ancient"], "Zur": ["Zur the Enchanter"]})
    check("game page: deck colors from color identity", (_col["Klauth"]["identity"], _col["Zur"]["identity"]), ("RG", "WUB"))
    check("game page: the page is written", os.path.basename(_gp.write(_d2) or ""), "games.html")
    _st = os.path.join(_d2, "study"); os.makedirs(_st)
    os.rename(os.path.join(_d2, "logs"), os.path.join(_st, "T01_pod", "logs") if os.makedirs(os.path.join(_st, "T01_pod")) is None else None)
    _ix = _gp.study_index(_st)
    _ixd = _js.loads(open(_ix, encoding="utf-8").read().split("const DATA = ")[1].split(";\nconst esc")[0].replace("<\\/", "</"))
    check("study index: decks pooled over pods, the pod's page written", (sorted(_ixd["decks"]), _ixd["decks"]["Klauth"]["wins"],
          _ixd["pods"][0]["pod"], os.path.exists(os.path.join(_st, "T01_pod", "games.html"))), (["Klauth", "Zur"], 1, "T01_pod", True))

# ---- pilot failures (fishpond pilot): one synthetic 4-seat game; seat 1 wins
from fishpond import pilot as _pl  # noqa: E402
with _tf2.TemporaryDirectory() as _d3:
    _run = os.path.join(_d3, "T01_pod"); os.makedirs(os.path.join(_run, "logs"))
    open(os.path.join(_run, "meta.json"), "w").write(_js.dumps({"commander": "Klauth, Unrivaled Ancient"}))
    _cmds = {1: "Klauth, Unrivaled Ancient", 2: "Zur the Enchanter", 3: "Niv-Mizzet, Parun", 4: "Yusri, Fortune's Flame"}
    _nm = {1: "Ai(1)-Klauth", 2: "Ai(2)-Zur", 3: "Ai(3)-NivMizzet", 4: "Ai(4)-Yusri"}
    _order = [1, 2, 3, 4, 1, 2, 3, 4, 1, 4, 1, 4, 1, 4, 1, 4, 1, 4, 1, 4]       # Zur decks on its turn 6, Niv dies on turn 9
    _log = []
    for _t, _s in enumerate(_order, 1):
        _log.append(f"Turn: Turn {_t} ({_nm[_s]})")
        if _t == 9: _log.append("Life: Life: Ai(3)-NivMizzet 5 > -2")
        if _t == 20: _log.append("Life: Life: Ai(4)-Yusri 1 > 0")
    _brd1 = lambda t, casts: "#FP-BOARD " + _js.dumps({"t": t, "seats": {"1": {"out": False, "cmd": [{"n": _cmds[1], "zone": "Command", "casts": casts}]}}})
    _log = [
        # first cast affordable and left out on turn 1 (counted: no board line before it, the commander first out on own turn 4)
        '#FP-PLAN {"t": 1, "seat": "Ai(1)-Klauth", "phase": "MAIN1", "budget": 7, "steps": [], "left_out": [{"card": "Klauth, Unrivaled Ancient", "cost": 7, "value": 1486}]}',
        # turn 5: affordable but already cast once: a recast, not counted
        _brd1(4, 1), _brd1(5, 1),
        '#FP-PLAN {"t": 5, "seat": "Ai(1)-Klauth", "phase": "MAIN1", "budget": 9, "steps": [], "left_out": [{"card": "Klauth, Unrivaled Ancient", "cost": 9, "value": 400}]}',
        # Niv holds removal against Klauth's board on turn 3, keeps a counter on turn 8, refuses a wipe on turn 7: dies on turn 9
        '#FP-REMOVAL {"t": 3, "seat": "Ai(3)-NivMizzet", "card": "Swords to Plowshares", "target": "Llanowar Elves", "owner": "Ai(1)-Klauth", "verdict": "hold"}',
        '#FP-WIPE {"t": 7, "seat": "Ai(3)-NivMizzet", "card": "Farewell", "self": 50, "opp": {"Ai(1)-Klauth": 300}, "verdict": "refuse: not enough"}',
        '#FP-COUNTER {"turn": 8, "seat": "Ai(3)-NivMizzet", "counter": "Counterspell", "spell": "Hellkite Tyrant", "caster": "Ai(1)-Klauth", "verdict": "save"}',
        # Yusri keeps a counter against Klauth, then kills itself: not "counter kept" (the killer isn't the caster)
        '#FP-COUNTER {"turn": 4, "seat": "Ai(4)-Yusri", "counter": "Swan Song", "spell": "Klauth, Unrivaled Ancient", "caster": "Ai(1)-Klauth", "verdict": "save"}',
        '#FP-MULL {"player": "Ai(3)-NivMizzet", "cards": 7, "lands": 2, "mulligan": false}',
        '#FP-MULL {"player": "Ai(4)-Yusri", "cards": 7, "lands": 1, "mulligan": true}',
        '#FP-MULL {"player": "Ai(4)-Yusri", "cards": 5, "lands": 2, "mulligan": false}',
    ] + _log + ['#FP-END {"id": 0, "stop": "natural"}', "Game Result: Game 0 ended in 1000 ms. Ai(1)-Klauth has won!"]
    open(os.path.join(_run, "logs", "worker_s1_0.log"), "w", encoding="utf-8").write(chr(10).join(_log) + chr(10))
    _reach = lambda s, first, turns: {"seat": str(s), "commander": _cmds[s], "kind": "reach", "line": "reach", "avail": [], "did": [], "won": s == 1,
                                      "cmd_first": first, "turns": turns}
    _rec = {"game": 0, "log_id": 0, "winner": 1, "loss": None, "pod": [{"seat": s, "deck": _cmds[s], "kind": "opponent"} for s in (2, 3, 4)],
            "deaths": [{"seat": 2, "why": "decked", "by": None}, {"seat": 3, "why": "life", "by": 1}, {"seat": 4, "why": "life", "by": 4}],
            "lines": [_reach(1, 4, 10), _reach(2, 1, 2), _reach(3, -1, 2), _reach(4, -1, 7),
                      {"seat": "1", "commander": _cmds[1], "kind": "closer", "line": "Hellkite swing", "avail": [6], "did": [], "won": True}],
            "held": [{"seat": "3", "card": "Rhystic Study", "from": 1, "turns": 3, "unspent": 1, "instant": False}],
            "seq": [{"seat": "2", "turn": 1, "mana": 1, "land": True}, {"seat": "2", "turn": 2, "mana": 2, "land": False}],
            "loops": [{"event": "stop", "player": "Ai(1)-Klauth", "turn": 9, "play": "Walking Ballista", "iterations": 30, "reason": "stalled"}]}
    open(os.path.join(_run, "games.jsonl"), "w").write(_js.dumps(_rec) + chr(10))
    _pa = _pl.tally([_d3])["(all)"]
    check("pilot: failures counted", {k: v for k, v in _pa["ev"].items() if v},
          {"cmd_waits": 1, "cmd_never": 2, "closer_miss": 1, "decked": 1, "self_kill": 1, "removal_held": 1, "counter_kept": 1,
           "wipe_refused": 1, "held_3": 1, "loops_short": 1})
    check("pilot: the wipe would have hit the killer; held streaks; seats", (_pa["n"]["wipe_hit"], _pa["n"]["held_all"], _pa["seats"]), (1, 1, 4))
    check("pilot: rates (no land T1-4, 5-card keep, 2-land seven)", [_pl.rate(_pa, n, s) for n, _, s in _pl.RATES], [50.0, 50.0, 50.0])
    check("pilot: an example names pod, game, seat and turn", _pa["ex"]["cmd_waits"], ["T01_pod g0 s1 t1 (own 1)"])
    check("pilot: report prints", _pl.report(_pl.tally([_d3]), _pl.tally([_d3]))[0].startswith("pilot failures, every seat: 4 seat-games"), True)

# the runner's pool (fishpond/runner.py Pool): JVMs sharing one queue of games, against a stand-in for ForgeRunner --queue
import subprocess as _sp, tempfile as _tf2
from fishpond import runner as _rn
with _tf2.TemporaryDirectory() as _pd:
    _fake = os.path.join(FIX, "fake_queue_jvm.py")
    _starts = []
    def _spawn():
        _starts.append(1)
        return _sp.Popen([sys.executable, _fake], stdin=_sp.PIPE, stdout=_sp.PIPE, stderr=_sp.STDOUT, text=True, encoding="utf-8", bufsize=1)
    _job = lambda i, what, run="a": {"id": i, "line": f"{i}\t{what}", "run_dir": os.path.join(_pd, run), "session": "s1"}
    def _ids(run):
        got = []
        for lf in sorted(os.listdir(os.path.join(_pd, run, "logs"))):
            if lf.startswith("worker_"):
                for b in lp.split_games(open(os.path.join(_pd, run, "logs", lf), encoding="utf-8").read()):
                    end = lp.harness_lines(b)[1]
                    if end: got.append((end["id"], sum(1 for l in b if l.startswith("Turn:"))))
        return sorted(got)
    # one slow game holds one JVM; the other JVM plays everything else (a fixed split would leave two games behind the slow one)
    _done = []
    _left = _rn.Pool(2, 0, quiet=True, spawn=_spawn).run([[_job(0, "slow")]] + [[_job(i, "ok")] for i in range(1, 6)], lambda j, ok: _done.append((j["id"], ok)))
    check("pool: every game finished once, each block its own game", (_ids("a"), _left, sorted(_done)), ([(i, 1) for i in range(6)], [], [(i, True) for i in range(6)]))
    _plans = {f: open(os.path.join(_pd, "a", "logs", f)).read().split() [0::2] for f in sorted(os.listdir(os.path.join(_pd, "a", "logs"))) if f.startswith("plan_")}
    check("pool: two JVMs, the plan files list what each played", (len(_starts), sorted(sum(_plans.values(), []))), (2, [str(i) for i in range(6)]))
    # a restart (timeout / out of memory) gets a fresh JVM; a JVM that dies mid-game: the game is played again, once
    _starts.clear()
    _left = _rn.Pool(1, 0, quiet=True, spawn=_spawn).run([[_job(0, "restart", "b")], [_job(1, "die", "b"), _job(2, "ok", "b")], [_job(3, "dead", "b")], [_job(4, "ok", "b")]])
    check("pool: restart and one retry; a game that kills its JVM twice is left for --resume", (_ids("b"), [j["id"] for j in _left], len(_starts)),
          ([(0, 1), (1, 1), (2, 1), (4, 1)], [3], 5))
    # games of two runs through one pool land in their own run folders (a study's pods)
    _rn.Pool(2, 0, quiet=True, spawn=_spawn).run([[_job(0, "ok", "c")], [_job(0, "ok", "d")], [_job(1, "ok", "c")]])
    check("pool: each run's games in its own logs", (_ids("c"), _ids("d")), ([(0, 1), (1, 1)], [(0, 1)]))
    # a JVM that won't start: its games are handed back, not lost silently
    _left = _rn.Pool(1, 0, quiet=True, spawn=lambda: _sp.Popen([sys.executable, "-c", "print('no java')"], stdin=_sp.PIPE, stdout=_sp.PIPE, text=True)).run([[_job(0, "ok", "e")], [_job(1, "ok", "e")]])
    check("pool: no JVM, games reported as left", sorted(j["id"] for j in _left), [0, 1])

# per-game state (harness ForgeRunner.GAME_STATE): every static map, set or reference a Forge patch adds is emptied before each
# game, or an earlier game's entry answers for the next game's player or card with the same id
import glob as _gl, re as _re2
_decl, _cur = {}, None
for _pf in sorted(_gl.glob(os.path.join(REPO, "fishpond", "forge_patches", "*.patch")), key=lambda f: int(_re2.match(r"\d+", os.path.basename(f)).group())):
    for _l in open(_pf, encoding="utf-8"):
        if _l.startswith("+++ b/"): _cur = _l[6:].strip().split("/java/")[-1][:-5].replace("/", ".")
        _m = _re2.match(r"^([+-])\s*(?:(?:public|private|protected)\s+)?static\s+(?:final\s+|volatile\s+)*([\w.]+(?:<.*>)?)\s+(\w+)\s*[=;]", _l)
        if not _m or not _re2.match(r"(java\.util\.)?(Map|Set|List|Collection)\b|java\.lang\.ref\.WeakReference|CardCollectionView", _m.group(2)): continue
        if _m.group(1) == "+": _decl[(_cur, _m.group(3))] = _m.group(2)
        else: _decl.pop((_cur, _m.group(3)), None)
_CONFIG = {("forge.ai.ability.DrawAi", "overridden"), ("forge.ai.ability.DrawAi", "pilotSeats")}   # read once from the JVM's switches
_src = open(os.path.join(REPO, "fishpond", "harness", "ForgeRunner.java"), encoding="utf-8").read()
_rows = _re2.search(r"GAME_STATE = \{(.*?)\n    \};", _src, _re2.S).group(1)
_reset = {(r[0], n) for r in (_re2.findall(r'"([^"]+)"', row) for row in _rows.splitlines()) if r for n in r[1:]}
check("per-game state: the patches' static containers were found", len(_decl) >= 20, True)
check("per-game state: every static container the patches add is reset before a game", sorted(set(_decl) - _CONFIG - _reset), [])

# swap tester's estimator (fishpond/swaptest.py): random half-mixes with planted effects on a skewed, capped, whole-turn
# outcome; the 95% intervals must cover the true effects about 95% of the time, the planted card must stand out, and null
# cards must rarely survive Holm. 300 x 600 games gave coverage 0.950 and 27/3900 null survivors (2026-11-17).
import random as _rnd
from fishpond import swaptest as _st
_pools = {"nonland": {"flex": [f"c{i}" for i in range(6)] + [f"a{i}" for i in range(6)], "slots": 6},
          "land": {"flex": ["Lc0", "Lc1", "La0", "La1", "La2"], "slots": 2}}
_true = {n: 0.0 for k in _pools for n in _pools[k]["flex"]}
_true.update(a0=-1.0, a1=-0.4, c2=0.5, La0=-0.6)
_truth = {}
for _k in _pools:
    _m = sum(_true[c] for c in _pools[_k]["flex"]) / len(_pools[_k]["flex"])
    _truth.update({c: _true[c] - _m for c in _pools[_k]["flex"]})
_g = _rnd.Random(7)
_cov = _tot = _fp = _nul = _found = 0
for _r in range(60):
    _rows, _ys = [], []
    for _i in range(400):
        _s = set(_g.sample(_pools["nonland"]["flex"], 6) + _g.sample(_pools["land"]["flex"], 2))
        _rows.append(_s)
        _ys.append(min(21, max(4, round(9 + sum(_true[c] for c in _s) + _g.gauss(0, 2.2) * (1.5 if _g.random() < 0.2 else 1)))))
    _f = _st.fit(_rows, _ys, _pools)
    _sv = _st.holm({c: _st._p(e / se) for c, (e, se) in _f.items()})
    _found += "a0" in _sv
    for c, (e, se) in _f.items():
        _tot += 1; _cov += abs(e - _truth[c]) <= 1.96 * se
        if abs(_truth[c]) < 0.2: _nul += 1; _fp += c in _sv
check("swaptest estimator: every flex card estimated", len(_f), 17)
check("swaptest estimator: 95% intervals cover the planted truth 92-98% of the time", 0.92 <= _cov / _tot <= 0.98, True)
check("swaptest estimator: the planted -1 turn card survives Holm in 80%+ of runs (88% at 400 games)", _found >= 48, True)
check("swaptest estimator: null cards survive Holm under 2% of the time", _fp / _nul < 0.02, True)
# the drawn-by-T4 estimator: each card in the deck half the time and drawn early in 12% of those games; planted effects
# apply only when drawn
_fl = [f"d{i}" for i in range(10)]
_dt = {n: 0.0 for n in _fl}; _dt.update(d0=1.0, d1=-0.8)
_g = _rnd.Random(11)
_cov = _tot = _found = 0
for _r in range(60):
    _rows, _ys = [], []
    for _i in range(600):
        _d = {n for n in _fl if _g.random() < 0.5 and _g.random() < 0.12}
        _rows.append(_d)
        _ys.append(4.3 + sum(_dt[n] for n in _d) + _g.gauss(0, 1.3))
    _f = _st.fit_drawn(_rows, _ys, _fl)
    _found += "d0" in _st.holm({c: _st._p(e / se) for c, (e, se) in _f.items()})
    for c, (e, se) in _f.items():
        _tot += 1; _cov += abs(e - _dt[c]) <= 1.96 * se
check("swaptest drawn estimator: 95% intervals cover the planted truth 92-98% of the time", 0.92 <= _cov / _tot <= 0.98, True)
check("swaptest drawn estimator: a +1 card drawn early in 6% of 600 games survives Holm in 80%+ of runs", _found >= 48, True)
check("swaptest holm: smallest p first, stops at the first failure", _st.holm({"x": 0.001, "y": 0.03, "z": 0.04}), {"x"})

# publish: a run goes to the deck's baseline artifact only at the standard settings against real decks
from fishpond import publish as _pb
def _pubrun(meta_over=None, kinds=("opponent",) * 3, build=None):
    d = _tf.mkdtemp()
    m = {"deck": "decks/Ians_Zur_Wizardcycling.txt", "complete": True, "hero_ai": "Default", "opp_ai": ["Default"] * 3,
         "sim": "hybrid", "opp_sim": "hybrid", "engine": "harness", "pilot": True, "pilot_seats": "all", "variants": [], "jvm": ""}
    m.update(meta_over or {})
    _js.dump(m, open(os.path.join(d, "meta.json"), "w"))
    pod = [{"seat": i + 2, "deck": "Heliod, Sun-Crowned" if k == "opponent" else "Isamaru", "kind": k} for i, k in enumerate(kinds)]
    with open(os.path.join(d, "games.jsonl"), "w") as fh:
        for res in ("win", "loss", "loss"):
            fh.write(_js.dumps({"result": res, "pod": pod, "build": build}) + "\n")
    return d
check("publish: standard run against real decks is the baseline", _pb.classify(_pubrun())[0], "baseline")
check("publish: --lab forces lab", _pb.classify(_pubrun(), True)[0], "lab")
check("publish: a variant run is lab", _pb.classify(_pubrun({"variants": ["Swap|Ponder=>Preordain"]}))[2], ["variants: Swap"])
check("publish: dummy seats are lab", _pb.classify(_pubrun(kinds=("opponent", "dummy", "dummy")))[2], ["dummy seats"])
check("publish: other lookahead, pilot off, JVM switches are lab",
      [_pb.classify(_pubrun(o))[0] for o in ({"sim": "full"}, {"pilot": False}, {"jvm": "-Dfishpond.turnPlan=false"})], ["lab"] * 3)
_row = _pb.summary(_pubrun(), "baseline", [])
check("publish: the run's row counts its record", (_row["games"], _row["builds"]["base"]), (3, {"won": 1, "lost": 2, "draw": 0}))
check("publish: the history marks a changed list", "list changed" in _pb.history_html(
    {"runs": [dict(_row, run="old", deck_sha="00000000")]}, "baseline", _row, None), True)
check("publish: wilson interval for 0 of 5", tuple(round(x, 2) for x in _pb._wilson(0, 5)), (0.0, 0.43))

for f in fails: print("FAIL", f)
print(f"units: {'all ' if not fails else ''}{count - len(fails)} of {count} passed" if fails else f"units: all {count} passed")
sys.exit(1 if fails else 0)
