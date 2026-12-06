"""Server checks: the coach starts in the background, never blocks a move, and no model is called."""

import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

import app as server
import coach
from poker.spot import Spot


@pytest.fixture
def client():
    with TestClient(server.app) as c:  # one event loop for the whole test, so background tasks live on
        yield c


def sit_down(client, mode, bots=("station",)) -> tuple[str, dict]:
    """Start a table and deal until it's our turn."""
    sid = client.post("/api/table", json={"bots": list(bots), "mode": mode}).json()["session_id"]
    while True:
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        if data["view"]["legal"]:
            return sid, data
        assert data["view"]["street"] == "over"


def wait_for(condition, seconds=2.0):
    deadline = time.time() + seconds
    while not condition():
        assert time.time() < deadline, "timed out"
        time.sleep(0.01)


class _Run(dict):
    """One run of the slow coach. Setting run["release"] = True lets it answer: it sets an asyncio.Event on the
    app's event loop (the test runs in another thread), so the coach wakes exactly then, without polling."""

    def __init__(self, loop, **fields):
        super().__init__(**fields)
        self.loop, self.go = loop, asyncio.Event()

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        if key == "release" and value:
            self.loop.call_soon_threadsafe(self.go.set)


class _Runs(list):
    """Every run the slow coach started, and a way to wait for the nth one to start without polling."""

    def __init__(self):
        super().__init__()
        self.changed = threading.Condition()

    def started(self, n: int = 1, seconds: float = 60.0) -> "_Run":
        with self.changed:
            assert self.changed.wait_for(lambda: len(self) >= n, timeout=seconds), "the coach never started"
        return self[n - 1]


@pytest.fixture
def slow_coach(monkeypatch):
    """A coach that waits until told to answer, and records every run that was started."""
    runs = _Runs()

    async def advise(sp: Spot, mode: str = "hint", make_model=None, session_id=None, visitor=None, ticket=None):
        run = _Run(asyncio.get_running_loop(), mode=mode, hand=sp.info.hand, street=sp.info.street, state="running")
        with runs.changed:
            runs.append(run)
            runs.changed.notify_all()
        try:
            await run.go.wait()
        except asyncio.CancelledError:
            run["state"] = "cancelled"
            raise
        run["state"] = "done"
        monkeypatch.setenv("COACH", "off")  # answer with the template, without any model
        return await real_advise(sp, mode)

    real_advise = coach.advise
    monkeypatch.setattr(coach, "advise", advise)
    return runs


def test_the_hint_starts_as_soon_as_it_is_our_turn(client, slow_coach):
    sid, data = sit_down(client, "hint")
    # The deal has already returned (the page is showing bot moves) and the coach is running.
    assert data["coach_pending"] == ["hint"]
    wait_for(lambda: slow_coach and slow_coach[-1]["state"] == "running")
    assert slow_coach[-1]["mode"] == "hint" and slow_coach[-1]["hand"] == data["view"]["hand"]
    slow_coach[-1]["release"] = True
    hint = client.get(f"/api/table/{sid}/coach/hint").json()
    assert hint["kind"] == "hint" and hint["hand"] == data["view"]["hand"]
    assert "assuming no more betting" in hint["headline"]
    assert hint["move"] in ("fold", "check", "call", "raise") and len(hint["claims"]) == 2
    assert set(hint["claims"][0]) == {"text", "value", "table", "column", "row_id"}
    # A second read returns the same finished answer; it doesn't start another run.
    assert client.get(f"/api/table/{sid}/coach/hint").json() == hint and len(slow_coach) == 1


def test_a_hint_that_arrives_after_the_move_is_kept_with_that_move(client, slow_coach):
    sid, data = sit_down(client, "hint")
    assert data["n"] == 0 and data["coach_pending"] == ["hint"]
    hand = data["view"]["hand"]  # usually 1, but 2 when everyone folded to us in hand 1 (the bots' play varies)
    first = slow_coach.started(1)  # waits on a condition, not a clock
    after = client.post(f"/api/table/{sid}/act", json={"action": "call"}).json()  # doesn't wait for the coach
    assert after["graded"]["hero_move"] in ("call", "check") and after["n"] == 1
    assert first["state"] == "running"                       # not cancelled: it belongs to move 0
    assert after["coach_pending"] == (["hint"] if after["view"]["legal"] else [])  # only a hint for the new spot
    first["release"] = True
    hint = client.get(f"/api/table/{sid}/coach/hint", params={"n": 0}).json()
    assert hint["kind"] == "hint" and hint["hand"] == hand and first["state"] == "done"
    assert client.get(f"/api/table/{sid}/coach/hint", params={"n": 0}).json() == hint   # kept
    assert client.get(f"/api/table/{sid}/coach/hint", params={"n": 7}).status_code == 404

    # The hand log has the move, numbered, so the page can put the explanation under it.
    for run in slow_coach:
        run["release"] = True
    state = client.get(f"/api/table/{sid}").json()
    entry, = [h for h in state["log"] if h["hand"] == hand]
    mine = [st for st in entry["steps"] if st["event"]["seat"] == 0]
    assert mine[0]["n"] == 0 and mine[0]["graded"] == after["graded"]
    assert len(entry["cards"]) == 2
    assert state["explained"]["hint:0"] == hint


def test_review_mode_grades_in_code_and_reviews_in_the_background(client, slow_coach):
    sid, data = sit_down(client, "review")
    assert data["coach_pending"] == [] and slow_coach == []            # no hint in Review mode
    assert client.get(f"/api/table/{sid}/coach/hint").status_code == 404
    after = client.post(f"/api/table/{sid}/act", json={"action": "fold"}).json()
    graded = after["graded"]
    assert set(graded) == {"hand", "street", "position", "hero_class", "hero_move", "best_move", "bb_lost"}
    assert graded["bb_lost"] >= 0 and after["coach_pending"] == ["review"]
    wait_for(lambda: slow_coach and slow_coach[-1]["state"] == "running")
    assert slow_coach[-1]["mode"] == "review" and slow_coach[-1]["hand"] == graded["hand"]
    slow_coach[-1]["release"] = True
    review = client.get(f"/api/table/{sid}/coach/review").json()
    assert review["kind"] == "review" and review["hand"] == graded["hand"]
    if graded["bb_lost"] > 0.1:
        assert review["headline"].startswith(f"You chose {graded['hero_move']}.")
        assert f"Your move was {graded['bb_lost']:g} BB worse in expected value." in review["headline"]
    else:
        assert review["headline"].startswith("Good move")
    turns = client.get(f"/api/table/{sid}/turns").json()
    assert [t["mode"] for t in turns] == ["review"] and turns[0]["template"]


def test_switching_modes_starts_and_stops_the_hint(client, slow_coach):
    sid, _ = sit_down(client, "review")
    assert client.post(f"/api/table/{sid}/mode", json={"mode": "hint"}).json()["coach_pending"] == ["hint"]
    wait_for(lambda: slow_coach and slow_coach[-1]["state"] == "running")
    assert client.post(f"/api/table/{sid}/mode", json={"mode": "review"}).json()["coach_pending"] == []
    wait_for(lambda: slow_coach[-1]["state"] == "cancelled")
    assert client.post(f"/api/table/{sid}/mode", json={"mode": "loud"}).status_code == 422


def test_a_whole_session_with_the_coach_off(client, monkeypatch):
    """Play 15 hands in Hint mode following the hint. The real advise() runs, with no model."""
    monkeypatch.setenv("COACH", "off")
    sid = client.post("/api/table", json={"bots": ["tight", "bluffer", "station"], "mode": "hint"}).json()["session_id"]
    hints = 0
    for _ in range(15):
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        while data["view"]["legal"]:
            hint = client.get(f"/api/table/{sid}/coach/hint").json()
            assert hint["status"] == "template" and hint["hand"] == data["view"]["hand"]
            amount = int(hint["raise_to_bb"] * 100) if hint["raise_to_bb"] else None
            data = client.post(f"/api/table/{sid}/act", json={"action": hint["move"], "amount": amount}).json()
            assert data["graded"]["bb_lost"] == 0  # we did what the coach said
            hints += 1
        assert data["view"]["street"] == "over"
    turns = client.get(f"/api/table/{sid}/turns").json()
    assert len(turns) == hints > 0 and all(t["model_requests"] == 0 for t in turns)
    assert client.get("/api/table/nope/coach/hint").status_code == 404
    assert client.post(f"/api/table/{sid}/act", json={"action": "call"}).status_code == 409


def test_a_challenge_gives_everyone_the_same_deals_and_ranks_by_decisions(client, monkeypatch):
    """Two players open the same challenge link. One follows the best move, one calls everything.
    Both see the same cards in all 20 hands; the results rank by % best move found, not by chips."""
    monkeypatch.setenv("COACH", "off")
    made = client.post("/api/challenge", json={"bots": ["station", "bluffer"]}).json()
    cid = made["challenge_id"]
    assert "seed" not in made and made["hands"] == 20 and [b["name"] for b in made["bots"]] == ["Station Sam", "Bluffing Bo"]

    def play(nickname, follow):
        data = client.post("/api/table", json={"bots": ["tight"], "mode": "hint", "challenge": cid, "nickname": nickname}).json()
        sid, cards = data["session_id"], []
        assert data["mode"] == "review" and len(data["view"]["seats"]) == 3  # the challenge's table, not the one asked for
        assert client.post(f"/api/table/{sid}/mode", json={"mode": "hint"}).status_code == 409
        for hand in range(1, 21):
            data = client.post(f"/api/table/{sid}/deal", json={}).json()
            cards.append((data["start"]["button"], data["start"]["seats"][0]["cards"]))
            while data["view"]["legal"]:
                legal = data["view"]["legal"]
                if follow:
                    move = server._sessions[sid].solved.best  # the page isn't told the best move in Review mode
                    body = {"action": move["move"], "amount": int(move["raise_to_bb"] * 100) if move["raise_to_bb"] else None}
                else:
                    body = {"action": "call" if legal["to_call"] else "check"}
                data = client.post(f"/api/table/{sid}/act", json=body).json()
            assert data["challenge"]["played"] == hand
        assert client.post(f"/api/table/{sid}/deal", json={}).status_code == 409  # 20 hands and no more
        return sid, cards

    (ace, ace_cards), (fish, fish_cards) = play("Ace", True), play("<b>Fish</b>", False)
    assert ace_cards == fish_cards
    results = client.get(f"/api/challenge/{cid}").json()["results"]
    assert [r["nickname"] for r in results] == ["Ace", "bFishb"] and [r["place"] for r in results] == [1, 2]
    assert results[0]["pct_best"] == 100 and results[0]["bb_lost"] == 0 and results[1]["pct_best"] < 100 and results[1]["bb_lost"] > 0
    assert "seed" not in json.dumps(client.get(f"/api/challenge/{cid}").json())
    assert client.get("/api/challenge/nope-nope").status_code == 404
    # a challenge made from a table copies its lineup, and a mystery table's styles stay hidden
    hidden = client.post("/api/table", json={"bots": ["loose", "tight"], "mode": "review", "mystery": True}).json()["session_id"]
    copy = client.post("/api/challenge", json={"session": hidden}).json()
    assert copy["mystery"] and copy["bots"] == [None, None] and "loose" not in json.dumps(copy)
    assert client.post("/api/challenge", json={}).status_code == 400
    server._sessions.clear()  # a restart: the session comes back as a finished challenge
    back = client.get(f"/api/table/{fish}").json()
    assert back["challenge"] == {"id": cid, "hands": 20, "played": 20, "session": fish[:8]} and back["mode"] == "review"


def test_a_review_still_waiting_for_a_model_when_the_player_acts_again_is_dropped(client, monkeypatch):
    """With every model slot busy, the review of an earlier move gives up its place; the log says why."""
    async def busy_coach(sp, mode="hint", make_model=None, session_id=None, visitor=None, ticket=None):
        await coach._slots.acquire(ticket)  # never gets a slot: all are taken below
        raise AssertionError("should not get a slot")
    monkeypatch.setattr(coach, "advise", busy_coach)
    monkeypatch.setattr(coach, "_slots", coach.Slots(0))
    sid = client.post("/api/table", json={"bots": ["station"], "mode": "review"}).json()["session_id"]
    data = client.post(f"/api/table/{sid}/deal", json={}).json()
    moves = 0
    for _ in range(60):
        if data["view"]["legal"]:
            n = data["n"]
            data = client.post(f"/api/table/{sid}/act", json={"action": "check" if data["view"]["legal"]["can_check"] else "call"}).json()
            moves += 1
            if moves == 2:
                break
        else:
            data = client.post(f"/api/table/{sid}/deal", json={}).json()
    assert moves == 2
    first = client.get(f"/api/table/{sid}/coach/review?n={n - 1}").json()
    assert first["status"] == "skipped" and first["headline"] == "No review: you moved on." and first["claims"] == []


def test_a_page_waiting_on_a_review_that_gets_dropped_hears_moved_on_not_an_error(client):
    """The page asks for a review while it waits for a slot; the player then moves on and the run is dropped."""
    sid = client.post("/api/table", json={"bots": ["station"], "mode": "review"}).json()["session_id"]
    s = server._session(sid)

    async def wait_then_drop():
        async def dropped():
            await asyncio.sleep(0.05)
            raise coach.CoachDropped()
        s.tasks["review:7"] = asyncio.create_task(dropped())
        return await server.get_coach(sid, "review", 7)

    got = asyncio.run(wait_then_drop())
    assert got["status"] == "skipped" and got["headline"] == "No review: you moved on."


def test_a_coach_that_never_answers_never_holds_up_the_game(monkeypatch):
    # 5 bots, Hint mode, and a coach that hangs past the wait limit on every turn: each coach request
    # gives up (504), but the player still acts at once and the bots keep playing, hand after hand.
    monkeypatch.setattr(coach, "advise", lambda *a, **k: asyncio.sleep(3600))
    monkeypatch.setattr(server, "COACH_WAIT_SECONDS", 0.2)
    with TestClient(server.app) as client:
        sid = client.post("/api/table", json={"bots": ["tight", "loose", "station", "bluffer", "balanced"], "mode": "hint"}).json()["session_id"]
        hands, bot_moves, gave_up = 0, 0, 0
        for _ in range(4):
            data = client.post(f"/api/table/{sid}/deal", json={}).json()
            bot_moves += sum(st["event"]["seat"] not in (None, 0) for st in data["steps"])
            while data["view"]["legal"]:
                assert data["best"]  # the best move comes from code, not from the coach
                gave_up += client.get(f"/api/table/{sid}/coach/hint?n={data['n']}").status_code == 504
                started = time.perf_counter()
                res = client.post(f"/api/table/{sid}/act", json={"action": "call"})
                assert res.status_code == 200 and time.perf_counter() - started < 10
                data = res.json()
                bot_moves += sum(st["event"]["seat"] not in (None, 0) for st in data["steps"])
            assert data["view"]["result"]
            hands += 1
        assert hands == 4 and bot_moves > 0 and gave_up > 0


def test_a_player_who_goes_broke_is_topped_up_and_the_table_goes_on(client, monkeypatch):
    """Shove every hand against a calling station until our stack is 0. The next deal tops us up to 100 BB, counts a
    rebuy, and the hand plays like any other: the table never sticks on a broke player."""
    monkeypatch.setenv("COACH", "off")
    sid = client.post("/api/table", json={"bots": ["station"], "mode": "review"}).json()["session_id"]
    broke = None
    for _ in range(200):
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        while data["view"]["legal"]:
            lg = data["view"]["legal"]
            move = {"action": "raise", "amount": lg["max_raise_to"]} if lg.get("max_raise_to") else {"action": "call"}
            data = client.post(f"/api/table/{sid}/act", json=move).json()
        assert data["view"]["street"] == "over"
        if data["view"]["seats"][0]["stack"] == 0:
            broke = data["view"]["hand"]
            break
    assert broke, "never went broke in 200 shoves"
    data = client.post(f"/api/table/{sid}/deal", json={}).json()
    me = data["start"]["seats"][0]
    assert data["start"]["hand"] == broke + 1 and me["rebuys"] == 1
    assert me["stack"] + me["bet"] == 100 * 100  # 100 BB, blinds counted
    while data["view"]["legal"]:
        data = client.post(f"/api/table/{sid}/act", json={"action": "fold" if data["view"]["legal"]["can_fold"] else "call"}).json()
    assert data["view"]["street"] == "over"
    assert client.post(f"/api/table/{sid}/deal", json={}).status_code == 200


def test_a_challenge_names_its_bots_as_the_table_does(client):
    c = client.post("/api/challenge", json={"bots": ["station", "tight", "station"]}).json()
    assert [b["name"] for b in c["bots"]] == ["Station Sam", "Nit Nick", "Station Sam 2"]
    sid = client.post("/api/table", json={"bots": ["balanced"], "challenge": c["challenge_id"]}).json()["session_id"]
    seats = client.get(f"/api/table/{sid}").json()["view"]["seats"]
    assert [s["name"] for s in seats[1:]] == ["Station Sam", "Nit Nick", "Station Sam 2"]


def test_review_mode_sends_the_coachs_price_of_a_call_before_the_move_and_nothing_more(client, slow_coach):
    """Review mode shows "need X% to call" before the move: the coach's own pot_odds_pct (what Hint mode's meter shows),
    never the best move. No price when there's nothing to call, and none in Hint mode (the meter has it)."""
    sid = client.post("/api/table", json={"bots": ["station", "bluffer"], "mode": "review"}).json()["session_id"]
    seen = 0
    for _ in range(40):
        data = client.post(f"/api/table/{sid}/deal", json={}).json()
        while data["view"]["legal"]:
            s = server._sessions[sid]
            assert data["best"] is None
            if data["view"]["legal"]["to_call"]:
                meter = next(a for a in s.solved.actions if a["move"] == "call")["_meter"]
                assert data["price_pct"] == meter["need_pct"] and data["price_pct"] is not None
                seen += 1
            else:
                assert data["price_pct"] is None
            data = client.post(f"/api/table/{sid}/act", json={"action": "call" if data["view"]["legal"]["to_call"] else "check"}).json()
        if seen >= 2:
            break
    assert seen >= 2
    hint, data = sit_down(client, "hint")
    assert data["price_pct"] is None


def test_a_practice_table_has_a_session_seed_so_a_restored_hand_is_dealt_again_the_same(client):
    sid, data = sit_down(client, "review")
    table = server._sessions[sid].table
    again = server.Table.restore(table.snapshot())
    assert table.session_seed is not None and again.session_seed == table.session_seed
