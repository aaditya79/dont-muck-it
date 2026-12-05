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
const node = (id) => nodes[id] || (nodes[id] = { id, className: "", title: "", style: {}, kids: [], set: new Set(["hidden"]),
  classList: { toggle(c, on) { on ? nodes[id].set.add(c) : nodes[id].set.delete(c); } },
  replaceChildren(...k) { this.kids = k; }, append() {}, setAttribute() {} });
const $ = (id) => node(id);
const el = () => ({ style: {}, append() {}, setAttribute() {} });
const bb = (x) => x + " chips";
let mode = "hint", sid = "s1", turnBest = { meter: { win_pct: 41.3, need_pct: 30, ahead: true } }, replay = false, actionsDrawn = 0, idle = 0;
let view = { pot: 350, legal: { to_call: 150 }, seats: [{ stack: 9700 }] };
const setModeButtons = () => {}, setReads = () => {}, toast = (m) => { throw new Error(m); };
const renderActions = () => { actionsDrawn++; }, coachIdle = () => { idle++; }, myTurn = () => {}, askCoach = () => {};
const api = async () => ({ best: null, n: 3 });
const meterShown = () => !nodes.meter.set.has("hidden");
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

def test_the_price_row_says_what_a_call_costs():
    """Where the meter isn't shown (Review mode), the price of a call reads as a cost, not as a share you win."""
    page = PAGE.read_text()
    harness = r"""
const nodes = {};
const node = (id) => nodes[id] || (nodes[id] = { id, className: "", title: "", style: {}, kids: [], set: new Set(),
  classList: { toggle(c, on) { on ? nodes[id].set.add(c) : nodes[id].set.delete(c); } },
  replaceChildren(...k) { this.kids = k; }, append() {}, setAttribute() {} });
const $ = (id) => node(id);
const el = (tag, cls, text) => ({ tag, text, kids: [], style: {}, append(...k) { this.kids.push(...k); }, setAttribute() {} });
const bb = (x) => x / 100 + " BB";
let mode = "review", turnBest = null, replay = null;
let view = { pot: 350, legal: { to_call: 150 }, seats: [{ stack: 9700 }] };
""" + _function(page, "function renderMath(") + r"""
renderMath();
console.log(JSON.stringify(nodes.math.kids.map((d) => d.kids.map((x) => x.text))));"""
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    rows = json.loads(out.stdout.strip().splitlines()[-1])
    assert ["A call costs", "30% of the final pot"] in rows  # 1.5 BB into a final pot of 3.5 + 1.5 BB
    assert "share" not in json.dumps(rows).lower()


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
