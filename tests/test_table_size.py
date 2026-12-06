"""The table keeps its size whoever's turn it is. Real layout, so this runs the built page in headless Chrome.

The table is sized by the height left above the dock (actions, meter, price line). If the dock grew and shrank with
your turn, the felt jumped every time you acted. Fixture views (tests/fixtures/dock_views.json) are a real turn and a
real hand end (an all-in showdown) from the app.
"""
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

import pytest

PAGE = pathlib.Path(__file__).parent.parent / "static" / "index.html"
VIEWS = json.loads((pathlib.Path(__file__).parent / "fixtures" / "dock_views.json").read_text())
CHROME = next((p for p in (os.environ.get("CHROME"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                           shutil.which("google-chrome"), shutil.which("chromium")) if p and os.path.exists(p)), None)

# Runs after the page's own script, in the same global scope: draws each state with the page's real functions and
# measures the table each time.
PROBE = r"""<script>
addEventListener("load", () => setTimeout(() => {
  const V = %s, H = () => Math.round(document.getElementById("table-wrap").getBoundingClientRect().height * 10) / 10;
  const box = $("actions"), out = {};
  $("setup").classList.add("hidden"); $("game").classList.remove("hidden");
  const draw = (name) => { render(); renderMath(); out[name] = H(); };
  localStorage.clear(); showBBTip();                                          // a brand-new player
  mode = "hint"; view = V.turn; turnBest = { meter: V.meter }; draw("my_turn");
  localStorage.setItem("dmi_tip", "3"); showBBTip(); draw("bb_note_up");      // the three pointers seen: the BB note shows
  out.bb_note = { shown: !$("bbtip").classList.contains("hidden"), in_coach_tab: $("tab-coach").contains($("bbtip")) };
  localStorage.setItem("dmi_bb_tip", "1"); showBBTip(); draw("bb_note_gone");  // the first move made
  out.meter_on_turn = !$("meter").classList.contains("off");
  busy = true; turnBest = null; draw("move_in_flight");                        // you've acted; the server hasn't answered
  out.held = { inert: box.inert, hidden: getComputedStyle(box).visibility === "hidden", price: $("math").textContent };
  busy = false; view = { ...V.turn, legal: null, actor: 1 }; draw("bot_acting");
  view = V.over; draw("showdown");                                             // an all-in showdown, Deal next hand
  out.deal_button = !!box.querySelector(".next-hand");
  mode = "review"; view = V.turn; draw("review_turn");
  view = { ...V.turn, legal: null, actor: 2 }; draw("review_bot_acting");
  view = V.over; busy = false; render(); %s
  out.viewport = innerWidth;
  parent.document.body.setAttribute("data-out", JSON.stringify(out));  // the page runs in a frame of the exact size
}, 300));
</script>
</body>"""


def _measure(width: int, height: int, extra: str = "") -> dict:
    # Headless Chrome won't make a window narrower than about 500 px, so the page runs in an iframe of the exact size
    # (its media queries and innerWidth are the frame's).
    with tempfile.TemporaryDirectory() as tmp:
        page, frame = pathlib.Path(tmp) / "page.html", pathlib.Path(tmp) / "frame.html"
        page.write_text(PAGE.read_text().replace("</body>", PROBE % (json.dumps(VIEWS), extra), 1))
        frame.write_text(f'<!doctype html><body style="margin:0"><iframe src="page.html" width="{width}" height="{height}" '
                         'style="border:0;display:block"></iframe></body>')
        out = subprocess.run([CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={tmp}/profile",
                              "--allow-file-access-from-files", f"--window-size={max(width, 800)},{height + 100}",
                              "--virtual-time-budget=5000", "--dump-dom", frame.as_uri()],
                             capture_output=True, text=True, timeout=90)
    found = re.search(r'data-out="([^"]*)"', out.stdout)
    assert found, out.stderr[-2000:]
    r = json.loads(html.unescape(found.group(1)))
    assert r["viewport"] == width, r["viewport"]
    return r


@pytest.mark.skipif(CHROME is None, reason="needs Chrome or Chromium for real layout")
@pytest.mark.parametrize("width,height", [(1000, 760), (1280, 800), (1440, 900)])
def test_the_table_is_the_same_height_on_my_turn_and_off_it(width, height):
    r = _measure(width, height)
    sizes = {k: r[k] for k in ("my_turn", "bb_note_up", "bb_note_gone", "move_in_flight", "bot_acting", "showdown",
                               "review_turn", "review_bot_acting")}
    assert len(set(sizes.values())) == 1, sizes
    assert r["meter_on_turn"] and r["deal_button"]
    assert r["bb_note"] == {"shown": True, "in_coach_tab": True}  # a fresh profile: the note shows, off the table
    # off your turn the controls are still there, hidden and inert, and the stale "To call" is gone
    assert r["held"] == {"inert": True, "hidden": True, "price": ""}


@pytest.mark.skipif(CHROME is None, reason="needs Chrome or Chromium for real layout")
def test_a_deal_on_its_way_holds_only_the_stand_in_controls():
    """Dealing from a finished hand: the Deal button goes and hidden stand-ins hold the space (not both at once, which
    overflowed the row on phones and left an invisible Deal button behind)."""
    r = _measure(390, 844, extra='busy = true; render(); out.dealing = [...$("actions").children].map((e) => e.className);')
    assert r["dealing"] == ["act fold", "act call", "raise-box", "act raise"]


# A long amount in every button: 30.12 BB to call, a raise to 60.24 BB, then the slider at all in (99.88 BB).
FIT = r"""
const long = { ...V.turn, legal: { can_fold: true, can_check: false, to_call: 3012, can_raise: true, min_raise_to: 6024, max_raise_to: 9988 },
  seats: V.turn.seats.map((s, i) => (i ? { ...s, bet: 3012 } : { ...s, stack: 9988 })) };
const inner = (b) => { const cs = getComputedStyle(b), r = b.getBoundingClientRect(); return [r.left + parseFloat(cs.paddingLeft) - 1, r.right - parseFloat(cs.paddingRight) + 1]; };
const fits = () => [...document.querySelectorAll("#actions .act")].map((b) => {
  const t = b.querySelector("span") || b.firstChild, range = document.createRange(); range.selectNodeContents(t);
  const w = range.getBoundingClientRect(), [l, r] = inner(b);  // the label's own box, against the button's inside
  return [t.textContent, w.left >= l && w.right <= r];
});
mode = "hint"; view = long; turnBest = null; render(); renderMath(); out.fit = fits();
const s = document.querySelector(".raise-box input"); s.value = s.max; s.dispatchEvent(new Event("input")); out.fit_all_in = fits();
"""


@pytest.mark.skipif(CHROME is None, reason="needs Chrome or Chromium for real layout")
@pytest.mark.parametrize("width,height", [(360, 800), (390, 844), (1000, 760), (1280, 800)])
def test_every_action_label_fits_inside_its_button(width, height):
    r = _measure(width, height, extra=FIT)
    for label, fits in r["fit"] + r["fit_all_in"]:
        assert fits, (width, label)
    if width < 400:  # still says what it does, with the amount
        assert any(label.startswith("Call 30.1") for label, _ in r["fit"])
