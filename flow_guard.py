"""The flow guard: source and sink rules for the coach, enforced in code.

Sources are the spot tables. Sinks are what the coach tells the player.

1. Blocked source. `hole_cards` holds the bots' real cards. A query is
   parsed before it runs, and it may only read the allowed tables.
2. Sourced numbers. Every number in the coach's message must match a
   value in a query result from this turn (the ledger). Numbers must be
   written as digits: a spelled-out number can't be checked, so it is
   rejected.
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

from poker.spot import TABLES, Spot

BLOCKED = {"hole_cards"}
ALLOWED = set(TABLES) - BLOCKED
MAX_ROWS = 40

_parser = duckdb.connect()
# Ways to reach data without naming a table in FROM, which the table check couldn't see.
_REFUSED_NODES = {
    "TABLE_FUNCTION": "table functions aren't allowed",
    "SHOW_REF": "only SELECT is allowed",
    "PIVOT": "PIVOT isn't allowed",
}


class Refused(Exception):
    """A query the guard won't run."""


def check_sql(sql: str) -> None:
    """Raise Refused unless this is one SELECT that reads only allowed tables."""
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
    for n in nodes:
        if n.get("type") in _REFUSED_NODES:
            raise Refused(_REFUSED_NODES[n["type"]])
        if n.get("type") == "BASE_TABLE":
            name = n["table_name"].lower()
            if name in BLOCKED:
                raise Refused(f"blocked source: {name} is hidden information")
            if n["schema_name"] or n["catalog_name"] or name not in ALLOWED | ctes:
                raise Refused(f"unknown table: {n['table_name']}")


@dataclass
class Query:
    id: str                      # q1, q2, ... in the order the coach asked
    sql: str
    rows: list[dict] = field(default_factory=list)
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
        self.con = con
        self.queries: list[Query] = []

    def run(self, sql: str) -> Query:
        q = Query(id=f"q{len(self.queries) + 1}", sql=sql)
        self.queries.append(q)
        try:
            check_sql(sql)
            cur = self.con.execute(sql)
            columns = [d[0] for d in cur.description]
            q.rows = [dict(zip(columns, row)) for row in cur.fetchmany(MAX_ROWS)]
        except Refused as e:
            q.refused = str(e)
        except duckdb.Error as e:
            q.error = str(e).splitlines()[0]
        return q

    def row_ids(self) -> set[str]:
        return {f"{q.id}.r{i}" for q in self.queries for i in range(1, len(q.rows) + 1)}

    def values(self) -> list[float]:
        """Every number the coach has seen: numeric cells, and numbers inside text cells."""
        out = []
        for q in self.queries:
            for row in q.rows:
                for v in row.values():
                    if isinstance(v, bool) or v is None:
                        continue
                    if isinstance(v, (int, float, Decimal)):
                        out.append(abs(float(v)))
                    else:
                        out.extend(abs(float(n)) for n in _NUMBER.findall(str(v)))
        return out

    def words(self) -> set[str]:
        """Words in text cells, so the coach can repeat a label like 'half pot'."""
        return {w for q in self.queries for row in q.rows for v in row.values()
                if isinstance(v, str) for w in re.findall(r"[a-z]+", v.lower())}


# ---- numbers in the coach's words -----------------------------------------------------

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
_NUMBER_WORDS = re.compile(
    r"\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty"
    r"|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|dozen|half|quarter)\b",
    re.IGNORECASE,
)
_OVERCLAIMS = re.compile(
    r"\b(optimal|optimally|gto|game[- ]theory|solver|guaranteed?|always wins?|can(?:'t|not) lose|risk[- ]free)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Problem:
    """One rule the coach's answer broke. `reason` is what the evals count by."""
    reason: str   # wrong_move, invented_number, spelled_number, overclaim, or bad_citation
    detail: str   # the sentence the coach is shown on its retry


def unsourced_numbers(text: str, ledger: Ledger) -> list[str]:
    """Numbers in the text that match no value in this turn's query results.

    A number matches a value when it equals the value rounded to the precision the
    text uses: "62%" matches 61.8, and "61.8" matches 61.8 but not 61.3.
    """
    text = _NOT_NUMBERS.sub(" ", text.replace(",", ""))
    values = ledger.values()
    missing = []
    for token in _NUMBER.findall(text):
        decimals = len(token.partition(".")[2])
        slack = 0.5 * 10 ** -decimals + 1e-9
        if not any(abs(v - float(token)) <= slack for v in values):
            missing.append(token)
    return missing


def spelled_numbers(text: str, ledger: Ledger) -> list[str]:
    """Numbers written as words ("sixty", "one", "half"), which the digit check can't verify.

    A word is fine only when a query result contains it, as in the size label 'half pot'.
    """
    allowed = ledger.words()
    return [w for w in _NUMBER_WORDS.findall(text) if w.lower() not in allowed]


def check_advice(spot: Spot, ledger: Ledger, move: str, raise_to_bb: float | None,
                 text: str, cited_rows: list[str]) -> list[Problem]:
    """Every rule the coach's answer broke. An empty list means it may reach the player."""
    problems = []
    if not spot.is_best(move, raise_to_bb):
        said = f"raise to {raise_to_bb} BB" if move == "raise" else move
        problems.append(Problem("wrong_move", f"'{said}' is not the best move in the actions table (rank 1)."))
    for n in unsourced_numbers(text, ledger):
        problems.append(Problem("invented_number", f"The number {n} is not in any query result from this turn."))
    for w in spelled_numbers(text, ledger):
        problems.append(Problem("spelled_number", f"'{w}' is a number written as a word. Use digits from a query result."))
    for phrase in _OVERCLAIMS.findall(text):
        problems.append(Problem("overclaim", f"'{phrase}' claims more than the math shows. The numbers assume no more betting."))
    known = ledger.row_ids()
    if not cited_rows:
        problems.append(Problem("bad_citation", "No rows were cited."))
    for ref in cited_rows:
        if ref not in known:
            problems.append(Problem("bad_citation", f"Cited row {ref} was not returned by any query."))
    return problems
