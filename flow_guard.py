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

Nothing here calls a model, so every rule can be tested directly.
"""

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal

import duckdb
from pydantic import BaseModel, Field

from poker.spot import TABLES, Spot

BLOCKED = {"hole_cards"}
ALLOWED = set(TABLES) - BLOCKED
COLUMNS = {f"{t}.{c.split()[0]}" for t in ALLOWED for c in TABLES[t][0].split(", ")}
MAX_ROWS = 40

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


def check_sql(sql: str) -> tuple[set[str], set[str]]:
    """Raise Refused unless this is one SELECT on allowed tables.

    Returns the tables it reads, and the output names it made up with AS (a renamed or
    computed column can't back a claim about the real column of that name).
    """
    if any(name in sql.lower() for name in BLOCKED):
        raise Refused("blocked source: hole_cards is hidden information")
    tree = json.loads(_parser.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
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
    return tables - ctes, renamed


@dataclass
class Query:
    id: str                      # q1, q2, ... in the order the coach asked
    sql: str
    rows: list[dict] = field(default_factory=list)
    tables: set[str] = field(default_factory=set)
    renamed: set[str] = field(default_factory=set)  # output names made up with AS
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

    def run(self, sql: str) -> Query:
        q = Query(id=f"q{len(self.queries) + 1}", sql=sql)
        self.queries.append(q)
        try:
            q.tables, q.renamed = check_sql(sql)
            cur = self.con.execute(sql)
            columns = [d[0] for d in cur.description]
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
MEANINGS = [
    _meaning("when called",
             r"\b(?:if|when|once) (?!you\b|i\b|we\b)[\w' ]{1,30}? calls?\b|\b(?:is|are|get|gets|if|when) called\b",
             "actions.equity_when_called",
             '"if they call" or "when called": only actions.equity_when_called. '
             "spot.equity_pct is against their whole range, not the hands that call."),
    _meaning("fold chance", rf"\bfolds?\b.*?{_PCT}|{_PCT}.*?\bfolds?\b", "fold_chance.fold_pct",
             "how often an opponent folds: only fold_chance.fold_pct."),
    _meaning("pot odds", r"\bpot odds\b|\bprice\b|\bbreak[- ]even\b", "spot.pot_odds_pct",
             '"pot odds", "price", or "break even": only spot.pot_odds_pct.'),
    _meaning("chance to win",
             rf"\bequity\b|\bchance (?:to win|of winning)\b|\bwins?\b.*?{_PCT}|{_PCT}.*?\bwins?\b",
             "spot.equity_pct equity.equity_pct actions.equity_when_called",
             "equity or chance to win: spot.equity_pct, equity.equity_pct, or actions.equity_when_called."),
    _meaning("expected gain", r"\b(?:gains?|earns?|expected (?:gain|value)|ev)\b", "actions.ev_bb",
             "what a move gains or its expected value: only actions.ev_bb."),
    _meaning("cost of a mistake", r"\b(?:lost|loses?|losing|gave up|gives? up)\b",
             "actions.bb_lost actions.ev_bb history.bb_lost",
             "what a move lost: actions.bb_lost, actions.ev_bb, or history.bb_lost."),
    _meaning("share of range", rf"{_PCT} of (?:his|her|their|its|the|\w+'s) range\b", "ranges.range_pct",
             '"N% of their range": only ranges.range_pct.'),
    _meaning("hand strength", rf"\bhand strength\b|\bbeats?\b.*?{_PCT} of (?:all |the |possible )*hands\b",
             "spot.hand_strength_pct", "how strong the hand is right now: only spot.hand_strength_pct."),
]


@dataclass(frozen=True)
class Problem:
    """One rule the coach's answer broke. `reason` is what the evals count by."""
    reason: str               # wrong_move, invented_number, wrong_column, spelled_number, overclaim, bad_citation
    detail: str               # the sentence the coach is shown on its retry
    claim: int | None = None  # which claim (0-based), or None for the move


def check_claim(ledger: Ledger, c: Claim) -> list[tuple[str, str]]:
    """(reason, detail) for every rule this claim breaks."""
    key = f"{c.table}.{c.column}".lower()
    if key not in COLUMNS:
        return [("bad_citation", f"{c.table}.{c.column} is not a column the coach may read.")]
    found = ledger.find(c.row_id)
    if not found:
        return [("bad_citation", f"Row {c.row_id} was not returned by any query.")]
    query, row = found
    if c.table.lower() not in query.tables:
        return [("bad_citation", f"Query {query.id} did not read the table {c.table}.")]
    if c.column not in row or c.column.lower() in query.renamed:
        return [("bad_citation", f"Row {c.row_id} has no column {c.column} selected under its own name. "
                                 "Don't rename or compute columns.")]
    cell = row[c.column]
    if isinstance(cell, bool) or not isinstance(cell, (int, float, Decimal)):
        return [("bad_citation", f"The cell {key} in row {c.row_id} is not a number.")]
    if not ledger.in_table(c.table, c.column, cell):
        return [("bad_citation", f"{cell} is not a value of {key}.")]

    problems = []
    text = _NOT_NUMBERS.sub(" ", c.text.replace(",", ""))
    extra = unsourced_numbers(c.text, numbers_in(row.values()))  # other cells of the row may give context
    if abs(float(cell) - c.value) > 0.005:  # one made-up number is reported once
        problems.append(("invented_number", f"value {c.value:g} is not the cell {key} in row {c.row_id}, which is {cell:g}."))
    elif extra:
        problems += [("invented_number", f"The number {n} is not in row {c.row_id}.") for n in extra]
    elif not any(matches(t, float(cell)) for t in _NUMBER.findall(text)):
        problems.append(("invented_number", f"The sentence does not state the cell's value {cell:g}."))

    said = [m for m in MEANINGS if m.pattern.search(c.text)]
    fits = frozenset.intersection(*(m.columns for m in said)) if said else {key}
    if key not in fits:
        names = " and ".join(f"'{m.name}'" for m in said)
        need = " or ".join(sorted(fits)) or "different columns, so split it into separate claims"
        problems.append(("wrong_column", f"The sentence is about {names}, which needs {need}, not {key}."))
    if c.column.endswith("_pct") and not re.search(_PCT, c.text, re.IGNORECASE):
        problems.append(("wrong_column", f"{key} is a percentage, so the sentence must say % after the number."))
    if c.column.endswith("_bb") and not re.search(r"\bbb\b|big blinds?", c.text, re.IGNORECASE):
        problems.append(("wrong_column", f"{key} is an amount in big blinds, so the sentence must say BB."))

    for phrase in spelled_numbers(c.text, ledger.labels()):
        problems.append(("spelled_number", f"'{phrase}' is a number written as words. Use the digits from the cell."))
    for phrase in _OVERCLAIMS.findall(c.text):
        problems.append(("overclaim", f"'{phrase}' claims more than the math shows. The numbers assume no more betting."))
    return problems


@dataclass
class Verdict:
    problems: list[Problem]
    move_ok: bool
    verified: list[int]  # indexes of the claims that broke no rule

    @property
    def clean(self) -> bool:
        return not self.problems


def check_advice(spot: Spot, ledger: Ledger, move: str, raise_to_bb: float | None, claims: list[Claim]) -> Verdict:
    """Check the move and every claim. Only verified claims may reach the player."""
    problems, verified = [], []
    move_ok = spot.is_best(move, raise_to_bb)
    if not move_ok:
        said = f"raise to {raise_to_bb} BB" if move == "raise" else move
        problems.append(Problem("wrong_move", f"'{said}' is not the best move in the actions table (rank 1)."))
    if not claims:
        problems.append(Problem("bad_citation", "There are no claims."))
    for i, c in enumerate(claims):
        found = check_claim(ledger, c)
        problems += [Problem(reason, f"Claim {i + 1}: {detail}", i) for reason, detail in found]
        if not found:
            verified.append(i)
    return Verdict(problems, move_ok, verified)
