"""Strict SQL safety validator, error detector, and auto-corrector.

Guarantees read-only SELECT execution to prevent SQL injection and unsafe operations,
while helping beginners identify and fix common SQL syntax, schema, and dialect errors.
"""

from __future__ import annotations

import re
from difflib import get_close_matches
from typing import Any

# Dangerous write/DDL/admin/system keywords that must NEVER execute
FORBIDDEN_KEYWORDS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "TRUNCATE",
    "CREATE",
    "REPLACE",
    "MERGE",
    "UPSERT",
    "GRANT",
    "REVOKE",
    "EXEC",
    "EXECUTE",
    "CALL",
    "DECLARE",
    "SET",
    "USE",
    "SHOW",
    "DESCRIBE",
    "EXPLAIN",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "REINDEX",
    "LOCK",
    "UNLOCK",
    "RENAME",
    "HANDLER",
    "LOAD",
    "OUTFILE",
    "DUMPFILE",
    "SHUTDOWN",
    "COPY",
}

FORBIDDEN_FUNCTIONS = (
    "SLEEP(",
    "BENCHMARK(",
    "WAITFOR",
    "PG_SLEEP(",
    "LOAD_FILE(",
    "SYS_EVAL(",
    "XP_CMDSHELL",
    "DBMS_PIPE",
)

RESTRICTED_SYSTEM_TABLES = (
    "mysql.user",
    "information_schema",
    "performance_schema",
    "pg_shadow",
    "pg_authid",
    "sqlite_master",
    "sqlite_schema",
)

COMMON_TYPOS = {
    "SELCT": "SELECT",
    "SELET": "SELECT",
    "SLECT": "SELECT",
    "FORM": "FROM",
    "FRMO": "FROM",
    "WEHRE": "WHERE",
    "WHER": "WHERE",
    "WHRE": "WHERE",
    "GROPU": "GROUP",
    "GOURP": "GROUP",
    "ORDR": "ORDER",
    "ODER": "ORDER",
    "HAVNG": "HAVING",
    "LIMTI": "LIMIT",
    "LMIT": "LIMIT",
    "JION": "JOIN",
    "DISINCT": "DISTINCT",
    "DISTNCT": "DISTINCT",
    "BETWEN": "BETWEEN",
    "INNR": "INNER",
    "LETF": "LEFT",
    "RIGTH": "RIGHT",
    "COUN": "COUNT",
    "VALUSE": "VALUES",
}

SQL_KEYWORDS = {
    "SELECT", "FROM", "WHERE", "JOIN", "INNER", "LEFT", "RIGHT", "FULL", "OUTER",
    "CROSS", "ON", "AND", "OR", "NOT", "IN", "IS", "NULL", "LIKE", "ILIKE",
    "BETWEEN", "GROUP", "BY", "HAVING", "ORDER", "ASC", "DESC", "LIMIT", "OFFSET",
    "AS", "DISTINCT", "UNION", "ALL", "CASE", "WHEN", "THEN", "ELSE", "END",
    "WITH", "CAST", "EXISTS", "TRUE", "FALSE", "COUNT", "SUM", "AVG", "MIN", "MAX",
    "COALESCE", "IFNULL", "NULLIF", "ROUND", "CONCAT", "UPPER", "LOWER", "LENGTH",
    "CHAR_LENGTH", "DATE_FORMAT", "TO_CHAR", "STRFTIME", "YEAR", "MONTH", "DAY",
    "NOW", "CURRENT_DATE", "CURRENT_TIMESTAMP", "SUBSTR", "SUBSTRING", "TRIM",
}

CLAUSE_KEYWORDS = (
    "FROM", "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "OFFSET", "UNION", "INTERSECT", "EXCEPT"
)


def strip_comments_and_strings(sql: str) -> str:
    """Replace SQL comments and quoted string literals with spaces preserving length."""
    result = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Single-line -- comment
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            result.append(" ")
            i += 2
            while i < n and sql[i] != "\n":
                result.append(" ")
                i += 1
        # Single-line # comment (MySQL)
        elif ch == "#":
            while i < n and sql[i] != "\n":
                result.append(" ")
                i += 1
        # Block /* ... */ comment
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            result.append("  ")
            i += 2
            while i < n and not (sql[i] == "*" and i + 1 < n and sql[i + 1] == "/"):
                result.append("\n" if sql[i] == "\n" else " ")
                i += 1
            if i < n:
                result.append("  ")
                i += 2
        # Single-quoted string literal
        elif ch == "'":
            result.append(" ")
            i += 1
            while i < n:
                if sql[i] == "'" and i + 1 < n and sql[i + 1] == "'":
                    result.append("  ")
                    i += 2
                elif sql[i] == "\\" and i + 1 < n:
                    result.append("  ")
                    i += 2
                elif sql[i] == "'":
                    result.append(" ")
                    i += 1
                    break
                else:
                    result.append(" ")
                    i += 1
        else:
            result.append(ch)
            i += 1
    return "".join(result)


def check_unclosed_quotes(sql: str) -> str | None:
    """Detect unbalanced single quotes, double quotes, or backticks."""
    in_single = False
    in_double = False
    in_backtick = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if in_single:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "'":
                if i + 1 < n and sql[i + 1] == "'":
                    i += 2
                    continue
                in_single = False
        elif in_double:
            if ch == '"':
                if i + 1 < n and sql[i + 1] == '"':
                    i += 2
                    continue
                in_double = False
        elif in_backtick:
            if ch == "`":
                in_backtick = False
        else:
            if ch == "-" and i + 1 < n and sql[i + 1] == "-":
                while i < n and sql[i] != "\n":
                    i += 1
                continue
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "`":
                in_backtick = True
        i += 1

    if in_single:
        return "Unclosed single quote (') detected in string literal."
    if in_double:
        return 'Unclosed double quote (") detected in identifier.'
    if in_backtick:
        return "Unclosed backtick (`) detected in identifier."
    return None


def _normalize_schema(schema: list[dict[str, Any]] | None) -> dict[str, set[str]]:
    """Convert frontend schema list into {table_lower: {col_lower, ...}}."""
    table_map: dict[str, set[str]] = {}
    if not schema:
        return table_map
    for table in schema:
        name = str(table.get("name", "")).strip().lower()
        if not name:
            continue
        cols = set()
        for col in table.get("columns", []):
            cname = str(col.get("name", "")).strip().lower()
            if cname:
                cols.add(cname)
        table_map[name] = cols
    return table_map


def _extract_tables_and_aliases(clean_sql: str) -> tuple[list[str], dict[str, str]]:
    """Extract referenced table names and aliases from FROM / JOIN clauses."""
    pattern = re.compile(
        r"\b(?:FROM|JOIN)\s+[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?",
        re.IGNORECASE,
    )
    tables: list[str] = []
    aliases: dict[str, str] = {}
    for match in pattern.finditer(clean_sql):
        tbl = match.group(1)
        alias = match.group(2)
        if tbl.upper() in SQL_KEYWORDS:
            continue
        tables.append(tbl)
        aliases[tbl.lower()] = tbl.lower()
        if alias and alias.upper() not in SQL_KEYWORDS:
            aliases[alias.lower()] = tbl.lower()
    return tables, aliases


def _extract_cte_names(clean_sql: str) -> set[str]:
    """Return CTE names defined via WITH cte_name AS (...)."""
    return {
        m.group(1).lower()
        for m in re.finditer(r"(?:\bWITH|,)\s+([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(", clean_sql, re.IGNORECASE)
    }


def is_safe_select(sql: str) -> tuple[bool, str | None]:
    """Verify strictly that a SQL string is a single safe read-only SELECT statement."""
    if not sql or not sql.strip():
        return False, "SQL query is empty."

    # Reject hidden stacked queries via comments before checking
    stripped_no_trailing = sql.strip()
    unquoted_issue = check_unclosed_quotes(stripped_no_trailing)
    if unquoted_issue:
        return False, unquoted_issue

    clean = strip_comments_and_strings(stripped_no_trailing).strip()
    if not clean:
        return False, "SQL query contains only comments or whitespace."

    # Detect multiple statements separated by semicolons
    semicolon_parts = [p.strip() for p in clean.split(";") if p.strip()]
    if len(semicolon_parts) > 1:
        return False, (
            "Multiple SQL statements detected. For security, only a single read-only "
            "SELECT statement is allowed at a time."
        )

    stmt = semicolon_parts[0]
    first_word_match = re.match(r"^\(*\s*([A-Za-z]+)", stmt)
    first_word = first_word_match.group(1).upper() if first_word_match else ""
    if first_word not in ("SELECT", "WITH"):
        return False, (
            f"Only read-only SELECT queries are permitted for execution "
            f"(detected '{first_word or 'unknown'}'). Modifying or administrative statements are blocked."
        )

    upper_clean = stmt.upper()
    tokens = set(re.findall(r"\b[A-Z_]+\b", upper_clean))
    blocked_found = sorted(tokens & FORBIDDEN_KEYWORDS)
    if blocked_found:
        return False, (
            f"Blocked unsafe SQL keyword(s): {', '.join(blocked_found)}. "
            "Only safe read-only SELECT queries are allowed."
        )

    for fn in FORBIDDEN_FUNCTIONS:
        if fn in upper_clean:
            return False, (
                f"Blocked potentially harmful SQL function: {fn.rstrip('(')}. "
                "Time-delay and system functions are not allowed."
            )

    lower_clean = stmt.lower()
    for sys_tbl in RESTRICTED_SYSTEM_TABLES:
        if sys_tbl in lower_clean:
            return False, f"Access to system metadata table '{sys_tbl}' is restricted."

    # Check for suspicious SQL injection comment truncation inside non-trivial queries
    if re.search(r"'\s*OR\s+1\s*=\s*1|'\s*OR\s+'1'\s*=\s*'1", stripped_no_trailing, re.IGNORECASE):
        return False, (
            "Potential SQL injection tautology pattern (OR 1=1) detected. "
            "Please use explicit, meaningful filter conditions."
        )

    return True, None


def auto_fix_sql(sql: str, dialect: str = "mysql", schema: list[dict[str, Any]] | None = None) -> tuple[str, list[str]]:
    """Attempt safe, deterministic auto-corrections on common SQL mistakes."""
    fixed = sql.strip()
    fixes: list[str] = []

    if not fixed:
        return fixed, fixes

    # 1. Remove duplicate semicolons
    if re.search(r";\s*;+", fixed):
        fixed = re.sub(r";\s*;+", ";", fixed)
        fixes.append("Removed duplicate semicolons.")

    # 2. Fix common keyword typos outside single-quoted strings
    parts = re.split(r"('(?:''|[^'])*')", fixed)
    typo_fixed = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            typo_fixed.append(part)
            continue
        new_part = part
        for bad, good in COMMON_TYPOS.items():
            pattern = re.compile(rf"\b{bad}\b", re.IGNORECASE)
            if pattern.search(new_part):
                new_part = pattern.sub(good, new_part)
                msg = f"Corrected typo '{bad}' → '{good}'."
                if msg not in fixes:
                    fixes.append(msg)
        typo_fixed.append(new_part)
    fixed = "".join(typo_fixed)

    # 3. Fix trailing commas before major clauses or closing paren
    new_fixed = re.sub(
        r",\s*(\b(?:FROM|WHERE|GROUP\s+BY|HAVING|ORDER\s+BY|LIMIT|OFFSET)\b)",
        r" \1",
        fixed,
        flags=re.IGNORECASE,
    )
    if new_fixed != fixed:
        fixed = new_fixed
        fixes.append("Removed trailing comma before SQL clause.")

    # 4. Fix = NULL / != NULL / <> NULL
    new_fixed = re.sub(r"(!=|<>)\s*NULL\b", "IS NOT NULL", fixed, flags=re.IGNORECASE)
    if new_fixed != fixed:
        fixed = new_fixed
        fixes.append("Replaced '!= NULL' / '<> NULL' with 'IS NOT NULL'.")

    new_fixed = re.sub(r"(?<![!<>])=\s*NULL\b", "IS NULL", fixed, flags=re.IGNORECASE)
    if new_fixed != fixed:
        fixed = new_fixed
        fixes.append("Replaced '= NULL' with 'IS NULL'.")

    # 5. Convert SELECT TOP N ... -> SELECT ... LIMIT N
    top_match = re.match(r"^\s*SELECT\s+(DISTINCT\s+)?TOP\s+(\d+)\s+(.+)$", fixed, re.IGNORECASE | re.DOTALL)
    if top_match:
        distinct = top_match.group(1) or ""
        limit_n = top_match.group(2)
        rest = top_match.group(3).rstrip(";").strip()
        if not re.search(r"\bLIMIT\s+\d+\b", rest, re.IGNORECASE):
            fixed = f"SELECT {distinct}{rest}\nLIMIT {limit_n};"
            fixes.append(f"Converted SQL Server 'TOP {limit_n}' syntax to '{dialect.upper()}' 'LIMIT {limit_n}'.")

    # 6. Dialect-specific function fixes
    if dialect == "mysql":
        if re.search(r"\bGETDATE\s*\(\s*\)", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bGETDATE\s*\(\s*\)", "NOW()", fixed, flags=re.IGNORECASE)
            fixes.append("Converted GETDATE() to MySQL NOW().")
        if re.search(r"\bNVL\s*\(", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bNVL\s*\(", "IFNULL(", fixed, flags=re.IGNORECASE)
            fixes.append("Converted NVL() to MySQL IFNULL().")
        if re.search(r"\bILIKE\b", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bILIKE\b", "LIKE", fixed, flags=re.IGNORECASE)
            fixes.append("Converted PostgreSQL ILIKE to MySQL LIKE (case-insensitive by default).")
        if re.search(r"\bLEN\s*\(", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bLEN\s*\(", "CHAR_LENGTH(", fixed, flags=re.IGNORECASE)
            fixes.append("Converted LEN() to MySQL CHAR_LENGTH().")
    elif dialect == "postgresql":
        if re.search(r"`([^`]+)`", fixed):
            fixed = re.sub(r"`([^`]+)`", r'"\1"', fixed)
            fixes.append("Converted MySQL backticks (`) to PostgreSQL double quotes (\").")
        if re.search(r"\bIFNULL\s*\(", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bIFNULL\s*\(", "COALESCE(", fixed, flags=re.IGNORECASE)
            fixes.append("Converted IFNULL() to PostgreSQL COALESCE().")
        if re.search(r"\bNVL\s*\(", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bNVL\s*\(", "COALESCE(", fixed, flags=re.IGNORECASE)
            fixes.append("Converted NVL() to PostgreSQL COALESCE().")
        if re.search(r"\bGETDATE\s*\(\s*\)", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bGETDATE\s*\(\s*\)", "NOW()", fixed, flags=re.IGNORECASE)
            fixes.append("Converted GETDATE() to PostgreSQL NOW().")
    elif dialect == "sqlite":
        if re.search(r"\bILIKE\b", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bILIKE\b", "LIKE", fixed, flags=re.IGNORECASE)
            fixes.append("Converted ILIKE to SQLite LIKE.")
        if re.search(r"\bNVL\s*\(", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bNVL\s*\(", "COALESCE(", fixed, flags=re.IGNORECASE)
            fixes.append("Converted NVL() to SQLite COALESCE().")
        if re.search(r"\bGETDATE\s*\(\s*\)", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bGETDATE\s*\(\s*\)", "CURRENT_TIMESTAMP", fixed, flags=re.IGNORECASE)
            fixes.append("Converted GETDATE() to SQLite CURRENT_TIMESTAMP.")
        if re.search(r"\bLEN\s*\(", fixed, re.IGNORECASE):
            fixed = re.sub(r"\bLEN\s*\(", "LENGTH(", fixed, flags=re.IGNORECASE)
            fixes.append("Converted LEN() to SQLite LENGTH().")

    # 7. Close unbalanced single quotes if there's an odd number at end
    quote_err = check_unclosed_quotes(fixed)
    if quote_err and "single quote" in quote_err:
        semicolon = ";" if fixed.endswith(";") else ""
        base = fixed[:-1] if semicolon else fixed
        fixed = f"{base}'{semicolon}"
        fixes.append("Closed missing single quote (').")

    # 8. Balance parentheses
    clean = strip_comments_and_strings(fixed)
    open_cnt = clean.count("(")
    close_cnt = clean.count(")")
    if open_cnt > close_cnt:
        diff = open_cnt - close_cnt
        semicolon = ";" if fixed.endswith(";") else ""
        base = fixed[:-1] if semicolon else fixed
        fixed = f"{base}{')' * diff}{semicolon}"
        fixes.append(f"Added {diff} missing closing parenthesis(es).")
    elif close_cnt > open_cnt:
        diff = close_cnt - open_cnt
        for _ in range(diff):
            idx = fixed.rfind(")")
            if idx != -1:
                fixed = fixed[:idx] + fixed[idx + 1:]
        fixes.append(f"Removed {diff} extra closing parenthesis(es).")

    # 9. Fuzzy-fix unknown table names if schema is provided
    table_map = _normalize_schema(schema)
    if table_map:
        clean_after = strip_comments_and_strings(fixed)
        ctes = _extract_cte_names(clean_after)
        tables, _ = _extract_tables_and_aliases(clean_after)
        known_tables = list(table_map.keys())
        for tbl in tables:
            low = tbl.lower()
            if low in table_map or low in ctes:
                continue
            matches = get_close_matches(low, known_tables, n=1, cutoff=0.72)
            if matches:
                fixed = re.sub(rf"\b{re.escape(tbl)}\b", matches[0], fixed)
                fixes.append(f"Corrected table name '{tbl}' → '{matches[0]}'.")

    # 10. Auto-add missing GROUP BY when mixing non-aggregated column + aggregate
    if re.search(r"\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\(", strip_comments_and_strings(fixed), re.IGNORECASE):
        if not re.search(r"\bGROUP\s+BY\b", strip_comments_and_strings(fixed), re.IGNORECASE):
            sel_match = re.match(r"^\s*SELECT\s+(?:DISTINCT\s+)?(.+?)\s+FROM\b", fixed, re.IGNORECASE | re.DOTALL)
            if sel_match:
                select_body = sel_match.group(1)
                non_agg_exprs = []
                for expr in _split_top_level_commas(select_body):
                    expr_clean = expr.strip()
                    if not re.search(r"\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\(", expr_clean, re.IGNORECASE):
                        # Strip alias (AS alias)
                        bare = re.sub(r"\s+AS\s+[`\"]?[A-Za-z_][A-Za-z0-9_]*[`\"]?\s*$", "", expr_clean, flags=re.IGNORECASE).strip()
                        if bare and bare != "*":
                            non_agg_exprs.append(bare)
                if non_agg_exprs:
                    group_clause = f"GROUP BY {', '.join(non_agg_exprs)}"
                    insert_match = re.search(r"\b(HAVING|ORDER\s+BY|LIMIT)\b", fixed, re.IGNORECASE)
                    if insert_match:
                        pos = insert_match.start()
                        fixed = fixed[:pos].rstrip() + f"\n{group_clause}\n" + fixed[pos:]
                    else:
                        sem = ";" if fixed.endswith(";") else ""
                        base = fixed[:-1].rstrip() if sem else fixed.rstrip()
                        fixed = f"{base}\n{group_clause}{sem}"
                    fixes.append(f"Added missing {group_clause}.")

    # 11. Ensure trailing semicolon for clean formatting
    if fixed and not fixed.endswith(";"):
        fixed += ";"
        fixes.append("Added missing trailing semicolon (;).")

    return fixed, fixes


def _split_top_level_commas(text: str) -> list[str]:
    """Split a comma-separated SQL list ignoring commas inside parentheses or quotes."""
    parts = []
    current = []
    depth = 0
    in_quote = False
    for ch in text:
        if ch == "'":
            in_quote = not in_quote
        elif not in_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                parts.append("".join(current))
                current = []
                continue
        current.append(ch)
    if current:
        parts.append("".join(current))
    return parts


def validate_sql(
    sql: str,
    dialect: str = "mysql",
    schema: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Analyze a SQL query for safety, syntax, schema, and dialect issues.

    Returns a structured report with errors, warnings, and a suggested auto-fixed query.
    """
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    dialect = (dialect or "mysql").lower()

    if not sql or not sql.strip():
        return {
            "valid": False,
            "safe": False,
            "errors": [{"code": "EMPTY", "message": "Please enter or generate a SQL query first."}],
            "warnings": [],
            "suggested_sql": "",
            "fixes": [],
        }

    # 1. Safety & injection check
    safe, safety_err = is_safe_select(sql)
    if not safe:
        errors.append({"code": "SECURITY", "message": safety_err or "Unsafe SQL detected."})

    # 2. Unclosed quotes / parentheses check
    quote_err = check_unclosed_quotes(sql)
    if quote_err and not any("quote" in e["message"].lower() for e in errors):
        errors.append({"code": "SYNTAX", "message": quote_err})

    clean = strip_comments_and_strings(sql)
    open_p, close_p = clean.count("("), clean.count(")")
    if open_p != close_p:
        errors.append({
            "code": "SYNTAX",
            "message": f"Mismatched parentheses: found {open_p} '(' and {close_p} ')'.",
        })

    # 3. Keyword typos
    for word in re.findall(r"\b[A-Za-z]+\b", clean):
        up = word.upper()
        if up in COMMON_TYPOS:
            errors.append({
                "code": "TYPO",
                "message": f"Possible SQL keyword typo: '{word}'. Did you mean '{COMMON_TYPOS[up]}'?",
            })

    # 4. Trailing comma before SQL clause
    if re.search(r",\s*\b(?:FROM|WHERE|GROUP\s+BY|HAVING|ORDER\s+BY|LIMIT|OFFSET)\b", clean, re.IGNORECASE):
        errors.append({
            "code": "SYNTAX",
            "message": "Trailing comma detected right before a SQL clause (e.g., FROM / WHERE).",
        })

    # 5. = NULL / != NULL
    if re.search(r"(!=|<>|=)\s*NULL\b", clean, re.IGNORECASE):
        warnings.append({
            "code": "BEST_PRACTICE",
            "message": "Comparing with '= NULL' or '!= NULL' never matches in SQL. Use 'IS NULL' or 'IS NOT NULL'.",
        })

    # 6. JOIN missing ON/USING
    for jm in re.finditer(r"\b(?:INNER|LEFT|RIGHT|FULL)?\s*JOIN\b([^,;]*)", clean, re.IGNORECASE):
        snippet = jm.group(1)
        if not re.search(r"\b(?:ON|USING)\b", snippet, re.IGNORECASE) and not re.search(r"\bCROSS\s+JOIN\b", jm.group(0), re.IGNORECASE):
            # Look ahead only to next clause
            if not re.search(r"\b(?:ON|USING)\b", clean[jm.start():jm.start() + 120], re.IGNORECASE):
                errors.append({
                    "code": "JOIN",
                    "message": "JOIN clause appears to be missing an 'ON' condition, which may cause a Cartesian product or syntax error.",
                })
                break

    # 7. GROUP BY check when aggregates + non-aggregates are mixed
    sel_match = re.match(r"^\s*SELECT\s+(?:DISTINCT\s+)?(.+?)\s+FROM\b", clean, re.IGNORECASE | re.DOTALL)
    if sel_match:
        select_body = sel_match.group(1)
        has_agg = bool(re.search(r"\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\(", select_body, re.IGNORECASE))
        if has_agg and not re.search(r"\bGROUP\s+BY\b", clean, re.IGNORECASE):
            exprs = _split_top_level_commas(select_body)
            non_aggs = [
                e.strip() for e in exprs
                if e.strip() and not re.search(r"\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\(", e, re.IGNORECASE)
            ]
            if non_aggs:
                errors.append({
                    "code": "GROUP_BY",
                    "message": (
                        "Query mixes aggregate functions with regular column(s) "
                        f"({', '.join(non_aggs[:3])}) without a GROUP BY clause."
                    ),
                })

    # 8. Dialect checks
    if re.search(r"\bSELECT\s+(?:DISTINCT\s+)?TOP\s+\d+\b", clean, re.IGNORECASE):
        warnings.append({
            "code": "DIALECT",
            "message": f"'SELECT TOP N' is SQL Server syntax. Use 'LIMIT N' for {dialect.upper()}.",
        })
    if dialect == "postgresql" and "`" in sql:
        warnings.append({
            "code": "DIALECT",
            "message": "Backticks (`) are MySQL syntax. PostgreSQL uses double quotes (\") for identifiers.",
        })
    if dialect == "mysql" and re.search(r"\bILIKE\b", clean, re.IGNORECASE):
        warnings.append({
            "code": "DIALECT",
            "message": "ILIKE is PostgreSQL syntax. MySQL uses LIKE (which is case-insensitive with default collations).",
        })
    if re.search(r"\b(?:GETDATE\s*\(\)|NVL\s*\(|LEN\s*\()", clean, re.IGNORECASE):
        warnings.append({
            "code": "DIALECT",
            "message": f"Detected non-{dialect.upper()} function (GETDATE/NVL/LEN). Auto-fix can translate it.",
        })

    # 9. Schema validation (unknown tables & qualified columns)
    table_map = _normalize_schema(schema)
    if table_map:
        ctes = _extract_cte_names(clean)
        tables, aliases = _extract_tables_and_aliases(clean)
        known_tables = list(table_map.keys())
        for tbl in tables:
            low = tbl.lower()
            if low not in table_map and low not in ctes:
                suggestion = get_close_matches(low, known_tables, n=1, cutoff=0.6)
                hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
                errors.append({
                    "code": "SCHEMA_TABLE",
                    "message": f"Unknown table '{tbl}' is not defined in the current schema.{hint}",
                })

        # Qualified column checks: alias.column
        for cm in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b", clean):
            qual, col = cm.group(1).lower(), cm.group(2).lower()
            if qual in aliases and col != "*":
                real_tbl = aliases[qual]
                if real_tbl in table_map and col not in table_map[real_tbl]:
                    col_list = list(table_map[real_tbl])
                    suggestion = get_close_matches(col, col_list, n=1, cutoff=0.6)
                    hint = f" Did you mean '{suggestion[0]}'?" if suggestion else ""
                    errors.append({
                        "code": "SCHEMA_COLUMN",
                        "message": f"Column '{col}' does not exist in table '{real_tbl}'.{hint}",
                    })

    # 10. Minor style suggestion: missing semicolon
    if sql.strip() and not sql.strip().endswith(";"):
        warnings.append({
            "code": "STYLE",
            "message": "Query does not end with a semicolon (;). Auto-fix can append it cleanly.",
        })

    suggested_sql, fixes = auto_fix_sql(sql, dialect=dialect, schema=schema)
    # Don't suggest replacing an unsafe non-SELECT query with a modified non-SELECT query
    if not safe:
        fixes = []
        suggested_sql = sql

    return {
        "valid": len(errors) == 0,
        "safe": safe,
        "errors": errors,
        "warnings": warnings,
        "suggested_sql": suggested_sql,
        "fixes": fixes,
    }
