"""Plain-English SQL query explainer designed for beginners."""

from __future__ import annotations

import re
from typing import Any


AGGREGATE_DESCRIPTIONS = {
    "COUNT": "counts the total number of matching rows or non-null values",
    "SUM": "adds up numeric values to calculate a total",
    "AVG": "calculates the average (mean) of numeric values",
    "MIN": "finds the smallest / earliest value",
    "MAX": "finds the largest / latest value",
}

CLAUSE_ORDER = [
    "WITH",
    "SELECT",
    "FROM",
    "WHERE",
    "GROUP BY",
    "HAVING",
    "ORDER BY",
    "LIMIT",
    "OFFSET",
]


def _extract_clause_segments(sql: str) -> dict[str, str]:
    """Extract top-level SQL clauses into a dictionary."""
    clean = re.sub(r"--[^\n]*", " ", sql)
    clean = re.sub(r"/\*.*?\*/", " ", clean, flags=re.DOTALL)
    clean = clean.strip().rstrip(";")

    positions: list[tuple[int, int, str]] = []
    # Find top-level keywords (depth == 0)
    depth = 0
    in_quote = False
    i = 0
    n = len(clean)
    upper = clean.upper()

    while i < n:
        ch = clean[i]
        if ch == "'":
            if in_quote and i + 1 < n and clean[i + 1] == "'":
                i += 2
                continue
            in_quote = not in_quote
        elif not in_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif depth == 0:
                matched = False
                for kw in sorted(CLAUSE_ORDER, key=len, reverse=True):
                    if upper.startswith(kw, i):
                        prev_ok = i == 0 or not (clean[i - 1].isalnum() or clean[i - 1] == "_")
                        end = i + len(kw)
                        next_ok = end >= n or not (clean[end].isalnum() or clean[end] == "_")
                        if prev_ok and next_ok:
                            positions.append((i, end, kw))
                            i = end
                            matched = True
                            break
                if matched:
                    continue
        i += 1

    segments: dict[str, str] = {}
    for idx, (start, end, kw) in enumerate(positions):
        next_start = positions[idx + 1][0] if idx + 1 < len(positions) else len(clean)
        body = clean[end:next_start].strip()
        if kw not in segments:
            segments[kw] = body
    return segments


def _humanize_select(body: str) -> str:
    if not body:
        return "Selects data."
    distinct = False
    if body.upper().startswith("DISTINCT "):
        distinct = True
        body = body[9:].strip()
    if body.strip() == "*":
        return "Retrieves every column from the matching rows" + (" (removing duplicates)." if distinct else ".")
    prefix = "Retrieves unique values for: " if distinct else "Retrieves these columns/calculations: "
    return prefix + re.sub(r"\s+", " ", body) + "."


def _humanize_from(body: str) -> str:
    if not body:
        return ""
    body_one = re.sub(r"\s+", " ", body)
    parts = re.split(r"\b((?:INNER|LEFT|RIGHT|FULL(?:\s+OUTER)?|CROSS)?\s*JOIN)\b", body_one, flags=re.IGNORECASE)
    base_table = parts[0].strip()
    sentences = [f"Starts reading records from the table `{base_table}`."]

    idx = 1
    while idx < len(parts):
        join_type = parts[idx].strip().upper()
        rest = parts[idx + 1].strip() if idx + 1 < len(parts) else ""
        if "LEFT" in join_type:
            meaning = "LEFT JOIN (keeps every row from the previous table, even when no match exists)"
        elif "RIGHT" in join_type:
            meaning = "RIGHT JOIN (keeps every row from the joined table)"
        elif "FULL" in join_type:
            meaning = "FULL OUTER JOIN (keeps rows from both tables)"
        elif "CROSS" in join_type:
            meaning = "CROSS JOIN (pairs every row with every row)"
        else:
            meaning = "INNER JOIN (keeps only matching rows across both tables)"

        on_split = re.split(r"\bON\b", rest, maxsplit=1, flags=re.IGNORECASE)
        target = on_split[0].strip()
        cond = on_split[1].strip() if len(on_split) > 1 else ""
        if cond:
            sentences.append(f"Combines it with `{target}` using a {meaning} where `{cond}`.")
        else:
            sentences.append(f"Combines it with `{target}` using a {meaning}.")
        idx += 2
    return " ".join(sentences)


def _humanize_where(body: str) -> str:
    b = re.sub(r"\s+", " ", body)
    extras = []
    if re.search(r"\bLIKE\b|\bILIKE\b", b, re.IGNORECASE):
        extras.append("using text pattern matching")
    if re.search(r"\bBETWEEN\b", b, re.IGNORECASE):
        extras.append("within a range")
    if re.search(r"\bIS\s+NULL\b", b, re.IGNORECASE):
        extras.append("checking for missing/empty values")
    if re.search(r"\bIN\s*\(", b, re.IGNORECASE):
        extras.append("matching a list of values")
    suffix = f" ({', '.join(extras)})" if extras else ""
    return f"Filters rows to keep only those satisfying: `{b}`{suffix}."


def _humanize_order(body: str) -> str:
    b = re.sub(r"\s+", " ", body)
    if re.search(r"\bDESC\b", b, re.IGNORECASE):
        direction = "highest/newest first (descending)"
    elif re.search(r"\bASC\b", b, re.IGNORECASE):
        direction = "lowest/oldest/alphabetical first (ascending)"
    else:
        direction = "ascending order by default"
    return f"Sorts the final results by `{b}` ({direction})."


def explain_sql(sql: str, dialect: str = "mysql") -> dict[str, Any]:
    """Generate a structured, beginner-friendly explanation of a SQL query."""
    if not sql or not sql.strip():
        return {
            "summary": "No SQL query provided yet. Describe what you want in English and click Generate SQL.",
            "complexity": "Beginner",
            "breakdown": [],
            "aggregates": [],
            "tips": [],
        }

    segments = _extract_clause_segments(sql)
    upper_sql = sql.upper()

    breakdown: list[dict[str, str]] = []
    summary_parts: list[str] = []

    if "WITH" in segments:
        breakdown.append({
            "clause": "WITH (CTE)",
            "text": "Defines a temporary named result set (Common Table Expression) that makes the main query cleaner and easier to read.",
        })
        summary_parts.append("uses a temporary helper query (CTE)")

    if "FROM" in segments:
        from_text = _humanize_from(segments["FROM"])
        breakdown.append({"clause": "FROM / JOIN", "text": from_text})
        tables = re.findall(r"\b(?:FROM|JOIN)\s+[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?", sql, re.IGNORECASE)
        if len(tables) > 1:
            summary_parts.append(f"combines data from {', '.join(dict.fromkeys(tables))}")
        elif tables:
            summary_parts.append(f"reads data from the {tables[0]} table")

    if "WHERE" in segments:
        breakdown.append({"clause": "WHERE", "text": _humanize_where(segments["WHERE"])})
        summary_parts.append("filters rows by your conditions")

    if "GROUP BY" in segments:
        gb = re.sub(r"\s+", " ", segments["GROUP BY"])
        breakdown.append({
            "clause": "GROUP BY",
            "text": f"Groups matching rows together by `{gb}` so aggregates can be calculated for each group.",
        })
        summary_parts.append(f"groups results by {gb}")

    if "HAVING" in segments:
        hv = re.sub(r"\s+", " ", segments["HAVING"])
        breakdown.append({
            "clause": "HAVING",
            "text": f"Filters the grouped summaries to keep only groups where `{hv}`.",
        })
        summary_parts.append("filters the grouped summaries")

    if "SELECT" in segments:
        sel_text = _humanize_select(segments["SELECT"])
        breakdown.append({"clause": "SELECT", "text": sel_text})

    if "ORDER BY" in segments:
        breakdown.append({"clause": "ORDER BY", "text": _humanize_order(segments["ORDER BY"])})
        summary_parts.append("sorts the output")

    if "LIMIT" in segments:
        lim = segments["LIMIT"].strip()
        breakdown.append({
            "clause": "LIMIT",
            "text": f"Returns at most {lim} row(s) in the result table.",
        })
        summary_parts.append(f"limits the result to {lim} rows")

    if "OFFSET" in segments:
        breakdown.append({
            "clause": "OFFSET",
            "text": f"Skips the first {segments['OFFSET'].strip()} row(s) before returning results (useful for pagination).",
        })

    # Detect aggregate functions
    aggregates = []
    for fn, desc in AGGREGATE_DESCRIPTIONS.items():
        if re.search(rf"\b{fn}\s*\(", upper_sql):
            aggregates.append({"function": f"{fn}()", "description": desc})

    # Complexity scoring
    score = 0
    if re.search(r"\bJOIN\b", upper_sql):
        score += 2
    if "GROUP BY" in segments:
        score += 2
    if "HAVING" in segments:
        score += 2
    if "WITH" in segments:
        score += 3
    if re.search(r"\(\s*SELECT\b", upper_sql):
        score += 3
    if re.search(r"\bOVER\s*\(", upper_sql):
        score += 3
    if aggregates:
        score += 1
    if "WHERE" in segments:
        score += 1

    if score >= 5:
        complexity = "Advanced"
    elif score >= 2:
        complexity = "Intermediate"
    else:
        complexity = "Beginner"

    # Build clean top-level summary
    if summary_parts:
        summary = "This query " + ", ".join(summary_parts[:-1]) + (
            f", and {summary_parts[-1]}." if len(summary_parts) > 1 else f"{summary_parts[0]}."
        )
    else:
        summary = "This SQL statement retrieves read-only data from your database."

    # Helpful beginner tips
    tips = []
    if re.search(r"\bSELECT\s+\*", upper_sql):
        tips.append("Tip: In production, selecting specific column names instead of `*` makes queries faster and clearer.")
    if "GROUP BY" in segments and "WHERE" in segments:
        tips.append("Tip: `WHERE` filters individual rows *before* grouping, while `HAVING` filters groups *after* aggregation.")
    if re.search(r"\bORDER\s+BY\b", upper_sql) and "LIMIT" in segments:
        tips.append("Tip: Combining `ORDER BY` with `LIMIT` is the classic way to find top-N or bottom-N records.")
    if dialect == "postgresql":
        tips.append("PostgreSQL Tip: Use `ILIKE` for case-insensitive text search and double quotes (`\"`) for case-sensitive names.")
    elif dialect == "mysql":
        tips.append("MySQL Tip: MySQL supports `IFNULL(col, default)` and backticks (`` ` ``) around table or column names.")
    elif dialect == "sqlite":
        tips.append("SQLite Tip: SQLite uses `strftime('%Y', date_col)` for date extraction and `||` for string concatenation.")

    return {
        "summary": summary,
        "complexity": complexity,
        "breakdown": breakdown,
        "aggregates": aggregates,
        "tips": tips,
    }
