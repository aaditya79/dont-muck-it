"""Rule-based bots.

A bot's decision is a pure function: given its style, its hand strength
and the situation, `policy()` returns a probability for each move. The
table then draws one move from it. Keeping it pure matters later: the
spot builder can ask "if this bot held each hand in its range, how often
would it fold to a raise?" without ever seeing the bot's real cards.
"""

from dataclasses import dataclass
from math import log2

HEADS_UP_LIMP = 0.3    # with one opponent left and no raise yet, limp with far more hands than at a full table
OVERBET = 0.85         # how far a 64x-pot bet moves a bot from its usual calling rule to the big-bet rule
UNKNOWN_SHOVER = 0.10  # a player with no record is treated as moving all in with 10% of hands
CALL_SHARE = 0.55      # against someone who shoves a share r of hands, call with the top 0.55 * r


@dataclass(frozen=True)
class Style:
    key: str
    label: str
    blurb: str
    open_pct: float      # preflop: raise first in with the top (1 - open_pct) of hands
    limp_pct: float      # preflop: just call with hands above this when nobody raised
    defend: float        # strength needed to call a bet at zero price
    price_slope: float   # extra strength needed per unit of pot odds
    value: float         # strength that bets or raises for value
    bluff: float         # chance of betting or raising with a weak hand
    size: float          # bet size as a share of the pot


STYLES: dict[str, Style] = {
    s.key: s
    for s in [
        Style("tight", "Tight", "Plays few hands and bets them hard.",
              0.82, 0.90, 0.55, 0.60, 0.82, 0.03, 0.75),
        Style("loose", "Loose", "Plays lots of hands and likes to see flops.",
              0.50, 0.35, 0.35, 0.50, 0.75, 0.08, 0.60),
        Style("bluffer", "Bluffer", "Bets and raises often, with or without a hand.",
              0.55, 0.55, 0.40, 0.45, 0.70, 0.30, 0.90),
        Style("station", "Calling Station", "Calls almost everything and rarely raises.",
              0.70, 0.25, 0.20, 0.25, 0.90, 0.02, 0.50),
        Style("balanced", "Balanced", "Solid, mixes value bets with some bluffs.",
              0.72, 0.85, 0.45, 0.55, 0.78, 0.12, 0.66),
    ]
}


@dataclass(frozen=True)
class Situation:
    street: int           # 0 preflop, 1 flop, 2 turn, 3 river
    to_call: int          # chips needed to call (0 means a check is possible)
    pot: int              # all chips in the middle, including bets this street
    raises_this_street: int
    can_raise: bool
    opponents: int = 5        # other players still in the hand
    shove_rate: float = 0.0   # how often the player who made this bet has moved all in, in earlier hands


def policy(style: Style, s: float, sit: Situation) -> dict[str, float]:
    """Probability of 'fold', 'call' (or check), and 'raise' (or bet)."""
    raise_ok = sit.can_raise and sit.raises_this_street < 3

    def mix(raise_p: float, call_p: float) -> dict[str, float]:
        if not raise_ok:
            call_p, raise_p = call_p + raise_p, 0.0
        fold_p = max(0.0, 1.0 - raise_p - call_p)
        if sit.to_call == 0:  # never fold when checking is free
            call_p, fold_p = call_p + fold_p, 0.0
        return {"fold": round(fold_p, 4), "call": round(call_p, 4), "raise": round(raise_p, 4)}

    if sit.street == 0 and sit.raises_this_street == 0:
        # Nobody has raised yet (only the blinds are in).
        if s >= style.open_pct:
            return mix(1.0, 0.0)
        # Heads-up (or blind against blind) folding the small blind gives the pot away, so limp wider.
        if s >= style.limp_pct * (HEADS_UP_LIMP if sit.opponents == 1 else 1.0):
            return mix(style.bluff, 1.0 - style.bluff)
        return mix(style.bluff * 0.5, 0.0)

    if sit.to_call == 0:
        # Checked to us after the flop: bet good hands, sometimes bluff.
        if s >= style.value:
            return mix(0.85, 0.15)
        return mix(style.bluff, 1.0 - style.bluff)

    need = strength_needed(style, sit)
    if s >= max(style.value, need + 0.15):
        return mix(0.6, 0.4)
    if s >= need:
        return mix(0.0, 1.0)
    # Too weak to call: fold, or sometimes raise as a bluff. If raising isn't possible, fold.
    return mix(style.bluff * 0.5, 0.0) if raise_ok else mix(0.0, 0.0)


def strength_needed(style: Style, sit: Situation) -> float:
    """How strong a hand has to be to call this bet."""
    price = sit.to_call / (sit.pot + sit.to_call)  # share of the final pot we put in
    need = style.defend + style.price_slope * price
    # Price alone can't tell a pot-size bet from a 100 BB shove into 1.5 BB: it is 0.33 for one
    # and 0.49 for the other. So for a bet bigger than the pot, the bot also asks who is betting.
    # Against a player who rarely moves all in, only the best hands call. Against one who does it
    # all the time, about half of all hands call, so shoving every hand loses.
    size = sit.to_call / max(sit.pot - sit.to_call, 1)  # the bet in pots
    if size > 1:
        big_bet_need = 1 - CALL_SHARE * max(sit.shove_rate, UNKNOWN_SHOVER)
        need += (big_bet_need - need) * OVERBET * min(1.0, log2(size) / 6)
    return need


def raise_to(style: Style, sit: Situation, current_max_bet: int, min_to: int, max_to: int) -> int:
    """Pot-fraction sizing, clamped to what the rules allow."""
    target = current_max_bet + sit.to_call + style.size * (sit.pot + sit.to_call)
    if sit.street == 0 and sit.raises_this_street == 0:
        target = 3 * current_max_bet  # standard open: 3 big blinds
    target = int(round(target / 50) * 50)
    target = max(min_to, min(max_to, target))
    if max_to - target < 0.25 * max_to:  # almost everything: just go all in
        target = max_to
    return target
