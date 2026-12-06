"""The poker table: seats, hands, betting, and results.

pokerkit runs the rules of each hand (blinds, betting order, side pots,
showdown). This file adds what a practice table needs around it: seats
that persist across hands, a moving button, bots, rebuys, a public event
log, and a view of the table for one player that never contains the
other players' hidden cards.
"""

import random
from dataclasses import dataclass, field

from pokerkit import Automation, NoLimitTexasHoldem

from poker import bots
from poker.strength import DECK, hand_label, made_hand, strength

SMALL_BLIND, BIG_BLIND = 50, 100
STARTING_BB = 100
STREETS = ["preflop", "flop", "turn", "river"]
HUMAN = 0
SHOVE_PRIOR_HANDS = 8  # a player's shove rate starts as if they had played 8 hands without shoving

_AUTOMATIONS = (
    Automation.ANTE_POSTING, Automation.BET_COLLECTION, Automation.BLIND_OR_STRADDLE_POSTING,
    Automation.HOLE_CARDS_SHOWING_OR_MUCKING, Automation.HAND_KILLING,
    Automation.CHIPS_PUSHING, Automation.CHIPS_PULLING,
)

BOT_NAMES = {
    "tight": "Nit Nick", "loose": "Loose Lucy", "bluffer": "Bluffing Bo",
    "station": "Station Sam", "balanced": "Steady Eddie",
}


def card_str(c) -> str:
    return f"{c.rank}{c.suit}"


@dataclass
class Seat:
    name: str
    style: str | None            # None for the human
    stack: int = STARTING_BB * BIG_BLIND
    rebuys: int = 0

    @property
    def is_human(self) -> bool:
        return self.style is None


@dataclass
class HandRecord:
    """Everything that happened in one hand, in order."""
    number: int
    button: int
    positions: dict[int, str]
    hole: dict[int, tuple[str, str]]          # private: never sent whole to the coach or the page
    start_stacks: dict[int, int]
    events: list[dict] = field(default_factory=list)
    # (seat, what the player faced, 'fold' | 'call' | 'raise') for every move. Public information:
    # the spot builder replays it through bots.policy() to model each bot's range.
    decisions: list[tuple[int, bots.Situation, str]] = field(default_factory=list)
    board: list[str] = field(default_factory=list)
    folded: set[int] = field(default_factory=set)
    result: dict | None = None


def bot_names(styles: list[str], mystery: bool = False) -> list[str]:
    """The bots' names, seat 1 on: a second bot of the same style is numbered in order ("Station Sam 2").
    A mystery table names seats only ("Seat 2"), so the names give no style away."""
    if mystery:
        return [f"Seat {i + 1}" for i in range(1, len(styles) + 1)]
    names = []
    for i, style in enumerate(styles):
        before = styles[:i].count(style)
        names.append(BOT_NAMES[style] + (f" {before + 1}" if before else ""))
    return names


def position_names(n: int) -> list[str]:
    """Names by pokerkit index for an n-handed table."""
    if n == 2:
        return ["BB", "BTN"]  # heads-up: the button posts the small blind
    middle = {3: [], 4: ["UTG"], 5: ["UTG", "CO"], 6: ["UTG", "HJ", "CO"]}[n]
    return ["SB", "BB", *middle, "BTN"]


class Table:
    def __init__(self, styles: list[str], seed: int | None = None, mystery: bool = False,
                 deal_seed: int | None = None, session_seed: int | None = None):
        """`deal_seed` makes a challenge table: hand n is dealt from a deck that depends only on
        (deal_seed, n), everyone starts each hand with 100 BB, and the bots draw from their own
        generator. So two players get the same cards in every hand, whatever either of them does.

        Every other table has a `session_seed`, saved with the session: hand n's deck and the bots' draws depend only
        on (session_seed, n). So a hand that was in progress when the server restarted is dealt again exactly as it
        was (same cards, and the same bot moves for the same player moves): a restore can't re-deal a bad hand."""
        if not 1 <= len(styles) <= 5:
            raise ValueError("A table has 1 to 5 bots.")
        for s in styles:
            if s not in bots.STYLES:
                raise ValueError(f"Unknown bot style: {s}")
        self.rng = random.Random(seed)
        # A table built with a fixed `seed` (tests, the eval spots) deals exactly as it always has, from that one
        # generator. Every table the site makes gets a session seed instead.
        self.session_seed = session_seed if session_seed is not None or seed is not None else random.getrandbits(32)
        self.mystery = mystery
        self.seats = [Seat("You", None)]
        for name, style in zip(bot_names(styles, mystery), styles):
            self.seats.append(Seat(name, style))
        self.deal_seed = deal_seed
        self.bot_rng = self.rng  # a normal table: one generator for the deck and the bots
        self.button = (random.Random(f"{deal_seed}:button") if deal_seed is not None else self.rng).randrange(len(self.seats))
        self.hand: HandRecord | None = None
        self.history: list[HandRecord] = []
        self.state = None
        self.shove_hands = [0] * len(self.seats)  # finished hands in which each seat bet or raised all in

    # ---- saving and loading ------------------------------------------------------
    def snapshot(self) -> dict:
        """The table between hands, as plain data. A hand in progress is not saved."""
        done = [h for h in self.history if h.result]
        played = bool(self.hand and self.hand.result)
        return {
            "styles": [s.style for s in self.seats[1:]], "mystery": self.mystery, "deal_seed": self.deal_seed,
            "session_seed": self.session_seed,
            "stacks": [s.stack for s in self.seats], "rebuys": [s.rebuys for s in self.seats],
            "button": (self.button + 1) % self.n if played else self.button,  # where the next hand's button goes
            "shove_hands": self.shove_hands,
            "hands": [{"number": h.number, "payoffs": [h.result["payoffs"][s] for s in range(self.n)],
                       "shown": {str(s): cards for s, cards in h.result["shown"].items()}} for h in done],
        }

    @classmethod
    def restore(cls, doc: dict) -> "Table":
        table = cls(doc["styles"], mystery=doc["mystery"], deal_seed=doc.get("deal_seed"),
                    session_seed=doc.get("session_seed"))  # sessions saved before the seed get a new one
        if "session_seed" in doc and doc["session_seed"] is None:
            table.session_seed = None  # a fixed-seed table (tests, eval spots) stays one
        for seat, stack, rebuys in zip(table.seats, doc["stacks"], doc["rebuys"]):
            seat.stack, seat.rebuys = stack, rebuys
        table.button, table.shove_hands = doc["button"], list(doc["shove_hands"])
        for h in doc["hands"]:  # enough of each past hand for the history and showdowns tables
            result = {"payoffs": dict(enumerate(h["payoffs"])), "showdown": bool(h["shown"]), "board": [],
                      "shown": {int(s): cards for s, cards in h["shown"].items()},
                      "winners": [s for s, p in enumerate(h["payoffs"]) if p > 0]}
            table.history.append(HandRecord(h["number"], 0, {}, {}, {}, result=result))
        return table

    # ---- seat <-> pokerkit index -------------------------------------------------
    @property
    def n(self) -> int:
        return len(self.seats)

    def _seat_of(self, idx: int) -> int:
        return (self.button + 1 + idx) % self.n

    def _idx_of(self, seat: int) -> int:
        return (seat - self.button - 1) % self.n

    # ---- hand lifecycle ----------------------------------------------------------
    def start_hand(self) -> HandRecord:
        if self.hand and not self.hand.result:
            raise RuntimeError("The current hand isn't finished.")
        if self.hand:
            self.button = (self.button + 1) % self.n
        number = len(self.history) + 1
        for seat in self.seats:  # practice table: busted players rebuy for 100 BB
            if self.deal_seed is not None:
                seat.stack = STARTING_BB * BIG_BLIND  # a challenge: the same stacks for everyone, every hand
            elif seat.stack < BIG_BLIND:
                seat.stack = STARTING_BB * BIG_BLIND
                seat.rebuys += 1
        stacks = tuple(self.seats[self._seat_of(i)].stack for i in range(self.n))
        self.state = NoLimitTexasHoldem.create_state(
            _AUTOMATIONS, True, 0, (SMALL_BLIND, BIG_BLIND), BIG_BLIND, stacks, self.n,
        )
        # We deal from our own shuffled deck (not pokerkit's) so a seeded table repeats exactly.
        self.deck = list(DECK)
        if self.deal_seed is not None:  # this hand's cards and the bots' draws no longer depend on earlier play
            random.Random(f"{self.deal_seed}:deal:{number}").shuffle(self.deck)
            self.bot_rng = random.Random(f"{self.deal_seed}:bots:{number}")
        elif self.session_seed is not None:
            random.Random(f"{self.session_seed}:deal:{number}").shuffle(self.deck)
            self.bot_rng = random.Random(f"{self.session_seed}:bots:{number}")
        else:
            self.rng.shuffle(self.deck)
        while self.state.can_deal_hole():
            self.state.deal_hole(self.deck.pop())
        names = position_names(self.n)
        hole = {
            self._seat_of(i): tuple(card_str(c) for c in self.state.hole_cards[i])
            for i in range(self.n)
        }
        self.hand = HandRecord(
            number=len(self.history) + 1,
            button=self.button,
            positions={self._seat_of(i): names[i] for i in range(self.n)},
            hole=hole,
            start_stacks={s: self.seats[s].stack for s in range(self.n)},
        )
        self.history.append(self.hand)
        self._log("deal", None, street=0)
        return self.hand

    @property
    def street(self) -> int | None:
        return self.state.street_index if self.state and self.state.status else None

    @property
    def actor(self) -> int | None:
        if not self.state or not self.state.status or self.state.actor_index is None:
            return None
        return self._seat_of(self.state.actor_index)

    def legal(self) -> dict:
        st = self.state
        to_call = st.checking_or_calling_amount or 0
        can_raise = st.can_complete_bet_or_raise_to()
        return {
            "can_fold": to_call > 0,
            "to_call": to_call,
            "can_check": to_call == 0,
            "can_raise": can_raise,
            "min_raise_to": st.min_completion_betting_or_raising_to_amount if can_raise else None,
            "max_raise_to": st.max_completion_betting_or_raising_to_amount if can_raise else None,
        }

    def pot(self) -> int:
        return self.state.total_pot_amount if self.state else 0

    def _raises_this_street(self) -> int:
        st = self.street
        return sum(1 for e in self.hand.events if e["street"] == st and e["action"] in ("bet", "raise"))

    def shove_rate(self, seat: int | None) -> float:
        """Share of earlier hands in which this seat moved all in with a bet or raise. Public information."""
        if seat is None:
            return 0.0
        return self.shove_hands[seat] / (self.hand.number - 1 + SHOVE_PRIOR_HANDS)

    def bettor(self) -> int | None:
        """The seat that made the last bet or raise on this street."""
        st = self.street
        seats = [e["seat"] for e in self.hand.events if e["street"] == st and e["action"] in ("bet", "raise")]
        return seats[-1] if seats else None

    def situation(self) -> bots.Situation:
        lg = self.legal()
        return bots.Situation(
            street=self.state.street_index, to_call=lg["to_call"], pot=self.pot(),
            raises_this_street=self._raises_this_street(), can_raise=lg["can_raise"],
            opponents=self.n - len(self.hand.folded) - 1, shove_rate=self.shove_rate(self.bettor()),
        )

    def act(self, seat: int, action: str, amount: int | None = None) -> dict:
        """Apply one move. action is fold, check, call, or raise (amount = raise to)."""
        if self.actor != seat:
            raise ValueError("It's not that player's turn.")
        st, lg = self.state, self.legal()
        faced = self.situation()
        street = st.street_index
        max_bet_before = max(st.bets)
        if action == "fold":
            if not lg["can_fold"]:
                action = "check"  # folding when you can check is never right; treat it as a check
                st.check_or_call()
            else:
                st.fold()
                self.hand.folded.add(seat)
        elif action in ("check", "call"):
            action = "check" if lg["to_call"] == 0 else "call"
            amount = lg["to_call"] or None
            st.check_or_call()
        elif action == "raise":
            if not lg["can_raise"]:
                raise ValueError("Raising isn't allowed here.")
            if amount is None:
                raise ValueError("A raise needs an amount.")
            amount = max(lg["min_raise_to"], min(lg["max_raise_to"], int(amount)))
            st.complete_bet_or_raise_to(amount)
            action = "bet" if street > 0 and max_bet_before == 0 else "raise"
        else:
            raise ValueError(f"Unknown action: {action}")
        all_in = self.state.stacks[self._idx_of(seat)] == 0 and action != "fold"
        kind = {"fold": "fold", "check": "call", "call": "call"}.get(action, "raise")
        self.hand.decisions.append((seat, faced, kind))
        event = self._log(action, seat, street=street, amount=amount, all_in=all_in)
        self._sync_board()
        if not self.state.status:
            self._finish()
        return event

    def bot_move(self) -> dict:
        """Let the bot whose turn it is pick and make a move."""
        seat = self.actor
        style = bots.STYLES[self.seats[seat].style]
        sit = self.situation()
        s = strength(self.hand.hole[seat], tuple(self.hand.board))
        dist = bots.policy(style, s, sit)
        r = self.bot_rng.random()
        if r < dist["fold"]:
            choice = "fold"
        elif r < dist["fold"] + dist["call"]:
            choice = "call"
        else:
            choice = "raise"
        if choice == "raise":
            lg = self.legal()
            to = bots.raise_to(style, sit, max(self.state.bets), lg["min_raise_to"], lg["max_raise_to"])
            return self.act(seat, "raise", to)
        return self.act(seat, choice)

    def run_bots(self) -> list[dict]:
        """Play bot moves until it's the human's turn or the hand ends."""
        events = []
        while self.actor is not None and self.actor != HUMAN:
            events.append(self.bot_move())
        return events

    # ---- bookkeeping -------------------------------------------------------------
    def _log(self, action: str, seat: int | None, street: int, **extra) -> dict:
        event = {"hand": self.hand.number, "street": street, "action": action, "seat": seat,
                 "name": self.seats[seat].name if seat is not None else None, **extra}
        event = {k: v for k, v in event.items() if v is not None or k == "seat"}
        self.hand.events.append(event)
        return event

    def _sync_board(self) -> None:
        st = self.state
        while st.status and (st.can_burn_card() or st.can_deal_board()):
            if st.can_burn_card():
                st.burn_card(self.deck.pop())
            else:
                count = 3 if not st.board_cards else 1
                st.deal_board("".join(self.deck.pop() for _ in range(count)))
        board = [card_str(c) for cards in self.state.board_cards for c in cards]
        if len(board) > len(self.hand.board):
            self.hand.board = board
            if self.state.status:
                self._log("board", None, street=self.state.street_index, cards=board)

    def _finish(self) -> None:
        st = self.state
        payoffs = {self._seat_of(i): int(st.payoffs[i]) for i in range(self.n)}
        for i in range(self.n):
            self.seats[self._seat_of(i)].stack = int(st.stacks[i])
        for seat in {e["seat"] for e in self.hand.events if e.get("all_in") and e["action"] in ("bet", "raise")}:
            self.shove_hands[seat] += 1
        live = [s for s in range(self.n) if s not in self.hand.folded]
        showdown = len(live) > 1
        self.hand.result = {
            "payoffs": payoffs,
            "winners": [s for s, p in payoffs.items() if p > 0],
            "showdown": showdown,
            "shown": {s: list(self.hand.hole[s]) for s in live} if showdown else {},
            "board": self.hand.board,
            "made": {s: made_hand(self.hand.hole[s], self.hand.board) for s in live}
                    if showdown and len(self.hand.board) == 5 else {},
        }
        self._log("end", None, street=3 if showdown else (self.hand.events[-1]["street"]),
                  winners=self.hand.result["winners"])

    # ---- what a player may see ---------------------------------------------------
    def view(self, for_seat: int = HUMAN) -> dict:
        """The table as one player sees it. Other players' cards appear only at showdown."""
        h = self.hand
        over = h is None or h.result is not None
        seats = []
        for s, seat in enumerate(self.seats):
            idx = self._idx_of(s)
            cards = None
            if s == for_seat and h:
                cards = list(h.hole[s])
            elif over and h and h.result and s in h.result["shown"]:
                cards = h.result["shown"][s]
            seats.append({
                "seat": s, "name": seat.name, "is_human": seat.is_human,
                "style": None if (self.mystery or seat.is_human) else bots.STYLES[seat.style].label,
                "stack": int(self.state.stacks[idx]) if (self.state and not over) else seat.stack,
                "bet": int(self.state.bets[idx]) if (self.state and not over) else 0,
                "folded": bool(h and s in h.folded),
                "position": h.positions[s] if h else None,
                "cards": cards,
                "rebuys": seat.rebuys,
                # what the player holds, in words ("Pair of Queens · flush draw"): only on their own seat
                **({"label": hand_label(list(h.hole[s]), list(h.board))} if s == for_seat and h else {}),
            })
        return {
            "hand": h.number if h else 0,
            "street": STREETS[self.street] if self.street is not None else ("over" if h else "waiting"),
            "board": h.board if h else [],
            "pot": self.pot() if not over else 0,
            "button": self.button,
            "actor": self.actor,
            "seats": seats,
            "legal": self.legal() if self.actor == for_seat else None,
            "result": h.result if over and h else None,
            "big_blind": BIG_BLIND,
        }
