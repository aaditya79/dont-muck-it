"""The page's coach waiting logic, run in node against the built page (skipped where node isn't installed).

The functions are taken from static/index.html as they ship, with a stub DOM and a coach request
that the test answers (or never answers) itself.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).parent.parent / "static" / "index.html"
node = shutil.which("node")


def _function(source: str, start: str) -> str:
    """The text of one top-level function or statement, from `start` to the closing brace at column 0."""
    i = source.index(start)
    return source[i:source.index("\n}\n", i) + 2]


def _run(script: str) -> dict:
    page = PAGE.read_text()
    code = "\n".join([
        re.search(r"const COACH_WAIT_MS = .*\n", page).group(0).replace("45000", "50"),  # 45 s, shortened for the test
        _function(page, "function askCoach("),
        _function(page, "async function showCoach("),
    ])
    harness = r"""
let sid = "s1", shownKey = null, explained = {}, waiting = new Set(), spoke = 0, answer = null, logs = 0;
const node = (cls, text) => ({ cls, text, replaceWith(x) { const k = coach.kids.indexOf(this); coach.kids[k] = x; } });
const coach = { kids: [], querySelector(sel) { return this.kids.find((k) => k.cls.split(" ").includes(sel.slice(1))) || null; },
                replaceChildren(...k) { this.kids = k; } };
const $ = (id) => coach;
const el = (tag, cls, text) => node(cls, text);
const fillWhy = () => { logs++; };
const claimsBlock = (c) => node("claims", c.claims.join(" "));
const coachSpoke = () => { spoke++; }, placeTip = () => {};
const coachNote = (text) => { coach.kids = [node("coach-msg quiet", text)]; };
const api = () => new Promise((resolve) => { answer = resolve; });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const panel = () => coach.kids.map((k) => k.cls + ": " + k.text);
""" + code + "\n(async () => {\n" + script + "\n})();"
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


pytestmark = pytest.mark.skipif(node is None, reason="node is not installed")


def test_the_page_waits_45_seconds_for_the_coach():
    assert "const COACH_WAIT_MS = 45000" in PAGE.read_text()


def test_a_slow_coach_ends_the_explaining_line_and_keeps_the_best_move():
    r = _run("""
      shownKey = "hint:3"; coach.kids = [node("pill", "Raise to 3 BB"), node("explaining", "The coach is explaining why…")];
      await showCoach(askCoach("hint", 3));                 // the coach never answers within the wait
      const timedOut = panel(), stillWaiting = waiting.has("hint:3");
      answer({ claims: ["Raising gains 1.2 BB."] }); await wait(5);   // it answers later
      console.log(JSON.stringify({ timedOut, stillWaiting, after: panel(), saved: !!explained["hint:3"], spoke }));
    """)
    assert r["timedOut"] == ["pill: Raise to 3 BB", "coach-msg quiet coach-busy: The coach is busy; the best move above still stands."]
    assert r["stillWaiting"]  # the hand log keeps waiting for it
    assert r["after"] == ["pill: Raise to 3 BB", "claims: Raising gains 1.2 BB."] and r["saved"] and r["spoke"] == 1


def test_a_late_answer_does_not_replace_a_newer_move():
    r = _run("""
      shownKey = "hint:3"; coach.kids = [node("pill", "Raise to 3 BB"), node("explaining", "…")];
      await showCoach(askCoach("hint", 3));
      shownKey = "hint:4"; coach.kids = [node("pill", "Fold"), node("explaining", "…")];   // the player moved on
      answer({ claims: ["Raising gains 1.2 BB."] }); await wait(5);
      console.log(JSON.stringify({ after: panel(), saved: !!explained["hint:3"] }));
    """)
    assert r["after"] == ["pill: Fold", "explaining: …"] and r["saved"]


def test_a_quick_answer_is_shown_and_the_timeout_does_nothing():
    r = _run("""
      shownKey = "review:2"; coach.kids = [node("grade", "Your move"), node("explaining", "…")];
      const pending = askCoach("review", 2); answer({ claims: ["Calling cost 0.4 BB."] });
      await showCoach(pending); await wait(80);              // past the wait: nothing changes
      console.log(JSON.stringify({ after: panel() }));
    """)
    assert r["after"] == ["grade: Your move", "claims: Calling cost 0.4 BB."]


def test_a_timeout_with_nothing_waiting_never_clears_the_panel():
    r = _run("""
      shownKey = "hint:5"; coach.kids = [node("pill", "Call")];
      await showCoach(askCoach("hint", 5));
      console.log(JSON.stringify({ after: panel() }));
    """)
    assert r["after"] == ["pill: Call"]


def test_a_dropped_run_ends_the_explaining_line_with_moved_on():
    r = _run("""
      shownKey = "hint:6"; coach.kids = [node("pill", "Fold"), node("explaining", "…")];
      const pending = askCoach("hint", 6); answer({ status: "skipped", headline: "No hint: you moved on.", claims: [] });
      await showCoach(pending);
      console.log(JSON.stringify({ after: panel() }));
    """)
    assert r["after"] == ["pill: Fold", "coach-msg quiet: No hint: you moved on."]


# ---- the win-chance meter is Hint-only ------------------------------------------------------

def _run_mode(script: str) -> dict:
    """switchMode and renderMath as they ship, with a stub DOM and a server that answers at once."""
    page = PAGE.read_text()
    code = "\n".join([_function(page, "async function switchMode("), _function(page, "function renderMath(")])
    harness = r"""
const nodes = {};
const node = (id) => nodes[id] || (nodes[id] = { id, className: "", title: "", style: {}, kids: [], set: new Set(["off"]),
  classList: { toggle(c, on) { on ? nodes[id].set.add(c) : nodes[id].set.delete(c); } },
  replaceChildren(...k) { this.kids = k; }, append() {}, setAttribute() {} });
const $ = (id) => node(id);
const el = () => ({ style: {}, append() {}, setAttribute() {} });
const bb = (x) => x + " chips";
let mode = "hint", sid = "s1", turnBest = { meter: { win_pct: 41.3, need_pct: 30, ahead: true } }, replay = false, actionsDrawn = 0, idle = 0;
let view = { pot: 350, legal: { to_call: 150 }, seats: [{ stack: 9700 }] };
let pricePct = null, busy = false; const setModeButtons = () => {}, setReads = () => {}, toast = (m) => { throw new Error(m); };
const renderActions = () => { actionsDrawn++; }, coachIdle = () => { idle++; }, myTurn = () => {}, askCoach = () => {};
const api = async () => ({ best: null, n: 3 });
const meterShown = () => !nodes.meter.set.has("off");
""" + code + "\n(async () => {\n" + script + "\n})();"
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_switching_to_review_hides_the_meter_and_the_glow_at_once():
    r = _run_mode("""
renderMath(); const before = meterShown();
const pending = switchMode("review");
const atOnce = meterShown();  // before the server has answered
await pending;
console.log(JSON.stringify({ before, atOnce, after: meterShown(), best: turnBest, actionsDrawn, idle }));""")
    assert r == {"before": True, "atOnce": False, "after": False, "best": None, "actionsDrawn": 1, "idle": 1}


def test_the_meter_never_shows_in_review_even_with_a_best_move_on_hand():
    r = _run_mode("""
mode = "review"; renderMath();
console.log(JSON.stringify({ shown: meterShown() }));""")
    assert r == {"shown": False}


# ---- the price row and the arrow keys --------------------------------------------------------

def test_no_price_row_disagrees_with_the_coachs_pot_odds():
    """The coach's price (pot_odds_pct) comes only with the Hint-mode meter. Without it there is no second price worked
    out a simpler way (it said 38% where the coach said 23%): just what a call costs in BB and your stack."""
    page = PAGE.read_text()
    harness = r"""
const nodes = {};
const node = (id) => nodes[id] || (nodes[id] = { id, className: "", title: "", style: {}, kids: [], set: new Set(),
  classList: { toggle(c, on) { on ? nodes[id].set.add(c) : nodes[id].set.delete(c); } },
  replaceChildren(...k) { this.kids = k; }, append() {}, setAttribute() {} });
const $ = (id) => node(id);
const el = (tag, cls, text) => ({ tag, text, kids: [], style: {}, append(...k) { this.kids.push(...k); }, setAttribute() {} });
const bb = (x) => x / 100 + " BB";
let mode = "review", turnBest = null, replay = null, pricePct = null, busy = false;
let view = { pot: 350, legal: { to_call: 150 }, seats: [{ stack: 9700 }] };
""" + _function(page, "function renderMath(") + r"""
const rows = () => { renderMath(); return nodes.math.kids.map((d) => d.kids.map((x) => x.text)); };
const out = [rows()];
pricePct = 23.1; out.push(rows());                         // Review mode, with the coach's price sent
mode = "hint"; out.push(rows());                           // Hint mode: the meter has it, not this list
mode = "review"; view.legal.to_call = 0; out.push(rows());  // nothing to call: no price
console.log(JSON.stringify(out));"""
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    plain, review, hint, free = json.loads(out.stdout.strip().splitlines()[-1])
    assert plain == hint == [["To call", "1.5 BB"], ["Your stack", "97 BB"]]
    assert review == [["To call", "1.5 BB"], ["Need", "23.1% to call"], ["Your stack", "97 BB"]]
    assert free == [["To call", "nothing"], ["Your stack", "97 BB"]]


def test_arrow_keys_step_the_replay_and_leave_the_side_panel_tabs_alone():
    page = PAGE.read_text()
    start = page.rindex('document.querySelectorAll(".tabs button").forEach(', 0,
                       page.index("b.onclick = () => showTab(b.dataset.tab);"))  # the loop that wires the tabs
    tabs = page[start:page.index("\n});\n", start) + 5]
    harness = r"""
const shown = [];
const buttons = ["coach", "ask", "log"].map((tab) => ({ dataset: { tab }, focus() {} }));
const document = { querySelectorAll: () => buttons };
const showTab = (t) => shown.push(t);
let replay = { number: 3 };
""" + tabs + r"""
buttons[0].onkeydown({ key: "ArrowRight" });   // a replay is open: the tab stays
const during = [...shown];
replay = null;
buttons[0].onkeydown({ key: "ArrowRight" });   // no replay: arrow keys move between tabs as before
console.log(JSON.stringify({ during, after: shown }));"""
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"during": [], "after": ["ask"]}


def test_setup_clicks_before_the_bot_styles_load_cannot_throw():
    """A fast click on + or Hide their styles, before /api/styles has answered: the controls start disabled, and the
    handlers do nothing until the styles are there (they used to throw on STYLES[NaN].key)."""
    page = PAGE.read_text()
    for control in ('id="fewer"', 'id="more"', 'id="mystery"'):
        tag = page[page.rindex("<", 0, page.index(control)):page.index(">", page.index(control))]
        assert " disabled" in tag, tag
    start = page.index('$("fewer").onclick = ')
    handlers = page[start:page.index('$("mystery").onchange = renderOpponents;', start) + 41]
    harness = r"""
const nodes = {};
const $ = (id) => nodes[id] || (nodes[id] = { id, checked: false, disabled: true, textContent: "", children: [],
  querySelectorAll: () => [], replaceChildren() {}, append() {}, addEventListener() {} });
const matchMedia = () => ({ matches: false, addEventListener() {} });
let STYLES = [], seatCount = 1;
""" + _function(page, "function renderOpponents(") + "\n" + handlers + r"""
$("more").onclick(); $("mystery").checked = true; $("mystery").onchange(); $("fewer").onclick();
console.log(JSON.stringify({ ok: true, seatCount }));"""
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"ok": True, "seatCount": 1}


def _run_inbox(script: str) -> dict:
    """lookForFilm as it ships, with a fake clock and an inbox endpoint the test fills."""
    page = PAGE.read_text()
    code = re.search(r"const INBOX_LOOKS = .*\n", page).group(0) + _function(page, "function lookForFilm(")
    harness = r"""
let sid = "s1", notes = [], shown = [], looks = [], timers = [], now = 0;
const setTimeout = (f, ms) => { timers.push({ at: now + ms, f }); return timers.length; };
const clearTimeout = () => {};
const api = async (path) => { looks.push([now, path]); return notes; };
const setInbox = (n) => shown.push(n);
async function tick(ms) {  // run every timer due within the next ms, in order
  const end = now + ms;
  for (;;) {
    timers.sort((a, b) => a.at - b.at);
    const t = timers[0];
    if (!t || t.at > end) break;
    timers.shift(); now = t.at; await t.f();
  }
  now = end;
}
""" + code + "\n(async () => {\n" + script + "\n})();"
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_inbox_is_looked_at_40_and_90_seconds_after_a_film_study_is_announced():
    r = _run_inbox("""
lookForFilm("s1", 0);
await tick(39000); const early = looks.length;
await tick(2000);                                   // 41 s: the first look finds nothing yet
notes = [{ id: "n1" }];
await tick(60000);                                  // 101 s: the second look finds the study
await tick(600000);                                 // and then no more looks
console.log(JSON.stringify({ early, looks, shown }));""")
    assert r == {"early": 0, "looks": [[40000, "/api/table/s1/inbox"], [90000, "/api/table/s1/inbox"]], "shown": [0, 1]}


def test_a_study_found_at_40_seconds_ends_the_looking_and_another_table_stops_it():
    r = _run_inbox("""
notes = [{ id: "n1" }]; lookForFilm("s1", 0);
await tick(600000); const found = { looks: looks.length, shown: [...shown] };
looks = []; notes = []; lookForFilm("s1", 0); sid = "s2";   // the player moved to another table
await tick(600000);
console.log(JSON.stringify({ found, after: looks.length }));""")
    assert r == {"found": {"looks": 1, "shown": [1]}, "after": 0}


def _node(code: str) -> dict:
    out = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _line(page: str, start: str) -> str:
    i = page.index(start)
    return page[i:page.index("\n", i) + 1]


def test_r_raises_at_the_size_shown_unless_a_question_is_being_typed():
    page = PAGE.read_text()
    start = page.index('document.addEventListener("keydown", (e) => {\n  if (e.metaKey')
    handler = page[start:page.index("\n});\n", start) + 4]
    r = _node(r"""
let handler, clicked = [], typingNow = false, replay = null, offTurn = false;
const document = { addEventListener: (k, f) => (handler = f), querySelector: (sel) => (sel === "dialog[open]" ? null
  : { disabled: false, click: () => clicked.push(sel), matches: () => false, closest: (c) => (c === ".off" && offTurn ? {} : null) }),
  activeElement: null };
const $ = () => ({ classList: { contains: () => false } });
const typing = () => typingNow;
""" + handler + r"""
const key = (k) => handler({ key: k, preventDefault() {}, target: {} });
key("r"); key("R"); typingNow = true; key("r");
typingNow = false; offTurn = true; key("f"); key("c"); key("r");  // off your turn the controls are held, hidden: nothing
console.log(JSON.stringify({ clicked }));""")
    assert r == {"clicked": [".act.raise", ".act.raise"]}


def test_an_all_in_runout_shows_the_board_street_by_street_before_the_result():
    """The server sends the last call, the whole board and the result as one step. The page plays the call, then the
    flop, turn and river, and only then the result and the final stacks."""
    page = PAGE.read_text()
    r = _node(_function(page, "function runout(") + r"""
const seat = (seat, stack, bet, cards) => ({ seat, stack, bet, cards, folded: false });
const prev = { board: [], pot: 10300, result: null, seats: [seat(0, 0, 10000, ["5c", "4c"]), seat(1, 9700, 300, null)] };
const end = { board: ["Tc", "2h", "Qc", "Ks", "3d"], pot: 0, result: { showdown: true, winners: [1] },
  seats: [seat(0, 0, 0, ["5c", "4c"]), { ...seat(1, 20000, 0, ["Js", "Qs"]), made: { label: "a pair" } }] };
const stages = runout(prev, { event: { action: "call", seat: 1, amount: 9700 }, view: end });
const fold = runout(prev, { event: { action: "fold", seat: 1 }, view: { ...end, result: { showdown: false } } });
console.log(JSON.stringify({ boards: stages.map((v) => v.board.length), results: stages.map((v) => v.result),
  stacks: stages[0].seats.map((s) => s.stack), pots: stages.map((v) => v.pot), shown: stages[0].seats[1].cards,
  made: stages.some((v) => v.seats.some((s) => s.made)), fold }));""")
    assert r == {"boards": [0, 3, 4, 5], "results": [None] * 4, "stacks": [0, 0], "pots": [20000] * 4,
                 "shown": ["Js", "Qs"], "made": False, "fold": None}


def test_share_falls_back_to_copying_when_the_browser_cannot_share():
    page = PAGE.read_text()
    r = _node(_function(page, "async function shareOrCopy(") + r"""
let toasts = [], copied = [];
const toast = (m) => toasts.push(m);
class ClipboardItem { constructor(x) { this.x = x; } }
const location = { origin: "https://site", pathname: "/" };
const navigator = { clipboard: { write: async () => copied.push("image"), writeText: async (t) => copied.push(t) } };
(async () => {
  await shareOrCopy({}, {});                                                  // desktop Chrome: no file share
  navigator.canShare = () => true; navigator.share = async () => { throw Object.assign(new Error("x"), { name: "NotAllowedError" }); };
  await shareOrCopy({}, {});                                                  // a share that fails
  navigator.share = async () => { throw Object.assign(new Error("x"), { name: "AbortError" }); };
  await shareOrCopy({}, {});                                                  // the player closed the share sheet
  navigator.canShare = () => false; navigator.clipboard.write = async () => { throw new Error("no images"); };
  await shareOrCopy({}, {});                                                  // no image clipboard: the link
  console.log(JSON.stringify({ toasts, copied }));
})();""")
    assert r == {"toasts": ["Copied the image.", "Copied the image.", "Copied the link."], "copied": ["image", "image", "https://site/"]}


def test_the_hand_log_header_shows_the_same_digits_as_its_text():
    page = PAGE.read_text()
    r = _node(_line(page, "const signedBB = ") + r"""
console.log(JSON.stringify([200.5, -1, 1.16, 0, -150.25, 3.1].map(signedBB)));""")
    assert r == ["+200.5 BB", "−1 BB", "+1.16 BB", "0 BB", "−150.25 BB", "+3.1 BB"]


def test_the_winners_chips_stop_short_of_the_seat_plate():
    page = PAGE.read_text()
    r = _node(_line(page, "const middle = ") + _function(page, "function shortOf(") + r"""
const plate = { left: 100, right: 260, top: 400, bottom: 460, width: 160, height: 60 };
const ends = [{ x: 180, y: 100 }, { x: 600, y: 300 }, { x: 10, y: 430 }].map((from) => shortOf(plate, from));
const gap = (p) => Math.hypot(Math.max(plate.left - p.x, 0, p.x - plate.right), Math.max(plate.top - p.y, 0, p.y - plate.bottom));
console.log(JSON.stringify(ends.map((p) => Math.round(gap(p)))));""")
    assert all(g >= 17 for g in r), r  # 18 px out from the plate's edge, on the way in from the pot


_SETUP_DOM = r"""
class N {
  constructor(tag, cls = "", text = "") { Object.assign(this, { tag, className: cls, textContent: text, children: [], style: {}, attrs: {}, value: "", hidden: false }); }
  append(...c) { c.forEach((x) => (x.parent = this)); this.children.push(...c); }
  replaceChildren(...c) { this.children = []; this.append(...c); }
  remove() { this.parent.children = this.parent.children.filter((x) => x !== this); }
  setAttribute(k, v) { this.attrs[k] = v; }
  add(o) { (this.options = this.options || []).push(o); }
  querySelectorAll(sel) { const all = [], walk = (n) => n.children.forEach((c) => { if (sel === "select" ? c.tag === "select" : c.className.split(" ").includes(sel.slice(1))) all.push(c); walk(c); }); walk(this); return all; }
  get text() { return [this.textContent, ...this.children.map((c) => c.text)].join(" "); }
}
class Option { constructor(text, value) { this.text = text; this.value = value; } }
const nodes = {}, $ = (id) => nodes[id] || (nodes[id] = new N("div"));
const document = { createElement: (t) => new N(t) };
const el = (t, c, x) => new N(t, c, x), avatar = () => new N("i", "avatar");
const seatSpot = () => ({ x: 0, y: 0 }), matchMedia = () => ({ matches: false });
let STYLES = [{ key: "station", label: "Calling Station", name: "Station Sam", blurb: "Calls almost everything." },
              { key: "tight", label: "Tight", name: "Nit Nick", blurb: "Plays few hands." }], seatCount = 3;
"""


def test_setup_numbers_a_second_bot_in_order_and_a_mystery_row_gives_no_style_away():
    page = PAGE.read_text()
    r = _node(_SETUP_DOM + _function(page, "function renderOpponents(") + r"""
renderOpponents();
const rows = () => $("opponents").children;
const names = rows().map((c) => c.children.find((x) => x.className === "who").textContent);
$("mystery").checked = true; renderOpponents();
const hidden = rows().map((c) => ({ who: c.children.find((x) => x.className === "who").textContent,
  pickerHidden: c.children.find((x) => x.tag === "select").hidden, text: c.children.find((x) => x.className === "opp-blurb").textContent }));
const preview = $("mini").children.map((s) => s.text).join(" ");
console.log(JSON.stringify({ names, hidden, leaks: /calling|station|tight|calls|few hands/i.test(hidden.map((h) => h.text).join(" ") + preview) }));""")
    assert r["names"] == ["Station Sam", "Nit Nick", "Station Sam 2"]
    assert r["hidden"] == [{"who": f"Seat {n}", "pickerHidden": True, "text": "Style hidden"} for n in (2, 3, 4)]
    assert r["leaks"] is False


def test_a_scout_answer_adds_the_scouts_read_labeled_as_a_judgment_once_it_exists():
    page = PAGE.read_text()
    out = _node(r"""
const el = (tag, cls, text) => ({ cls, text });
let reads = { 2: { seat: 2, style: "Loose", reason: "x" } };
const view = { seats: [{ seat: 0, name: "You" }, { seat: 1, name: "Seat 1" }, { seat: 2, name: "Seat 2" }] };
""" + _function(page, "function scoutRead(") + r"""
const run = (q) => { const kids = []; scoutRead(q, { append: (k) => kids.push(k) }); return kids.map((k) => [k.cls, k.text]); };
console.log(JSON.stringify({ read: run("Scout Seat 2: how has it played so far?"), none: run("Scout Seat 1: how has it played so far?"),
  other: run("Which street costs me the most?") }));""")
    assert out["read"] == [["scout-read", "The Scout's read: Seat 2 looks most like Loose. "
                                          "That's a judgment from its moves, not a checked claim."]]
    assert out["none"] == [] and out["other"] == []


def test_a_short_action_label_keeps_one_decimal_and_drops_the_unit():
    page = PAGE.read_text()
    out = _node(_line(page, "const shortLabel = ") + r"""
console.log(JSON.stringify([shortLabel("Call 30.12\u00a0BB"), shortLabel("Raise 60.24\u00a0BB"), shortLabel("Raise 100\u00a0BB"), shortLabel("Check")]));""")
    assert out == ["Call 30.1", "Raise 60.2", "Raise 100", "Check"]
