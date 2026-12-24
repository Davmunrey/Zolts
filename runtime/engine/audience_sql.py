"""What a tenant's audience SQL may contain.

Row level security confines a query to one tenant by reading a setting,
`zolts.tenant_id`, and PostgreSQL lets any role change a setting. An audience
that called `set_config` therefore chose whose rows it read, and left the rest
of its transaction bound to that other tenant. Row level security is a boundary
only for SQL that cannot reach the setting, and keeping an audience away from
it is this module's whole job. ADR-077.

**It lists what is allowed rather than what is not.** A pattern looking for
`set_config` misses `U&"set\\005fconfig"`, and it misses `query_to_xml`, which
runs whatever string it is given. A function nobody listed is refused, so one
PostgreSQL adds next year is refused too.

**It reads tokens, not SQL.** Everything it has to decide is visible without a
grammar: a name directly before an opening parenthesis, a semicolon, and a
parenthesis that closes one the audience never opened. The last one matters
because the runtime wraps an audience in parentheses of its own.
"""

from __future__ import annotations

import re

#: Functions that only compute over the values they are handed. None of them
#: reads or writes a setting, runs a string as SQL, or reaches outside the row.
FUNCTIONS = frozenset("""
    abs age array_agg array_length array_position avg bool_and bool_or btrim
    cardinality ceil ceiling char_length coalesce concat concat_ws count
    cume_dist date date_bin date_part date_trunc dense_rank every
    first_value floor greatest initcap json_array_length json_typeof
    jsonb_array_elements jsonb_array_elements_text jsonb_array_length
    jsonb_each jsonb_each_text jsonb_exists jsonb_exists_all jsonb_exists_any
    jsonb_extract_path jsonb_extract_path_text jsonb_object_keys
    jsonb_path_exists jsonb_path_match jsonb_path_query jsonb_path_query_array
    jsonb_path_query_first jsonb_typeof lag last_value lead least left length
    lower ltrim make_date make_interval max min mod now ntile nullif
    percent_rank percentile_cont percentile_disc position power rank
    regexp_replace replace right round row_number rtrim split_part sqrt
    starts_with string_agg string_to_array strpos substr substring sum
    to_char to_date to_number to_timestamp trim trunc unnest upper
""".split())

#: Words that stand before a parenthesis without calling anything.
SYNTAX = frozenset("""
    all and any array as between by case cast cube distinct else except exists
    extract filter from group having ilike in intersect interval is join
    lateral like limit materialized not offset on or over row rollup select
    sets similar some then to union using values when where with within
    bit char character decimal float numeric time timestamp timestamptz varchar
    varying zone
""".split())

#: PostgreSQL's own lexical rules, to the character. Where this and the server
#: disagree about where a string or a comment ends, a call can hide in the gap:
#: a carriage return ends a line comment, any non-ASCII character may sit in a
#: name or a dollar tag, and only ASCII whitespace separates tokens.
_TOKEN = re.compile(r"""
      (?P<space>\s+)
    | (?P<line_comment>--[^\n\r]*)
    | (?P<block_comment>/\*)
    | (?P<escaped>(?:[eE]|[uU]&)(?=['"]))
    | (?P<string>'(?:[^']|'')*')
    | (?P<quoted>"(?:[^"]|"")*")
    | (?P<dollar>\$(?:[A-Za-z_\x80-\U0010ffff][\w\x80-\U0010ffff]*)?\$)
    | (?P<name>[A-Za-z_\x80-\U0010ffff][\w$\x80-\U0010ffff]*)
    | (?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
    | (?P<symbol>.)
""", re.VERBOSE | re.DOTALL | re.ASCII)

#: Schemas that describe the server and every session on it, not the tenant.
_SERVER = re.compile(r'"?(?:pg_|information_schema|zolts_internal)', re.IGNORECASE)


class RefusedSQL(ValueError):
    """The audience contains something its evaluation cannot allow."""


def check(sql: str) -> None:
    """Refuse SQL that could leave the parentheses or the tenant it runs in."""
    depth = 0
    # The last two tokens that mean anything, as (kind, text).
    before: tuple[str, str] = ("", "")
    earlier: tuple[str, str] = ("", "")
    position = 0
    while position < len(sql):
        match = _TOKEN.match(sql, position)
        kind, text = match.lastgroup, match.group()
        position = match.end()

        if kind in ("space", "line_comment"):
            continue
        if kind == "block_comment":
            position = _after_block_comment(sql, position)
            continue
        if kind in ("escaped", "dollar"):
            raise RefusedSQL(
                f"uses the quoting form {text!r}, whose content this check does "
                "not read. Write it as a plain quoted string or name")
        if text in ("'", '"'):
            raise RefusedSQL("has a quote that is never closed")
        if kind == "number" and re.match(r"""[A-Za-z_'"\x80-\U0010ffff]""", sql[position:]):
            raise RefusedSQL(f"runs {text} into the word after it. Put a space between them")
        if kind in ("name", "quoted") and _SERVER.match(text):
            raise RefusedSQL(f"names {text}, which describes the server rather than the tenant")
        if text == ";":
            raise RefusedSQL("contains a semicolon, and an audience is one query")
        if text == ")":
            depth -= 1
            if depth < 0:
                raise RefusedSQL("closes a parenthesis it never opened")
        if text == "(":
            depth += 1
            _check_call(before, earlier)
        earlier, before = before, (kind, text)
    if depth:
        raise RefusedSQL("opens a parenthesis it never closes")


def _check_call(before: tuple[str, str], earlier: tuple[str, str]) -> None:
    kind, text = before
    if kind == "quoted" or (kind == "name" and earlier[1] == "."):
        raise RefusedSQL(
            f"calls {text} by a quoted or qualified name. Write the function's "
            "name on its own")
    if kind == "name" and text.lower() not in FUNCTIONS | SYNTAX:
        raise RefusedSQL(
            f"calls {text}(), which is not one of the functions an audience may "
            "use. They are listed in runtime/engine/audience_sql.py")


def _after_block_comment(sql: str, position: int) -> int:
    """PostgreSQL nests block comments, so the first `*/` may not end one."""
    depth = 1
    for mark in re.compile(r"/\*|\*/").finditer(sql, position):
        depth += 1 if mark.group() == "/*" else -1
        if depth == 0:
            return mark.end()
    raise RefusedSQL("has a comment that is never closed")
