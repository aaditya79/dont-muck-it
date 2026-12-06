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
  mode = "hint"; view = V.turn; turnBest = { meter: V.meter }; draw("my_turn");
  out.meter_on_turn = !$("meter").classList.contains("off");
  busy = true; turnBest = null; draw("move_in_flight");                        // you've acted; the server hasn't answered
  out.held = { inert: box.inert, hidden: getComputedStyle(box).visibility === "hidden", price: $("math").textContent };
  busy = false; view = { ...V.turn, legal: null, actor: 1 }; draw("bot_acting");
  view = V.over; draw("showdown");                                             // an all-in showdown, Deal next hand
  out.deal_button = !!box.querySelector(".next-hand");
  mode = "review"; view = V.turn; draw("review_turn");
  view = { ...V.turn, legal: null, actor: 2 }; draw("review_bot_acting");
  view = V.over; busy = false; render(); %s
  document.body.setAttribute("data-out", JSON.stringify(out));
}, 300));
</script>
</body>"""


def _measure(width: int, height: int, extra: str = "") -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        page = pathlib.Path(tmp) / "page.html"
        page.write_text(PAGE.read_text().replace("</body>", PROBE % (json.dumps(VIEWS), extra), 1))
        out = subprocess.run([CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={tmp}/profile",
                              f"--window-size={width},{height}", "--virtual-time-budget=5000", "--dump-dom", page.as_uri()],
                             capture_output=True, text=True, timeout=90)
    found = re.search(r'data-out="([^"]*)"', out.stdout)
    assert found, out.stderr[-2000:]
    return json.loads(html.unescape(found.group(1)))


@pytest.mark.skipif(CHROME is None, reason="needs Chrome or Chromium for real layout")
@pytest.mark.parametrize("width,height", [(1000, 760), (1280, 800), (1440, 900)])
def test_the_table_is_the_same_height_on_my_turn_and_off_it(width, height):
    r = _measure(width, height)
    sizes = {k: r[k] for k in ("my_turn", "move_in_flight", "bot_acting", "showdown", "review_turn", "review_bot_acting")}
    assert len(set(sizes.values())) == 1, sizes
    assert r["meter_on_turn"] and r["deal_button"]
    # off your turn the controls are still there, hidden and inert, and the stale "To call" is gone
    assert r["held"] == {"inert": True, "hidden": True, "price": ""}


@pytest.mark.skipif(CHROME is None, reason="needs Chrome or Chromium for real layout")
def test_a_deal_on_its_way_holds_only_the_stand_in_controls():
    """Dealing from a finished hand: the Deal button goes and hidden stand-ins hold the space (not both at once, which
    overflowed the row on phones and left an invisible Deal button behind)."""
    r = _measure(390, 844, extra='busy = true; render(); out.dealing = [...$("actions").children].map((e) => e.className);')
    assert r["dealing"] == ["act fold", "act call", "raise-box", "act raise"]
