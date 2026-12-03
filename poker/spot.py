"""The spot builder: everything the coach may know about one decision, as SQL tables.

A "spot" is one moment where the human has to act. Code works out the
numbers here, and the coach can only read them back with SQL:

1. Model each bot's range. Start with every hand it could hold, then
   replay its moves this hand through `bots.policy()`: hands that would
   rarely have played that way lose weight. The bot's real cards are
   never used.
2. Deal a few thousand scenarios (a hand for each bot from its range,
   plus the rest of the board) and rank everyone's hand with treys.
3. Score each legal move on those same scenarios. After our move, every
   bot that still owes chips folds or continues as its policy says, and
   then the hand is checked down to showdown. The score is the average
   number of big blinds won compared with folding now, so folding is 0.

The "checked down" rule is a one-step lookahead: it ignores betting on
later streets. That keeps the best move something code can compute and
tests can check by hand.
"""

import random
from bisect import bisect
from dataclasses import dataclass, field
from itertools import accumulate, combinations

import duckdb
from treys import Card, Evaluator

from poker import bots
from poker.engine import BIG_BLIND, HUMAN, STREETS, Table
from poker.strength import DECK, hand_class, strength

SAMPLES = 4000
TIE_BB = 0.1          # moves within this many big blinds of the top count as best
# The numbers assume no more betting after this move. That is exact for an all in and too low for
# every move that keeps the hand going: over 12,600 simulated decisions a normal raise went on to
# make about 3 BB more than its number, and an all in about 2 BB less. So all in is ranked first
# only when it leads the best other move by this much. Measured in docs/all_in_margin.md.
ALL_IN_MARGIN_BB = 3.0
WEIGHT_FLOOR = 0.02   # no hand is ever ruled out completely by one surprising move
MYSTERY_STYLE = "balanced"  # assumed for bots whose style is hidden

_EVAL = Evaluator()
_CARD = {c: Card.new(c) for c in DECK}
Hand = tuple[str, str]

# The fixed numbers behind "best move", as rows the coach can read and cite (the `rules` table).
RULES = [
    ("all_in_margin", ALL_IN_MARGIN_BB, "BB", "All in is recommended only when its ev_bb leads the best other move by this much."),
    ("tie", TIE_BB, "BB", "Moves within this much of the recommended move's ev_bb count as just as good."),
]

# Table name -> (columns, what it holds). Used to create the tables and to describe them to the coach.
TABLES = {
    "rules": (
        "name TEXT, value DOUBLE, unit TEXT, meaning TEXT",
        "The fixed numbers the solver uses, the same in every spot. A sentence may mention one of them "
        "with its unit (\"3 BB\") without citing it; to make a claim about a rule itself, cite rules.value.",
    ),
    "spot": (
        "hand INT, street TEXT, board TEXT, hero_cards TEXT, hero_class TEXT, position TEXT, "
        "pot_bb DOUBLE, to_call_bb DOUBLE, pot_odds_pct DOUBLE, stack_bb DOUBLE, opponents INT, "
        "equity_pct DOUBLE, hand_strength_pct DOUBLE",
        "One row: the decision in front of the player. Money is in big blinds (BB). "
        "pot_odds_pct is the equity a call needs to break even, counting what players still to act are "
        "expected to put in (the same number as the price meter). equity_pct is the chance to win "
        "at showdown against all opponents still in. hand_strength_pct is the share of all "
        "possible hands the player's hand beats right now.",
    ),
    "equity": (
        "seat INT, opponent TEXT, style TEXT, position TEXT, stack_bb DOUBLE, bet_bb DOUBLE, "
        "equity_pct DOUBLE",
        "One row per opponent still in the hand. equity_pct is the player's chance to win "
        "against that opponent's modeled range alone.",
    ),
    "actions": (
        "id INT, move TEXT, size TEXT, raise_to_bb DOUBLE, cost_bb DOUBLE, ev_bb DOUBLE, "
        "equity_when_called DOUBLE, rank INT, recommended BOOLEAN, hero_chose BOOLEAN, bb_lost DOUBLE",
        "One row per legal move. ev_bb is the expected gain in BB compared with folding, against "
        "these opponents, assuming no more betting after they respond. equity_when_called is the "
        "chance to win (in percent) in the cases where at least one opponent stays in after this "
        "move; it is lower than spot.equity_pct when weak hands fold. recommended marks the best move, "
        "and it is also rank 1. rank follows ev_bb with one exception: ev_bb is too low for moves that "
        "keep the hand going, so all in is put first only when its ev_bb leads by 3 BB or more. "
        "bb_lost is how much worse on average the player's move was than the recommended one. "
        "hero_chose and bb_lost are filled once the player has moved.",
    ),
    "fold_chance": (
        "action_id INT, move TEXT, raise_to_bb DOUBLE, seat INT, opponent TEXT, fold_pct DOUBLE",
        "For each move that makes an opponent put in more chips: how often that opponent folds.",
    ),
    "ranges": (
        "seat INT, opponent TEXT, hand_class TEXT, combos INT, range_pct DOUBLE",
        "Each opponent's modeled range by hand class (AKs, 77, T9o). range_pct sums to 100 per opponent.",
    ),
    "history": (
        "hand INT, street TEXT, position TEXT, hero_class TEXT, hero_move TEXT, best_move TEXT, "
        "bb_lost DOUBLE, hand_result_bb DOUBLE",
        "The player's past decisions this session. bb_lost is how much worse the move was than "
        "the best move. hand_result_bb is what the player won or lost in that hand (NULL until it ends).",
    ),
    "showdowns": (
        "hand INT, seat INT, name TEXT, cards TEXT",
        "Cards shown at showdown in finished hands.",
    ),
    "leaks": (
        "leak TEXT, street TEXT, sessions INT, decisions INT, bb_lost DOUBLE, bb_lost_per_decision DOUBLE",
        "The player's costly habits in EARLIER sessions, found by code, costliest first. Empty for a new "
        "player. decisions is how many times it happened and bb_lost is the total it cost.",
    ),
    "scouting": (
        "seat INT, opponent TEXT, hands INT, played_pct DOUBLE, raised_pct DOUBLE, bet_pct DOUBLE, "
        "folded_to_bet_pct DOUBLE, read TEXT",
        "One row per opponent, counted by code from their public moves this session. played_pct: hands "
        "they chose to play before the flop. raised_pct: hands they raised before the flop. bet_pct: how "
        "often they bet when checked to after the flop. folded_to_bet_pct: how often they folded to a bet "
        "after the flop. read is the Scout agent's guess at their style (a judgment, not a fact; NULL if none).",
    ),
    "hole_cards": (
        "seat INT, name TEXT, card1 TEXT, card2 TEXT",
        "The bots' real cards in the current hand. BLOCKED: the coach may never read this table.",
    ),
}


def bb(chips: float) -> float:
    return round(chips / BIG_BLIND, 2)


@dataclass
class Opponent:
    seat: int
    name: str
    style: str               # key in bots.STYLES used to model this bot
    label: str               # what the player is told: the style name, or 'unknown'
    position: str
    stack: int               # chips behind
    bet: int                 # chips in front on this street
    paid: int                # all chips put in this hand
    range: dict[Hand, float]  # hand -> probability


@dataclass
class SpotInfo:
    """The public facts of one decision. Nothing here depends on the bots' real cards."""
    hand: int
    street: int
    board: tuple[str, ...]
    hero: Hand
    position: str
    stack: int
    bet: int
    paid: int
    to_call: int
    min_raise_to: int | None   # None when raising isn't allowed
    max_raise_to: int | None
    raises_this_street: int
    opponents: list[Opponent]
    dead: list[int] = field(default_factory=list)  # chips paid by players who folded
    hero_shove_rate: float = 0.0    # how often the player has moved all in before: bots call such a player wider
    bettor_shove_rate: float = 0.0  # the same for whoever made the bet the player is facing

    @property
    def pot(self) -> int:
        return self.paid + sum(o.paid for o in self.opponents) + sum(self.dead)

    @property
    def max_bet(self) -> int:
        return max([self.bet] + [o.bet for o in self.opponents])


@dataclass
class Decision:
    """One move the player made, graded against the best move."""
    hand: int
    street: str
    position: str
    hero_class: str
    hero_move: str
    best_move: str
    bb_lost: float


# ---- ranges ------------------------------------------------------------------------

def uniform_range(known: set[str]) -> dict[Hand, float]:
    hands = [h for h in combinations(DECK, 2) if not known & set(h)]
    return {h: 1 / len(hands) for h in hands}


def modeled_range(style: str, known: set[str], board: tuple[str, ...],
                  moves: list[tuple[bots.Situation, str]]) -> dict[Hand, float]:
    """Hands a bot could hold, weighted by how likely each one was to play the way the bot did."""
    weights = {}
    for h in uniform_range(known):
        w = 1.0
        for sit, kind in moves:
            seen = board[:(0, 3, 4, 5)[sit.street]]
            w *= max(WEIGHT_FLOOR, bots.policy(bots.STYLES[style], strength(h, seen), sit)[kind])
        weights[h] = w
    total = sum(weights.values())
    return {h: w / total for h, w in weights.items()}


# ---- scenarios ---------------------------------------------------------------------

@dataclass
class Scenario:
    hero_rank: int           # treys rank at showdown, lower is better
    hands: list[Hand]        # one per opponent
    ranks: list[int]
    luck: list[float]        # one draw per opponent: it folds when luck < its fold chance


def deal_scenarios(info: SpotInfo, n: int, rng: random.Random) -> list[Scenario]:
    known = set(info.hero) | set(info.board)
    pools = [(list(o.range), list(accumulate(o.range.values()))) for o in info.opponents]
    hero = [_CARD[c] for c in info.hero]
    scenarios = []
    for _ in range(n):
        used, hands = set(known), []
        for pool, cum in pools:
            while True:  # redraw when the hand shares a card with one already dealt
                h = pool[min(bisect(cum, rng.random() * cum[-1]), len(pool) - 1)]
                if not used & set(h):
                    break
            used.update(h)
            hands.append(h)
        rest = rng.sample([c for c in DECK if c not in used], 5 - len(info.board))
        board = [_CARD[c] for c in (*info.board, *rest)]
        scenarios.append(Scenario(
            hero_rank=_EVAL.evaluate(hero, board),
            hands=hands,
            ranks=[_EVAL.evaluate([_CARD[h[0]], _CARD[h[1]]], board) for h in hands],
            luck=[rng.random() for _ in hands],
        ))
    return scenarios


def hero_winnings(hero_paid: int, hero_rank: int, others: list[tuple[int, int | None]]) -> float:
    """Chips the player collects at showdown, side pots included.

    `others` is (chips paid, showdown rank) per other player, with rank None for a
    player who folded. The pot is split into layers at each all-in amount, and a
    player can only win the layers they paid into.
    """
    won, prev = 0.0, 0
    levels = sorted({hero_paid} | {paid for paid, rank in others if rank is not None and paid < hero_paid})
    for level in levels:
        layer = (level - prev) + sum(min(paid, level) - min(paid, prev) for paid, _ in others)
        rivals = [rank for paid, rank in others if rank is not None and paid >= level]
        best = min([hero_rank, *rivals])
        if hero_rank == best:
            won += layer / (1 + rivals.count(best))
        prev = level
    return won


# ---- scoring moves -----------------------------------------------------------------

def fold_chance(info: SpotInfo, opp: Opponent, hand: Hand, add: int, level: int) -> float:
    """How often this bot folds with this hand after we put in `add` and the bet to match is `level`."""
    owes = min(level - opp.bet, opp.stack)
    if owes <= 0:
        return 0.0
    # The bot can raise only if it has chips left after calling and someone else has chips to call with.
    someone_left = info.stack > add or any(o.stack > level - o.bet for o in info.opponents if o is not opp)
    can_raise = opp.stack > owes and someone_left
    sit = bots.Situation(
        street=info.street, to_call=owes, pot=info.pot + add,
        raises_this_street=info.raises_this_street + (level > info.max_bet), can_raise=can_raise,
        opponents=len(info.opponents),  # the player, plus the other bots still in
        shove_rate=info.hero_shove_rate if level > info.max_bet else info.bettor_shove_rate,
    )
    return bots.policy(bots.STYLES[opp.style], strength(hand, info.board), sit)["fold"]


@dataclass
class PlayOut:
    ev: float                    # average chips won compared with folding
    called: float | None         # chance to win when at least one bot stays in (None if they always all fold)
    won: float                   # average chips collected at showdown, side pots included
    winnable: float              # average chips we could collect: every layer of the pot we paid into


def play_out(info: SpotInfo, scenarios: list[Scenario], add: int, level: int) -> PlayOut:
    """What happens when we put in `add` more chips and the bet to match becomes `level`.

    ev = won - add, so won / winnable >= add / winnable exactly when ev >= 0: the price meter
    compares those two shares, and can never disagree with the sign of the move's ev.
    """
    total = share = called = winnable = 0.0
    for sc in scenarios:
        others, live = [(paid, None) for paid in info.dead], []
        for opp, hand, rank, luck in zip(info.opponents, sc.hands, sc.ranks, sc.luck):
            owes = max(0, min(level - opp.bet, opp.stack))
            if owes and luck < fold_chance(info, opp, hand, add, level):
                others.append((opp.paid, None))
            else:
                others.append((opp.paid + owes, rank))
                live.append(rank)
        total += hero_winnings(info.paid + add, sc.hero_rank, others)
        winnable += hero_winnings(info.paid + add, 0, others)  # rank 0 beats every hand: all we could win
        if live:
            called += 1
            best = min([sc.hero_rank, *live])
            if sc.hero_rank == best:  # a tie for the best hand counts as a share
                share += 1 / (1 + live.count(best))
    n = len(scenarios)
    return PlayOut(ev=total / n - add, called=share / called if called else None, won=total / n, winnable=winnable / n)


def candidate_moves(info: SpotInfo) -> list[dict]:
    """Fold, check or call, and up to three raise sizes."""
    moves = []
    if info.to_call > 0:
        moves.append({"move": "fold", "size": None, "raise_to": None})
    moves.append({"move": "call" if info.to_call else "check", "size": None, "raise_to": None})
    if info.min_raise_to is not None:
        seen = set()
        for size, share in (("half pot", 0.5), ("pot", 1.0), ("all in", None)):
            to = info.max_raise_to
            if share is not None:
                to = info.max_bet + share * (info.pot + info.to_call)
                to = max(info.min_raise_to, min(info.max_raise_to, int(round(to / 50) * 50)))
            if to not in seen:
                seen.add(to)
                # a half-pot or pot raise that takes the whole stack is an all in, and is called one
                moves.append({"move": "raise", "size": "all in" if to == info.max_raise_to else size, "raise_to": to})
    return moves


def describe(row: dict) -> str:
    """The move in words. Putting chips in when nobody has bet on this street is a bet, not a raise."""
    if row["move"] != "raise":
        return row["move"]
    return f"bet {row['raise_to_bb']:g} BB" if row.get("_opening") else f"raise to {row['raise_to_bb']:g} BB"


# ---- the spot ----------------------------------------------------------------------

class Spot:
    """One solved decision: the numbers as Python rows and as DuckDB tables."""

    def __init__(self, info: SpotInfo, samples: int = SAMPLES, seed: str | None = None):
        self.info = info
        rng = random.Random(seed or f"{info.hand}:{info.street}:{info.hero}:{info.pot}")
        self.scenarios = deal_scenarios(info, samples, rng)
        self.actions = [self._score(m) for m in candidate_moves(info)]
        self._rank_actions()
        self.con = new_database()
        self._write("spot", [self._spot_row()])
        self._write("equity", self._equity_rows())
        self._write("actions", self.actions)
        self._write("fold_chance", self._fold_rows())
        self._write("ranges", self._range_rows())

    @property
    def best(self) -> dict:
        """The recommended move. Everything that needs "the best move" reads this."""
        return next(a for a in self.actions if a["recommended"])

    @property
    def gap_bb(self) -> float | None:
        """How far the best move is ahead of the next one. None when there is only one move.

        An all in that was ranked below the best move by the margin rule is left out.
        """
        best = self.best
        others = [a["ev_bb"] for a in self.actions if a is not best and not a.get("_held_back")]
        return round(best["ev_bb"] - max(others), 2) if others else None

    def choose(self, action: str, amount: int | None = None) -> dict:
        """Mark the move the player made (scoring it first if it's a new raise size)."""
        info = self.info
        if action == "raise":
            amount = max(info.min_raise_to, min(info.max_raise_to, int(amount)))
            row = next((a for a in self.actions if a["raise_to_bb"] == bb(amount)), None)
            if row is None:
                row = self._score({"move": "raise", "size": "yours", "raise_to": amount})
                self.actions.append(row)
                self._rank_actions()
        else:
            move = "fold" if action == "fold" and info.to_call else ("call" if info.to_call else "check")
            row = next(a for a in self.actions if a["move"] == move)
        for a in self.actions:
            a["hero_chose"] = a is row
            # never negative: an all in ranked below the best move by the margin rule is not a mistake
            a["bb_lost"] = max(0.0, round(self.best["ev_bb"] - a["ev_bb"], 2)) if a is row else None
        self._write("actions", self.actions)
        return row

    def grade(self, action: str, amount: int | None = None) -> Decision:
        row = self.choose(action, amount)
        info = self.info
        return Decision(
            hand=info.hand, street=STREETS[info.street], position=info.position,
            hero_class=hand_class(*info.hero), hero_move=describe(row),
            best_move=describe(self.best), bb_lost=row["bb_lost"],
        )

    def is_best(self, move: str, raise_to_bb: float | None = None) -> bool:
        """True when this move is the top one, or within TIE_BB of it."""
        for a in self.actions:
            if a["move"] != move:
                continue
            if move == "raise" and (raise_to_bb is None or abs(a["raise_to_bb"] - raise_to_bb) >= 0.01):
                continue
            return a is self.best or (a["ev_bb"] >= self.best["ev_bb"] - TIE_BB - 1e-9 and not a.get("_held_back"))
        return False

    # ---- rows ----
    def _score(self, move: dict) -> dict:
        info = self.info
        meter = None
        if move["move"] == "fold":
            add, level, ev, called = 0, info.max_bet, 0.0, None
        else:
            raise_to = move["raise_to"]
            add = raise_to - info.bet if raise_to else info.to_call
            level = raise_to or info.max_bet
            out = play_out(info, self.scenarios, add, level)
            ev, called = out.ev, out.called
            if move["move"] == "call" and out.winnable:
                # the price meter: our share of the chips we can win, against the share a call costs
                meter = {"win_pct": round(100 * out.won / out.winnable, 1), "need_pct": round(100 * add / out.winnable, 1),
                         "ahead": out.won >= add}
        return {
            "id": 0, "move": move["move"], "size": move["size"],
            "raise_to_bb": bb(move["raise_to"]) if move["raise_to"] else None,
            "cost_bb": bb(add), "ev_bb": bb(ev),
            "equity_when_called": None if called is None else round(100 * called, 1),
            "rank": 0, "recommended": False,
            "hero_chose": None, "bb_lost": None, "_add": add, "_level": level, "_meter": meter,
            "_opening": move["move"] == "raise" and info.max_bet == 0,
        }

    def _rank_actions(self) -> None:
        for i, a in enumerate(self.actions, start=1):
            a["id"] = i
        order = sorted(self.actions, key=lambda a: (-a["ev_bb"], a["id"]))
        for a in order:
            a["_held_back"] = False
        top = order[0]
        if len(order) > 1 and top["move"] == "raise" and top["_level"] == self.info.max_raise_to:
            # All in has the top number. Unless it leads by ALL_IN_MARGIN_BB, the best move that keeps
            # the hand going goes first. Folding ends the hand, so it never takes the top spot this way.
            other = order[1]
            if other["move"] != "fold" and top["ev_bb"] - other["ev_bb"] < ALL_IN_MARGIN_BB:
                top["_held_back"] = True
                order[0], order[1] = other, top
        for rank, a in enumerate(order, start=1):
            a["rank"], a["recommended"] = rank, rank == 1

    def _spot_row(self) -> dict:
        info, n = self.info, len(self.scenarios)
        # The price of a call is its share of the chips it can win, from the call's own play-out: so with
        # players still to act, side pots or a short all in, it is the same number as the meter and the EV.
        call = next((a for a in self.actions if a["move"] == "call" and a["_meter"]), None)
        price = call["_meter"]["need_pct"] if call else round(100 * info.to_call / (info.pot + info.to_call), 1)
        share = 0.0
        for sc in self.scenarios:  # a tie for the best hand splits the pot
            best = min([sc.hero_rank, *sc.ranks])
            if sc.hero_rank == best:
                share += 1 / (1 + sc.ranks.count(best))
        equity = round(100 * share / n, 1)
        if call:  # showdown equity against the price can point the other way from the call's EV when players
            # still to act may fold or add chips: the meter then says it's close instead of green or red
            level = max(o.bet for o in info.opponents)  # the bet a call matches
            still_to_act = any(o.stack > 0 and o.bet < level for o in info.opponents)
            call["_meter"]["close"] = still_to_act and (equity >= price) != call["_meter"]["ahead"]
        return {
            "hand": info.hand, "street": STREETS[info.street], "board": " ".join(info.board),
            "hero_cards": " ".join(info.hero), "hero_class": hand_class(*info.hero),
            "position": info.position, "pot_bb": bb(info.pot), "to_call_bb": bb(info.to_call),
            "pot_odds_pct": price,
            "stack_bb": bb(info.stack), "opponents": len(info.opponents),
            "equity_pct": equity,
            "hand_strength_pct": round(100 * strength(info.hero, info.board), 1),
        }

    def _equity_rows(self) -> list[dict]:
        rows = []
        for i, o in enumerate(self.info.opponents):
            wins = sum(1.0 if sc.hero_rank < sc.ranks[i] else 0.5 if sc.hero_rank == sc.ranks[i] else 0.0
                       for sc in self.scenarios)
            rows.append({
                "seat": o.seat, "opponent": o.name, "style": o.label, "position": o.position,
                "stack_bb": bb(o.stack), "bet_bb": bb(o.bet),
                "equity_pct": round(100 * wins / len(self.scenarios), 1),
            })
        return rows

    def _fold_rows(self) -> list[dict]:
        """Exact fold chance per bot: its fold chance with each hand, averaged over its range."""
        rows = []
        for a in self.actions:
            for o in self.info.opponents:
                if a["move"] == "fold" or min(a["_level"] - o.bet, o.stack) <= 0:
                    continue
                p = sum(w * fold_chance(self.info, o, h, a["_add"], a["_level"]) for h, w in o.range.items())
                rows.append({"action_id": a["id"], "move": a["move"], "raise_to_bb": a["raise_to_bb"],
                             "seat": o.seat, "opponent": o.name, "fold_pct": round(100 * p, 1)})
        return rows

    def _range_rows(self) -> list[dict]:
        rows = []
        for o in self.info.opponents:
            classes: dict[str, list[float]] = {}
            for h, w in o.range.items():
                classes.setdefault(hand_class(*h), []).append(w)
            for cls, ws in sorted(classes.items(), key=lambda kv: -sum(kv[1])):
                rows.append({"seat": o.seat, "opponent": o.name, "hand_class": cls,
                             "combos": len(ws), "range_pct": round(100 * sum(ws), 2)})
        return rows

    def _write(self, table: str, rows: list[dict]) -> None:
        write_rows(self.con, table, rows)


# ---- the database ------------------------------------------------------------------

def new_database() -> duckdb.DuckDBPyConnection:
    """An in-memory database with every table, empty, and no way out to files or URLs."""
    con = duckdb.connect()
    for name, (columns, _) in TABLES.items():
        con.execute(f"CREATE TABLE {name} ({columns})")
    con.executemany("INSERT INTO rules VALUES (?, ?, ?, ?)", RULES)
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def write_rows(con: duckdb.DuckDBPyConnection, table: str, rows: list[dict]) -> None:
    """Replace a table's rows."""
    columns = [c.split()[0] for c in TABLES[table][0].split(", ")]
    con.execute(f"DELETE FROM {table}")
    if rows:
        marks = ", ".join("?" * len(columns))
        con.executemany(f"INSERT INTO {table} VALUES ({marks})", [[r[c] for c in columns] for r in rows])


def write_session(con: duckdb.DuckDBPyConnection, table: Table, decisions: list[Decision],
                  memory: list[dict] = (), scouting: list[dict] = ()) -> None:
    """Fill the tables that don't depend on the spot: history, showdowns, leaks from earlier
    sessions (`memory`), the opponents' move counts (`scouting`), and the blocked hole_cards."""
    write_rows(con, "leaks", list(memory))
    write_rows(con, "scouting", list(scouting))
    results = {h.number: h.result for h in table.history if h.result}
    write_rows(con, "history", [
        {**vars(d), "hand_result_bb": bb(results[d.hand]["payoffs"][HUMAN]) if d.hand in results else None}
        for d in decisions
    ])
    write_rows(con, "showdowns", [  # only finished hands have a result, so live cards can't land here
        {"hand": n, "seat": seat, "name": table.seats[seat].name, "cards": " ".join(cards)}
        for n, result in results.items() for seat, cards in result["shown"].items()
    ])
    write_rows(con, "hole_cards", [
        {"seat": seat, "name": table.seats[seat].name, "card1": cards[0], "card2": cards[1]}
        for seat, cards in (table.hand.hole.items() if table.hand else ()) if seat != HUMAN
    ])


def session_database(table: Table, decisions: list[Decision], memory: list[dict] = (),
                     scouting: list[dict] = ()) -> duckdb.DuckDBPyConnection:
    """For questions asked when there is no decision to solve: the session tables only."""
    con = new_database()
    write_session(con, table, decisions, memory, scouting)
    return con


# ---- from a live table -------------------------------------------------------------

def read_table(table: Table, assumed_styles: dict[int, str] | None = None) -> SpotInfo:
    """The public facts of the human's current decision.

    Everything comes from `table.view()` (what the player's own screen shows) and the
    public move log, so no bot's hidden cards can reach the numbers.
    """
    if table.actor != HUMAN:
        raise ValueError("A spot exists only when it's the human's turn.")
    view, hand = table.view(), table.hand
    me, legal = view["seats"][HUMAN], view["legal"]
    board = tuple(view["board"])
    known = set(me["cards"]) | set(board)
    opponents, dead = [], []
    for s in view["seats"][1:]:
        paid = hand.start_stacks[s["seat"]] - s["stack"]
        if s["folded"]:
            dead.append(paid)
            continue
        style = table.seats[s["seat"]].style
        if table.mystery:
            style = (assumed_styles or {}).get(s["seat"], MYSTERY_STYLE)
        moves = [(sit, kind) for seat, sit, kind in hand.decisions if seat == s["seat"]]
        opponents.append(Opponent(
            seat=s["seat"], name=s["name"], style=style, label=s["style"] or "unknown",
            position=s["position"], stack=s["stack"], bet=s["bet"], paid=paid,
            range=modeled_range(style, known, board, moves),
        ))
    return SpotInfo(
        hand=hand.number, street=table.street, board=board, hero=tuple(me["cards"]),
        position=me["position"], stack=me["stack"], bet=me["bet"],
        paid=hand.start_stacks[HUMAN] - me["stack"], to_call=legal["to_call"],
        min_raise_to=legal["min_raise_to"], max_raise_to=legal["max_raise_to"],
        raises_this_street=sum(1 for _, sit, kind in hand.decisions
                               if sit.street == table.street and kind == "raise"),
        opponents=opponents, dead=dead,
        hero_shove_rate=table.shove_rate(HUMAN), bettor_shove_rate=table.shove_rate(table.bettor()),
    )


def build(table: Table, decisions: list[Decision] = (), samples: int = SAMPLES, memory: list[dict] = (),
          scouting: list[dict] = ()) -> Spot:
    """Solve the human's current decision and fill every table, history and memory included.

    At a mystery table the Scout's reads (`scouting` rows with a `read`) replace the assumed style.
    """
    reads = {r["seat"]: r["read"] for r in scouting if r.get("read")}
    spot = Spot(read_table(table, reads), samples=samples)
    write_session(spot.con, table, list(decisions), memory, scouting)
    return spot
