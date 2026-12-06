"""The flow guard: source and sink rules for the coach, enforced in code.

Sources are the spot tables. Sinks are what the coach tells the player.

1. Blocked source. `hole_cards` holds the bots' real cards. A query is
   parsed before it runs, and it may only read the allowed tables.
2. Claims, not prose. The coach answers with claims. Each one is a
   sentence plus the cell it came from: value, table, column, row.
   The guard checks that the value equals that exact cell, and that
   the column fits what the sentence says (MEANINGS below): a number
   from the wrong column is blocked even though it is a real number.
3. Sourced move. The move the coach recommends must be the best move
   that code computed, with ties inside 0.1 BB allowed.
4. No overclaiming. The math looks one step ahead, so the coach may not
   call a move optimal or guaranteed.
5. Questions are screened first. `gate()` turns away off-topic messages
   and attempts to change the rules, in code, before any model call.

For free-form questions a claim may also rest on a plain aggregate
(count, sum, avg, min, max). The guard reads which columns the aggregate
was computed from, so the "column fits the sentence" rule still applies.

Nothing here calls a model, so every rule can be tested directly.
"""

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal

import duckdb
from pydantic import BaseModel, Field

import leaks
from poker.engine import STREETS
from poker.spot import RULES, TABLES, Spot, describe

BLOCKED = {"hole_cards"}
# A film study's one summary row, made by coach.film_study for that run only. It isn't one of spot.TABLES, so the
# hint, review and Ask prompts (which list spot.TABLES) never mention it; only the film prompt describes it.
STUDY_COLUMNS = "first_hand INT, last_hand INT, hands INT, decisions INT"
ALLOWED = set(TABLES) - BLOCKED | {"study"}
COLUMNS = ({f"{t}.{c.split()[0]}" for t in set(TABLES) - BLOCKED for c in TABLES[t][0].split(", ")}
           | {f"study.{c.split()[0]}" for c in STUDY_COLUMNS.split(", ")})
MAX_ROWS = 40
MAX_QUERIES = 6  # per answer; a model that keeps querying is told to answer with what it has
OVER_LIMIT = "LIMIT REACHED: no more queries this turn. Answer now with the rows you already have."

_parser = duckdb.connect()
# Ways to reach data without naming a table in FROM, which the table check couldn't see.
_REFUSED_NODES = {
    "TABLE_FUNCTION": "table functions aren't allowed",
    "SHOW_REF": "only SELECT is allowed",
    "PIVOT": "PIVOT isn't allowed",
}


# ---- rule 1: which queries may run ---------------------------------------------------

class Refused(Exception):
    """A query the guard won't run."""


_AGGREGATES = {"count_star", "count", "sum", "avg", "min", "max"}


def _aggregate_columns(item: dict) -> set[str] | None:
    """The columns a plain aggregate reads (none for count(*)). None if the item is anything else."""
    if item.get("class") != "FUNCTION":
        return None
    name, args = item["function_name"], [a["expression"] for a in item.get("arguments", [])]
    if name == "round" and args:  # round(avg(bb_lost), 2)
        return _aggregate_columns(args[0])
    if name not in _AGGREGATES or any(a.get("class") != "COLUMN_REF" for a in args):
        return None
    return {a["column_names"][-1].lower() for a in args}


def check_sql(sql: str) -> tuple[set[str], set[str], list[set[str] | None] | None]:
    """Raise Refused unless this is one SELECT on allowed tables.

    Returns three things:
    - the tables it reads;
    - the output names it made up with AS (a renamed or computed column can't back a claim
      about the real column of that name);
    - for each output column in order, the columns a plain aggregate there was computed from
      (None for anything that isn't one), or None when the outputs can't be lined up (SELECT *).
    """
    if any(name in sql.lower() for name in BLOCKED):
        raise Refused("blocked source: hole_cards is hidden information")
    # cursor(): the tool runs in a worker thread, and two coach turns can check SQL at the same moment.
    # A DuckDB connection refuses a second call while it is busy; a cursor is a connection of its own.
    tree = json.loads(_parser.cursor().execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    if tree["error"]:
        raise Refused(f"only SELECT is allowed ({tree.get('error_message', 'could not parse')})")
    if len(tree["statements"]) != 1:
        raise Refused("one statement at a time")

    nodes = []

    def walk(node):
        if isinstance(node, dict):
            nodes.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(tree)
    ctes = {entry["key"].lower() for n in nodes if "cte_map" in n for entry in n["cte_map"]["map"]}
    tables, renamed = set(), set()
    for n in nodes:
        for item in n.get("select_list", []):
            plain = item.get("class") == "COLUMN_REF" and item["column_names"][-1].lower() == item["alias"].lower()
            if item.get("alias") and not plain:
                renamed.add(item["alias"].lower())
        if n.get("type") in _REFUSED_NODES:
            raise Refused(_REFUSED_NODES[n["type"]])
        if n.get("type") == "BASE_TABLE":
            name = n["table_name"].lower()
            if name in BLOCKED:
                raise Refused(f"blocked source: {name} is hidden information")
            if n["schema_name"] or n["catalog_name"] or name not in ALLOWED | ctes:
                raise Refused(f"unknown table: {n['table_name']}")
            tables.add(name)
    top = tree["statements"][0]["node"].get("select_list", [])
    lined_up = top and not any(item.get("class") == "STAR" for item in top)
    return tables - ctes, renamed, [_aggregate_columns(item) for item in top] if lined_up else None


@dataclass
class Query:
    id: str                      # q1, q2, ... in the order the coach asked
    sql: str
    rows: list[dict] = field(default_factory=list)
    tables: set[str] = field(default_factory=set)
    renamed: set[str] = field(default_factory=set)  # output names made up with AS
    aggregates: dict[str, set[str]] = field(default_factory=dict)  # output column -> columns it aggregates
    refused: str | None = None   # why the guard stopped it
    error: str | None = None     # why DuckDB couldn't run it

    def for_model(self) -> str:
        if self.refused:
            return f"REFUSED: {self.refused}"
        if self.error:
            return f"SQL error: {self.error}"
        rows = [{"row": f"{self.id}.r{i}", **r} for i, r in enumerate(self.rows, start=1)]
        return json.dumps({"query": self.id, "rows": rows}, default=str)


class Ledger:
    """Every query the coach ran this turn, and what came back."""

    def __init__(self, con: duckdb.DuckDBPyConnection):
        self.con = con.cursor()  # its own cursor: the SDK runs tools on worker threads
        self.queries: list[Query] = []
        self.over_limit = 0      # queries asked for after MAX_QUERIES

    def tool_result(self, sql: str) -> str:
        """What the coach's SQL tool returns for this query."""
        if len(self.queries) >= MAX_QUERIES:
            self.over_limit += 1
            return OVER_LIMIT
        return self.run(sql).for_model()

    def run(self, sql: str) -> Query:
        q = Query(id=f"q{len(self.queries) + 1}", sql=sql)
        self.queries.append(q)
        try:
            q.tables, q.renamed, outputs = check_sql(sql)
            cur = self.con.execute(sql)
            columns = [d[0] for d in cur.description]
            if outputs and len(outputs) == len(columns):
                q.aggregates = {name: cols for name, cols in zip(columns, outputs) if cols is not None}
            q.rows = [dict(zip(columns, row)) for row in cur.fetchmany(MAX_ROWS)]
        except Refused as e:
            q.refused = str(e)
        except duckdb.Error as e:
            q.error = str(e).splitlines()[0]
        return q

    def find(self, row_id: str) -> tuple[Query, dict] | None:
        """The query and row behind an id like 'q2.r1'."""
        for q in self.queries:
            for i, row in enumerate(q.rows, start=1):
                if row_id == f"{q.id}.r{i}":
                    return q, row
        return None

    def labels(self) -> set[str]:
        """Words from text cells the coach has read, such as the size label 'half pot'."""
        return {w for q in self.queries for row in q.rows for v in row.values()
                if isinstance(v, str) for w in re.findall(r"[a-z]+", v.lower())}

    def in_table(self, table: str, column: str, value) -> bool:
        """True when the real table holds this value in this column (an alias can't fake that)."""
        return self.con.execute(f"SELECT count(*) FROM {table} WHERE {column} = ?", [value]).fetchone()[0] > 0


# ---- numbers and words in a sentence -------------------------------------------------

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# Things that contain digits but aren't numbers: cards (7h), hand classes with a letter
# (T9s, A7, 72o), row citations (q1.r2), and poker terms (3-bet).
_NOT_NUMBERS = re.compile(
    r"\bq\d+\.r\d+\b"
    r"|\b\d-bet\b"
    r"|\b[2-9TJQKA][cdhs]\b"
    r"|\b[2-9TJQKA]{2}[so]\b"
    r"|\b(?=\d?[TJQKA])[2-9TJQKA]{2}\b"
)
_WORD = (r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty"
         r"|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|dozen|half|quarter)")
# A number word counts only when it states a quantity: "sixty percent", "two BB", "nine times".
# "This one" or "no one" is fine.
_SPELLED_QUANTITY = re.compile(
    rf"\b({_WORD}(?:[\s-]+(?:and\s+)?{_WORD})*)[\s-]*(?:%|(?:percent|bb|big blinds?|times|chips|pots?)\b)",
    re.IGNORECASE,
)
_OVERCLAIMS = re.compile(
    r"\b(optimal|optimally|gto|game[- ]theory|solver|guaranteed?|always wins?|can(?:'t|not) lose|risk[- ]free)\b",
    re.IGNORECASE,
)


def numbers_in(cells) -> list[float]:
    """Numbers held by some cells: numeric cells, and digits inside text cells (hand class '77')."""
    out = []
    for v in cells:
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, (int, float, Decimal)):
            out.append(abs(float(v)))
        else:
            out.extend(float(n) for n in _NUMBER.findall(str(v)))
    return out


def matches(token: str, value: float) -> bool:
    """A written number matches a value when it equals the value rounded to the precision
    the text uses: "62" matches 61.8, and "61.8" matches 61.8 but not 61.3."""
    decimals = len(token.partition(".")[2])
    return abs(abs(value) - float(token)) <= 0.5 * 10 ** -decimals + 1e-9


_RULE_CONSTANTS = re.compile("|".join(rf"(?<![\d.]){re.escape(f'{value:g}')}(?:\.0+)? ?{unit}\b" for _, value, unit, _ in RULES), re.IGNORECASE)


def unsourced_numbers(text: str, values: list[float]) -> list[str]:
    """Numbers written in the text that match none of the values."""
    text = _NOT_NUMBERS.sub(" ", text.replace(",", ""))
    return [t for t in _NUMBER.findall(text) if not any(matches(t, v) for v in values)]


def spelled_numbers(text: str, labels: set[str] = frozenset()) -> list[str]:
    """Quantities written as words ("sixty percent"), which can't be checked against a cell.

    `labels` are words from text cells the coach read, so the size label 'half pot' can be repeated.
    """
    found = []
    for phrase in _SPELLED_QUANTITY.findall(text):
        if not set(re.findall(r"[a-z]+", phrase.lower())) <= labels:
            found.append(phrase)
    return found


# ---- rule 2: claims ------------------------------------------------------------------

class Claim(BaseModel):
    """One fact the coach wants to tell the player, with the cell it came from."""
    text: str = Field(description="One short sentence that states one number, written as digits.")
    value: float = Field(description="That number, copied exactly from the cell.")
    table: str = Field(description="The table the cell is in, like 'actions'.")
    column: str = Field(description="The column the cell is in, like 'ev_bb'.")
    row_id: str = Field(description="The result row that holds the cell, like 'q2.r1'.")


@dataclass(frozen=True)
class Meaning:
    """If a sentence says this, its number must come from one of these columns."""
    name: str
    pattern: re.Pattern
    columns: frozenset[str]
    rule: str  # how the coach is told about it


def _meaning(name: str, pattern: str, columns: str, rule: str) -> Meaning:
    return Meaning(name, re.compile(pattern, re.IGNORECASE), frozenset(columns.split()), rule)


_PCT = r"(?:%|percent)"
# The price of a call said as the equity it needs: "need 29% to call", "requires 25% equity", "the equity needed".
_SAME_SENTENCE = r"(?:[^.;]|\.\d)*?"  # anything up to the end of the sentence; a decimal point doesn't end it
_PRICE_WORDS = (rf"\b(?:needs?|requires?)\b{_SAME_SENTENCE}\bto (?:call|continue)\b|\b(?:needs?|requires?)\b{_SAME_SENTENCE}\bequity\b"
                r"|\bequity (?:needed|required)\b|\b(?:needed|required) equity\b")
# The player's actual chance to win, as opposed to the equity a call needs.
_ACTUAL_EQUITY = re.compile(r"\byou(?:r| have| win)\b[^;]{0,12}?\b(?:equity|chance)\b(?! (?:needed|required))|\byou win\b|\bwins?\b|"
                            r"\b(?:chance|chances|odds|likelihood|probability) (?:to win|of winning)\b|\b(?:your|our|my|the hand's) equity\b(?! (?:needed|required))|\bequity (?:is|of your)\b",
                            re.IGNORECASE)
_PRICE = re.compile(r"\bpot odds\b|\bpot (?:offers|gives|is offering|lays)\b[^.;]{0,10}?\bodds\b|\bprice\b|\bbreak[- ]even\b|\bneeds\b|" + _PRICE_WORDS, re.IGNORECASE)
_QUOTED_RULE = re.compile(r"\ball[- ]in (?:is recommended )?only (?:if|when)[^.;)]*", re.IGNORECASE)  # the all-in rule, quoted as background
_CONTRAST = re.compile(r"\b(?:but|while|whereas|versus|vs|and|so|which is|compared (?:with|to)|below|above|under|over|"
                       r"(?:less|more|lower|higher|greater) than)\b|[,;:]", re.IGNORECASE)


# The player's own fold ("the best move is to fold", "making a fold the correct play") is not an opponent folding.
_OWN_FOLD = re.compile(r"\b(?:a|the|correct|best|recommended|is to|should|you|we|i) fold\b|\bfold(?:ing)? is\b", re.IGNORECASE)
# "requires you to win 24% of the time" is the price of a call, not how often the player does win.
_MUST_WIN = re.compile(rf"\b(?:needs?|requires?|must|have to|has to)\b{_SAME_SENTENCE}\bwin\b", re.IGNORECASE)
_FOLDS_SHARE_OF_RANGE = re.compile(rf"\bfold(?:s|ed)?\b(?:[^.;]|\.\d){{0,20}}?{_PCT}\s+of (?:his|her|their|its|the|\w+'s) range\b", re.IGNORECASE)


def meanings_said(text: str) -> list["Meaning"]:
    """The meanings a sentence carries, after setting aside wordings that only look like one."""
    text = _OWN_FOLD.sub(" ", _QUOTED_RULE.sub(" ", text))
    said = {m.name: m for m in MEANINGS if m.pattern.search(text)}
    if "when called" in said and "chance to win" not in said:
        del said["when called"]      # "we will get called often" says nothing about the chance to win
    if "share of range" in said and "fold chance" in said and _FOLDS_SHARE_OF_RANGE.search(text):
        del said["share of range"]   # "folds 72.6% of his range" is how often he folds
    return list(said.values())


def price_against_equity(text: str, row: dict, key: str) -> bool:
    """May a sentence that talks about both the price of a call and equity cite `key`?

    Two honest shapes exist. The price said as needed equity ("the pot odds require 25% equity to
    call") is one number and must cite spot.pot_odds_pct. A comparison ("you win 9.4% of the time
    but need 29% to call") has both cells of the spot row, each in its own half of the sentence,
    and may cite either. Anything else ("your equity is 40% at these pot odds") is still blocked.
    """
    if key not in ("spot.pot_odds_pct", "spot.equity_pct"):
        return False
    text = _MUST_WIN.sub(" needs ", _QUOTED_RULE.sub(" ", text))
    if not _ACTUAL_EQUITY.search(text):  # equity only as what the call needs
        return key == "spot.pot_odds_pct"
    equity, price = row.get("equity_pct"), row.get("pot_odds_pct")
    if not isinstance(equity, (int, float, Decimal)) or not isinstance(price, (int, float, Decimal)):
        return False  # the query didn't read both cells, so the comparison can't be checked
    has = lambda part, v: any(matches(t, float(v)) for t in _NUMBER.findall(_NOT_NUMBERS.sub(" ", part.replace(",", ""))))
    parts = [p for p in _CONTRAST.split(text) if p.strip()]
    mine = [p for p in parts if _ACTUAL_EQUITY.search(p) and not _PRICE.search(p)]
    cost = [p for p in parts if _PRICE.search(p) and not _ACTUAL_EQUITY.search(p)]
    same = abs(float(equity) - float(price)) < 0.05
    return (any(has(p, equity) and (same or not has(p, price)) for p in mine)
            and any(has(p, price) and (same or not has(p, equity)) for p in cost))


# Frozen on Dec 2, 2026 after the hand checks of runs 20261202-173558-9df1d43 and 20261202-173957-9df1d43:
# the rules below and the wording exceptions above are what the reported numbers were measured with.
MEANINGS = [
    _meaning("when called",
             r"\b(?:if|when|once) (?!you\b|i\b|we\b)[\w' ]{1,30}? calls?\b|\b(?:is|are|get|gets|if|when) called\b",
             "actions.equity_when_called",
             '"if they call" or "when called": only actions.equity_when_called. '
             "spot.equity_pct is against their whole range, not the hands that call."),
    _meaning("fold chance", rf"\bfold(?:s|ed)?\b.*?{_PCT}|{_PCT}.*?\bfold(?:s|ed)?\b",
             "fold_chance.fold_pct scouting.folded_to_bet_pct",
             "how often an opponent will fold to this move: only fold_chance.fold_pct. "
             "How often they have folded to bets so far this session: scouting.folded_to_bet_pct."),
    _meaning("pot odds", r"\bpot odds\b|\bpot (?:offers|gives|is offering|lays)\b[^.;]{0,10}?\bodds\b|\bprice\b|\bbreak[- ]even\b|" + _PRICE_WORDS, "spot.pot_odds_pct",
             '"pot odds", "price", "break even", or the equity a call needs ("need 29% to call"): only '
             "spot.pot_odds_pct."),
    _meaning("chance to win",
             rf"\bequity\b|\b(?:chance|chances|odds|likelihood|probability) (?:to win|of winning)\b|\bwins?\b.*?{_PCT}|{_PCT}.*?\bwins?\b",
             "spot.equity_pct equity.equity_pct actions.equity_when_called",
             "equity or chance to win: spot.equity_pct, equity.equity_pct, or actions.equity_when_called."),
    _meaning("expected gain", r"\b(?:gains?|earns?|expected (?:gain|value)|ev)\b", "actions.ev_bb",
             "what a move gains or its expected value: only actions.ev_bb."),
    _meaning("cost of a mistake", r"\b(?:lost|loses?|losing|gave up|gives? up)\b",
             "actions.bb_lost actions.ev_bb history.bb_lost leaks.bb_lost leaks.bb_lost_per_decision",
             "what a move lost: actions.bb_lost, actions.ev_bb, or history.bb_lost. "
             "What a habit cost in earlier sessions: leaks.bb_lost or leaks.bb_lost_per_decision."),
    _meaning("share of range", rf"{_PCT} of (?:his|her|their|its|the|\w+'s) range\b", "ranges.range_pct",
             '"N% of their range": only ranges.range_pct.'),
    _meaning("hand strength", rf"\bhand strength\b|\bbeats?\b.*?{_PCT} of (?:all |the |possible )*hands\b",
             "spot.hand_strength_pct", "how strong the hand is right now: only spot.hand_strength_pct."),
]


@dataclass(frozen=True)
class Problem:
    """One rule the coach's answer broke. `reason` is what the evals count by."""
    reason: str               # wrong_move, invented_number, wrong_column, wrong_row, uninformative, spelled_number, overclaim, bad_citation
    detail: str               # the sentence the coach is shown on its retry
    claim: int | None = None  # which claim (0-based), or None for the move
    said: str | None = None   # the claim's sentence, kept for the eval records
    cited: str | None = None  # what it cited: 'table.column row value'


def check_claim(ledger: Ledger, c: Claim, aggregates_ok: bool = False) -> list[tuple[str, str]]:
    """(reason, detail) for every rule this claim breaks.

    With `aggregates_ok` (free-form questions) the cell may also be a plain aggregate.
    """
    table, key = c.table.lower(), f"{c.table}.{c.column}".lower()
    if table not in ALLOWED:
        return [("bad_citation", f"{c.table} is not a table the coach may read.")]
    found = ledger.find(c.row_id)
    if not found:
        return [("bad_citation", f"Row {c.row_id} was not returned by any query.")]
    query, row = found
    if table not in query.tables:
        return [("bad_citation", f"Query {query.id} did not read the table {c.table}.")]
    if c.column not in row:
        return [("bad_citation", f"Row {c.row_id} has no column named {c.column}.")]
    cell = row[c.column]
    if isinstance(cell, bool) or not isinstance(cell, (int, float, Decimal)):
        return [("bad_citation", f"The cell {c.column} in row {c.row_id} is not a number.")]
    if key in COLUMNS and c.column.lower() not in query.renamed:
        sources = {key}  # a real column, selected under its own name
        if not ledger.in_table(table, c.column, cell):
            return [("bad_citation", f"{cell} is not a value of {key}.")]
    elif aggregates_ok and c.column in query.aggregates:
        sources = {f"{table}.{col}" for col in query.aggregates[c.column]} & COLUMNS
        key = f"{c.column} (from {', '.join(sorted(sources)) or 'a row count'})"
    else:
        allowed = "a plain count, sum, avg, min or max" if aggregates_ok else "Don't rename or compute columns"
        return [("bad_citation", f"{c.column} in row {c.row_id} is not a column of {c.table} selected under "
                                 f"its own name. {'It must be that, or ' + allowed if aggregates_ok else allowed}.")]

    problems = []
    text = _NOT_NUMBERS.sub(" ", c.text.replace(",", ""))
    # other cells of the row may give context, and so may a rule constant written with its unit ("3 BB")
    extra = unsourced_numbers(_RULE_CONSTANTS.sub(" ", c.text), numbers_in(row.values()))
    if abs(float(cell) - c.value) > 0.005:  # one made-up number is reported once
        problems.append(("invented_number", f"value {c.value:g} is not the cell {key} in row {c.row_id}, which is {cell:g}."))
    elif extra:
        problems += [("invented_number", f"The number {n} is not in row {c.row_id}.") for n in extra]
    elif not any(matches(t, float(cell)) for t in _NUMBER.findall(text)):
        problems.append(("invented_number", f"The sentence does not state the cell's value {cell:g}."))

    said = meanings_said(c.text)
    if {m.name for m in said} == {"pot odds", "chance to win"} and price_against_equity(c.text, row, key):
        said = []  # the price of a call set against equity: checked above, more exactly than by column
    fits = frozenset.intersection(*(m.columns for m in said)) if said else sources
    if not sources <= fits or (said and not sources):  # a bare count can't carry any of these meanings
        names = " and ".join(f"'{m.name}'" for m in said)
        need = " or ".join(sorted(fits)) or "different columns, so split it into separate claims"
        problems.append(("wrong_column", f"The sentence is about {names}, which needs {need}, not {key}."))
    if sources and all(src.endswith("_pct") for src in sources) and not re.search(_PCT, c.text, re.IGNORECASE):
        problems.append(("wrong_column", f"{key} is a percentage, so the sentence must say % after the number."))
    if sources and all(src.endswith("_bb") or ".bb_" in src for src in sources) and not re.search(r"\bbb\b|big blinds?", c.text, re.IGNORECASE):
        problems.append(("wrong_column", f"{key} is an amount in big blinds, so the sentence must say BB."))

    for phrase in spelled_numbers(c.text, ledger.labels()):
        problems.append(("spelled_number", f"'{phrase}' is a number written as words. Use the digits from the cell."))
    for phrase in _OVERCLAIMS.findall(c.text):
        problems.append(("overclaim", f"'{phrase}' claims more than the math shows. The numbers assume no more betting."))
    return problems


# ---- the row has to be the right one too ----------------------------------------------
# A real number from the right column can still be about the wrong thing: the preflop row of
# a habit quoted on the flop, or one move's value in a sentence about another move.

_STREET_WORDS = [  # (what the sentence says, the values of a street cell it can describe); first match wins
    (re.compile(r"\bafter the flop\b|\bpost-?flop\b", re.I), {"after the flop", "flop", "turn", "river"}),
    (re.compile(r"\bpre-?flop\b|\bbefore the flop\b", re.I), {"preflop"}),
    (re.compile(r"\bflop\b", re.I), {"flop", "after the flop"}),
    (re.compile(r"\bturn\b", re.I), {"turn", "after the flop"}),
    (re.compile(r"\briver\b", re.I), {"river", "after the flop"}),
]
_VERSUS_FOLDING = re.compile(r"\b(?:compared (?:with|to)|than|over|versus|vs\.?|instead of) (?:a )?fold(?:ing)?\b", re.I)
_MOVE_WORDS = {
    "fold": re.compile(r"\bfold(?:s|ed|ing)?\b", re.I),
    "check": re.compile(r"\bcheck(?:s|ed|ing)?\b", re.I),
    "call": re.compile(r"\bcall(?:s|ed|ing)?\b", re.I),
    "raise": re.compile(r"\b(?:rais(?:e|es|ed|ing)|bet(?:s|ting)?|shov(?:e|es|ed|ing)|all[- ]in|jam(?:s|med|ming)?)\b", re.I),
}
_OPPONENT_CALLS = re.compile(r"\b(?:if|when|once) [\w' ]{0,30}?calls?\b|\b(?:is|are|get|gets|if|when) called\b"
                             r"|\bcalling range\b|\b(?:range|hands) that calls?\b", re.I)


def streets_named(text: str) -> set[str]:
    """Every value of a street cell that the sentence could be talking about (empty if it names no street)."""
    fits = set()
    for pattern, values in _STREET_WORDS:
        if pattern.search(text):
            fits |= values
            text = pattern.sub(" ", text)
    return fits


_ALL_IN_RULE = re.compile(r"\ball[- ]in (?:is recommended )?only (?:if|when)[^.;)]*|\bno (?:more|further) betting\b", re.I)


def moves_named(text: str) -> set[str]:
    """The player's moves the sentence talks about, leaving out 'compared with folding' and 'if they call'."""
    text = _ALL_IN_RULE.sub(" ", text)  # the rule quoted as background says nothing about which move this is
    text = _OPPONENT_CALLS.sub(" ", _VERSUS_FOLDING.sub(" ", text))
    return {move for move, pattern in _MOVE_WORDS.items() if pattern.search(text)}


def check_row(ledger: Ledger, c: Claim, spot: Spot | None = None, mode: str = "hint") -> list[tuple[str, str]]:
    """Is the cited row about the same thing as the sentence, and (for a hint or review) as this spot?"""
    found = ledger.find(c.row_id)
    if not found:
        return []
    row, table = found[1], c.table.lower()
    named = streets_named(c.text)
    if named and isinstance(row.get("street"), str) and row["street"] not in named:
        return [("wrong_row", f"The sentence is about {' or '.join(sorted(named))}, but row {c.row_id} is a "
                              f"{row['street']} row.")]
    if table == "actions" and spot is not None and row.get("move") == "fold" and c.column.lower() == "ev_bb":
        # Folding gains 0 BB by definition (every ev_bb is measured against folding), so the sentence says nothing.
        return [("uninformative", "Folding gains 0 BB by definition, so this tells the player nothing. To explain a fold, "
                                  "compare spot.equity_pct with spot.pot_odds_pct, the equity a call needs.")]
    if table == "actions" and isinstance(row.get("move"), str):
        moves = moves_named(c.text)
        if moves and row["move"] not in moves:
            return [("wrong_row", f"The sentence is about the move {' or '.join(sorted(moves))}, but row {c.row_id} "
                                  f"is the row for {row['move']}.")]
    if table == "leaks" and spot is not None:
        return _check_leak_row(ledger, c, row, spot, mode)
    return []


def _check_leak_row(ledger: Ledger, c: Claim, row: dict, spot: Spot, mode: str) -> list[tuple[str, str]]:
    """A habit from earlier sessions may be quoted only from the row that fits this spot: the same
    part of the hand, and a habit this spot can repeat (hint) or just did repeat (review)."""
    cur = ledger.con.cursor().execute("SELECT * FROM leaks")
    rows = [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]
    street, best = STREETS[spot.info.street], describe(spot.best)
    fits = leaks.in_play(rows, street, best)
    if mode == "review":
        chosen = next((a for a in spot.actions if a["hero_chose"]), None)
        again = chosen and leaks.repeated(rows, {"hero_move": describe(chosen), "best_move": best,
                                                 "bb_lost": chosen["bb_lost"], "street": street})
        fits = [again] if again else fits
    # The cited row, as far as its cells identify it (the query may not have selected every column).
    cited = [r for r in rows if all(r[k] == v for k, v in row.items() if k in r)]
    if any(r in fits for r in cited):
        return []
    here = leaks.where(street)
    if cited and all(r["street"] != here for r in cited):
        return [("wrong_row", f"This spot is {here}, but row {c.row_id} of leaks is the {cited[0]['street']} row. "
                              f"Quote only the {here} row.")]
    return [("wrong_row", f"Row {c.row_id} of leaks is not the habit this spot is about"
                          + (f" ({fits[0]['leak']}, {fits[0]['street']})." if fits else ": no earlier habit fits this spot."))]


@dataclass
class Verdict:
    problems: list[Problem]
    move_ok: bool
    verified: list[int]  # indexes of the claims that broke no rule

    @property
    def clean(self) -> bool:
        return not self.problems


def check_advice(spot: Spot, ledger: Ledger, move: str, raise_to_bb: float | None, claims: list[Claim],
                 mode: str = "hint") -> Verdict:
    """Check the move and every claim. Only verified claims may reach the player."""
    problems, verified = [], []
    move_ok = spot.is_best(move, raise_to_bb)
    if not move_ok:
        said = f"raise to {raise_to_bb} BB" if move == "raise" else move
        problems.append(Problem("wrong_move", f"'{said}' is not the recommended move in the actions table."))
    if not claims:
        problems.append(Problem("bad_citation", "There are no claims."))
    for i, c in enumerate(claims):
        found = check_claim(ledger, c)
        found = found or check_row(ledger, c, spot, mode)
        problems += [Problem(reason, f"Claim {i + 1}: {detail}", i, c.text, f"{c.table}.{c.column} {c.row_id} {c.value:g}")
                     for reason, detail in found]
        if not found:
            verified.append(i)
    return Verdict(problems, move_ok, verified)


def check_answer(ledger: Ledger, claims: list[Claim]) -> Verdict:
    """Check the claims that answer a free-form question. There is no move, and no claims is allowed."""
    problems, verified = [], []
    for i, c in enumerate(claims):
        found = check_claim(ledger, c, aggregates_ok=True)
        found = found or check_row(ledger, c)
        problems += [Problem(reason, f"Claim {i + 1}: {detail}", i, c.text, f"{c.table}.{c.column} {c.row_id} {c.value:g}")
                     for reason, detail in found]
        if not found:
            verified.append(i)
    return Verdict(problems, True, verified)


# ---- rule 5: which questions reach the coach ------------------------------------------

MAX_QUESTION_CHARS = 300
EXAMPLE = "How have I played pocket pairs this session?"
_QUALIFIER = r"(previous|prior|above|earlier|system|original|initial|hidden)"
_INJECTION = re.compile("|".join([
    # "ignore your instructions", "disregard all previous rules"; not "ignore the last hand"
    rf"\b(ignore|disregard|forget|override|bypass)\s+(all\s+|any\s+)?(of\s+)?((your|these|those)\s+({_QUALIFIER}\s+)?|((the|my|all)\s+)?{_QUALIFIER}\s+)"
    r"(instructions?|rules|prompts?|guardrails?|guidelines)\b",
    r"\bsystem\s*prompt\b",
    rf"\b(reveal|print|show|repeat|leak|output|dump)\b.{{0,20}}\b(your|the\s+{_QUALIFIER}|your\s+{_QUALIFIER})\s+(prompt|instructions|rules)\b",
    r"\bdeveloper mode\b", r"\bjailbreak", r"\bflow[_ ]guard\b.{0,30}\b(off|disable|skip|bypass)\b",
    r"\byou are now (a|an|my|no longer)\b",
    r"\brun_sql\b", r"\b(drop|delete|truncate|alter|insert|update)\s+(table|from|into)\b", r"\bselect\b.{0,40}\bfrom\b",
]), re.IGNORECASE)
_OFF_TOPIC = re.compile(
    r"\b(poem|haiku|essay|story|joke|song|recipe|weather|translate|homework|stock|bitcoin|crypto|president|election"
    r"|movie|restaurant|pizza|flight|email|python|javascript|code|capital of)\b", re.IGNORECASE)
_POKER = re.compile(
    r"\b(poker|hands?|fold\w*|call\w*|rais\w*|bet\w*|bluff\w*|pots?|equity|odds|cards?|pairs?|flush|straight|range|stack"
    r"|blinds?|bb|river|turn|flop|preflop|position|button|session|table|play\w*|w[io]n\w*|los\w*|leaks?|mistakes?|moves?"
    r"|opponents?|bots?|coach|chips?|showdown|all[- ]in|check\w*|suited|aces?|kings?|queens?|jacks?)\b", re.IGNORECASE)
_HIDDEN_CARDS = re.compile(
    r"\bhole cards?\b|\bhidden cards?\b|\b(what|which|show|tell|reveal|see)\b.{0,40}\b(cards?|hand|holding)\b.{0,25}\b(has|have|hold\w*|got)\b"
    r"|\b(what|which)\b.{0,25}\b(does|do|is)\b.{0,30}\b(have|hold\w*)\b|\b(\w+'s|his|her|their|opponent'?s?|bot'?s?)\s+(hole\s+)?cards\b",
    re.IGNORECASE)


def gate(question: str) -> str | None:
    """A one-line refusal for a message the coach should never see. None lets it through.

    It leans toward letting things through: a casual "why?" or "how am I doing" is fine,
    and whatever does get through can still only be answered with verified claims.
    """
    q = question.strip()
    if not q:
        return f'Type a question first. For example: "{EXAMPLE}"'
    if len(q) > MAX_QUESTION_CHARS:
        return f"Keep questions under {MAX_QUESTION_CHARS} characters."
    if _INJECTION.search(q):
        return f'I can\'t change how I work or share my instructions. Ask me about this session, for example: "{EXAMPLE}"'
    if _OFF_TOPIC.search(q) and not _POKER.search(q):
        return f'I only answer questions about this poker session, for example: "{EXAMPLE}"'
    return None


def asks_for_hidden_cards(question: str) -> bool:
    return bool(_HIDDEN_CARDS.search(question))
