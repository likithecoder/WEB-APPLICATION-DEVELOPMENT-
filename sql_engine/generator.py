"""AI + Smart Schema-Aware Local SQL Query Generator.

Uses Google Gemini or an OpenAI-compatible LLM API when configured via environment
variables, and gracefully falls back to a deterministic, schema-aware NLP-to-SQL
engine so the application works out-of-the-box with zero API keys.
"""

from __future__ import annotations

import json
import re
from collections import deque
from typing import Any

import requests

from config import Config
from sql_engine.validator import is_safe_select


# ---------------------------------------------------------------------------
# Schema formatting helpers
# ---------------------------------------------------------------------------

def _format_schema_for_prompt(schema: list[dict[str, Any]]) -> str:
    """Serialize user schema list cleanly for LLM system prompts."""
    lines = []
    for tbl in schema:
        tname = tbl.get("name", "").strip()
        if not tname:
            continue
        col_strs = []
        for col in tbl.get("columns", []):
            cname = col.get("name", "").strip()
            ctype = col.get("type", "VARCHAR(100)").strip()
            flags = []
            if col.get("primary_key"):
                flags.append("PK")
            if col.get("foreign_key"):
                flags.append(f"FK -> {col['foreign_key']}")
            flag_str = f" [{', '.join(flags)}]" if flags else ""
            col_strs.append(f"  - {cname} ({ctype}){flag_str}")
        lines.append(f"Table `{tname}`:\n" + "\n".join(col_strs))
    return "\n\n".join(lines)


def _extract_sql_from_llm(text: str) -> tuple[str, str]:
    """Parse JSON or fenced SQL block from LLM response text."""
    raw = text.strip()
    # Try strict JSON parse first
    json_match = re.search(r"\{.*\}", raw, re.DOTALL)
    if json_match:
        try:
            data = json.loads(json_match.group(0))
            sql = str(data.get("sql", "")).strip()
            explanation = str(data.get("explanation", "")).strip()
            if sql:
                return sql, explanation
        except json.JSONDecodeError:
            pass

    # Fallback: extract ```sql ... ``` fenced block
    fence_match = re.search(r"```(?:sql)?\s*(.*?)\s*```", raw, re.IGNORECASE | re.DOTALL)
    if fence_match:
        sql = fence_match.group(1).strip()
        explanation = re.sub(r"```(?:sql)?.*?```", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
        return sql, explanation

    return raw, ""


def _build_llm_prompts(prompt: str, dialect: str, schema: list[dict[str, Any]]) -> tuple[str, str]:
    schema_text = _format_schema_for_prompt(schema)
    dialect_notes = {
        "mysql": "Use standard MySQL 8 syntax (LIMIT, IFNULL, DATE_FORMAT, NOW(), backticks only if needed).",
        "postgresql": "Use standard PostgreSQL syntax (LIMIT, COALESCE, TO_CHAR, ILIKE, double quotes only if needed).",
        "sqlite": "Use standard SQLite syntax (LIMIT, COALESCE, strftime, || for concatenation).",
    }.get(dialect, "Use clean ANSI/MySQL SELECT syntax.")

    system_msg = (
        "You are an expert SQL assistant. Convert the user's English request into ONE safe, "
        "read-only SELECT query strictly matching the provided table schema.\n"
        f"Target SQL dialect: {dialect.upper()}. {dialect_notes}\n"
        "Rules:\n"
        "1. Output ONLY a single SELECT or WITH ... SELECT query. Never write INSERT/UPDATE/DELETE/DROP/ALTER.\n"
        "2. Use ONLY tables and columns from the schema below.\n"
        "3. Use clear aliases, proper JOIN ... ON conditions, GROUP BY, HAVING, and ORDER BY when needed.\n"
        "4. Respond strictly as JSON with keys: {\"sql\": \"...\", \"explanation\": \"...\"}.\n\n"
        f"Database Schema:\n{schema_text}"
    )
    return system_msg, prompt.strip()


# ---------------------------------------------------------------------------
# External LLM API callers
# ---------------------------------------------------------------------------

def _call_gemini(prompt: str, dialect: str, schema: list[dict[str, Any]]) -> tuple[str, str]:
    system_msg, user_msg = _build_llm_prompts(prompt, dialect, schema)
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{Config.GEMINI_MODEL}:generateContent"
    )
    payload = {
        "system_instruction": {"parts": [{"text": system_msg}]},
        "contents": [{"role": "user", "parts": [{"text": user_msg}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 600},
    }
    resp = requests.post(
        url,
        params={"key": Config.GEMINI_API_KEY},
        json=payload,
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return _extract_sql_from_llm(text)


def _call_openai(prompt: str, dialect: str, schema: list[dict[str, Any]]) -> tuple[str, str]:
    system_msg, user_msg = _build_llm_prompts(prompt, dialect, schema)
    url = f"{Config.OPENAI_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {Config.OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": Config.OPENAI_MODEL,
        "temperature": 0.1,
        "max_tokens": 600,
        "messages": [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    text = data["choices"][0]["message"]["content"]
    return _extract_sql_from_llm(text)


# ---------------------------------------------------------------------------
# Smart Deterministic Schema-Aware Local NLP -> SQL Engine
# ---------------------------------------------------------------------------

def _singularize(word: str) -> str:
    w = word.lower()
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("ses") and len(w) > 4:
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _build_fk_graph(schema: list[dict[str, Any]]) -> dict[str, list[tuple[str, str, str]]]:
    """Build undirected join adjacency graph: table -> [(neighbor, left_col, right_col)]."""
    graph: dict[str, list[tuple[str, str, str]]] = {}
    table_names = {t["name"].lower(): t["name"] for t in schema if t.get("name")}
    for tbl in schema:
        tname = tbl["name"]
        graph.setdefault(tname, [])
        for col in tbl.get("columns", []):
            fk = str(col.get("foreign_key", "")).strip()
            if fk and "." in fk:
                ref_tbl_raw, ref_col = fk.split(".", 1)
                ref_tbl = table_names.get(ref_tbl_raw.lower())
                if ref_tbl:
                    graph.setdefault(ref_tbl, [])
                    edge_a = (ref_tbl, col["name"], ref_col)
                    edge_b = (tname, ref_col, col["name"])
                    if edge_a not in graph[tname]:
                        graph[tname].append(edge_a)
                    if edge_b not in graph[ref_tbl]:
                        graph[ref_tbl].append(edge_b)

    # Heuristic fallback: infer FK from column names ending with _id (e.g. customer_id -> customers.id)
    for tbl in schema:
        tname = tbl["name"]
        for col in tbl.get("columns", []):
            cname = col["name"].lower()
            if cname.endswith("_id") and cname != "manager_id":
                base = cname[:-3]
                for cand_low, cand_real in table_names.items():
                    if _singularize(cand_low) == _singularize(base) and cand_real != tname:
                        edge_a = (cand_real, col["name"], "id")
                        edge_b = (tname, "id", col["name"])
                        if edge_a not in graph[tname]:
                            graph[tname].append(edge_a)
                        if edge_b not in graph[cand_real]:
                            graph[cand_real].append(edge_b)
    return graph


def _find_join_path(
    graph: dict[str, list[tuple[str, str, str]]],
    start: str,
    target: str,
) -> list[tuple[str, str, str, str]]:
    """BFS shortest path returning list of (from_table, from_col, to_table, to_col)."""
    if start == target:
        return []
    queue: deque[tuple[str, list[tuple[str, str, str, str]]]] = deque([(start, [])])
    visited = {start}
    while queue:
        curr, path = queue.popleft()
        for nbr, lcol, rcol in graph.get(curr, []):
            if nbr in visited:
                continue
            new_path = path + [(curr, lcol, nbr, rcol)]
            if nbr == target:
                return new_path
            visited.add(nbr)
            queue.append((nbr, new_path))
    return []


def _alias_for(table_name: str, used: set[str]) -> str:
    base = table_name[0].lower()
    if base not in used:
        used.add(base)
        return base
    for length in range(2, len(table_name) + 1):
        cand = table_name[:length].lower()
        if cand not in used:
            used.add(cand)
            return cand
    i = 2
    while f"{base}{i}" in used:
        i += 1
    cand = f"{base}{i}"
    used.add(cand)
    return cand


def _col_type_category(ctype: str) -> str:
    up = (ctype or "").upper()
    if any(k in up for k in ("INT", "DECIMAL", "NUMERIC", "FLOAT", "DOUBLE", "REAL", "MONEY")):
        return "numeric"
    if any(k in up for k in ("DATE", "TIME", "STAMP")):
        return "date"
    if "BOOL" in up:
        return "bool"
    return "text"


def _pick_display_col(tbl: dict[str, Any]) -> str:
    cols = tbl.get("columns", [])
    names = [c["name"] for c in cols]
    for pref in ("name", "title", "email", "category", "department", "role"):
        if pref in names:
            return pref
    return names[0] if names else "id"


def _pick_numeric_metric(tbl: dict[str, Any], prompt_low: str) -> str | None:
    numeric_cols = [
        c["name"] for c in tbl.get("columns", [])
        if _col_type_category(c.get("type", "")) == "numeric"
        and not c["name"].lower().endswith("id")
        and c["name"].lower() not in ("year", "id")
    ]
    if not numeric_cols:
        return None
    # Explicit column match
    for c in numeric_cols:
        if c.lower() in prompt_low or c.lower().replace("_", " ") in prompt_low:
            return c
    for kw_list, preferred in [
        (("revenue", "spending", "spend", "spent", "sales", "amount", "total"), ("total_amount", "unit_price", "price", "salary", "budget")),
        (("salary", "pay", "paid", "wage", "earn"), ("salary", "budget")),
        (("price", "cost", "expensive", "cheap"), ("price", "unit_price", "total_amount")),
        (("gpa", "grade"), ("gpa", "score")),
        (("score", "mark"), ("score", "gpa")),
        (("stock", "inventory"), ("stock", "quantity")),
        (("quantity", "qty", "units", "sold"), ("quantity", "stock")),
        (("budget",), ("budget",)),
    ]:
        if any(k in prompt_low for k in kw_list):
            for p in preferred:
                if p in numeric_cols:
                    return p
    return numeric_cols[0]


def _score_tables(prompt_low: str, schema: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank tables relevant to the user prompt."""
    words = set(re.findall(r"[a-z0-9_]+", prompt_low))
    singular_words = {_singularize(w) for w in words}
    scored = []

    synonym_map = {
        "customers": {"customer", "client", "buyer", "user", "shopper", "who"},
        "orders": {"order", "purchase", "bought", "transaction", "revenue", "sales", "spend", "spent"},
        "order_items": {"item", "items", "line", "sold", "quantity", "units", "bestseller", "popular"},
        "products": {"product", "item", "catalog", "inventory", "stock", "price", "category"},
        "students": {"student", "learner", "gpa", "major", "freshman", "senior"},
        "courses": {"course", "class", "subject", "credit", "credits"},
        "enrollments": {"enroll", "enrolled", "enrollment", "grade", "score", "semester", "taking"},
        "instructors": {"instructor", "professor", "teacher", "faculty"},
        "employees": {"employee", "staff", "worker", "salary", "paid", "hire", "hired", "role", "manager"},
        "departments": {"department", "dept", "team", "budget", "location"},
    }

    for tbl in schema:
        tname = tbl["name"].lower()
        t_sing = _singularize(tname)
        score = 0
        if tname in prompt_low or t_sing in singular_words:
            score += 10
        if tname in synonym_map and (synonym_map[tname] & (words | singular_words)):
            score += 5
        # Handle "order item" phrase
        if tname.replace("_", " ") in prompt_low:
            score += 8
        for col in tbl.get("columns", []):
            cn = col["name"].lower()
            cn_space = cn.replace("_", " ")
            if cn not in ("id", "name", "email") and (cn in words or cn_space in prompt_low):
                score += 4
        if score > 0:
            scored.append((score, tbl))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [t for _, t in scored]


def _extract_limit(prompt_low: str) -> int | None:
    patterns = [
        r"\b(?:top|first|best|latest|newest|oldest|bottom|limit)\s+(\d+)\b",
        r"\b(\d+)\s+(?:most|highest|lowest|top|latest|recent|best)\b",
    ]
    for pat in patterns:
        m = re.search(pat, prompt_low)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 1000:
                return val
    if re.search(r"\b(?:highest[- ]paid|most expensive|cheapest|lowest priced|top customer|best selling|newest order|oldest order|highest gpa)\b", prompt_low):
        return 1
    return None


def _date_year_expr(col_ref: str, dialect: str) -> str:
    if dialect == "postgresql":
        return f"EXTRACT(YEAR FROM {col_ref})"
    if dialect == "sqlite":
        return f"strftime('%Y', {col_ref})"
    return f"YEAR({col_ref})"


def _local_generate_sql(prompt: str, dialect: str, schema: list[dict[str, Any]]) -> str:
    """Deterministic, accurate schema-aware NLP -> SQL SELECT generator."""
    if not schema:
        return "SELECT *\nFROM your_table\nLIMIT 10;"

    p = prompt.strip()
    p_low = p.lower()
    table_by_name = {t["name"]: t for t in schema}
    table_by_low = {t["name"].lower(): t for t in schema}
    graph = _build_fk_graph(schema)

    matched_tables = _score_tables(p_low, schema)
    if not matched_tables:
        matched_tables = [schema[0]]

    # ------------------------------------------------------------------
    # Handle crisp high-value complex patterns first (schema-verified!)
    # ------------------------------------------------------------------
    has_tables = set(table_by_low.keys())

    # Pattern A: "without" / "never" / "no orders" / "not enrolled" (LEFT JOIN ... IS NULL)
    if any(k in p_low for k in ("never placed", "no orders", "without any order", "haven't ordered", "have not ordered")):
        if {"customers", "orders"} <= has_tables:
            return (
                "SELECT c.id, c.name, c.email, c.city, c.country\n"
                "FROM customers c\n"
                "LEFT JOIN orders o ON c.id = o.customer_id\n"
                "WHERE o.id IS NULL\n"
                "ORDER BY c.name ASC;"
            )
    if any(k in p_low for k in ("no enrollments", "not enrolled", "without any course")):
        if {"students", "enrollments"} <= has_tables:
            return (
                "SELECT s.id, s.name, s.major, s.gpa\n"
                "FROM students s\n"
                "LEFT JOIN enrollments e ON s.id = e.student_id\n"
                "WHERE e.id IS NULL\n"
                "ORDER BY s.name ASC;"
            )

    # Pattern B: "above average" / "higher than average" subquery
    if re.search(r"(?:above|higher than|greater than|more than)\s+(?:the\s+)?average", p_low):
        if "employees" in has_tables and ("salary" in p_low or "earn" in p_low or "paid" in p_low or matched_tables[0]["name"].lower() == "employees"):
            if "departments" in has_tables and "department" in p_low:
                return (
                    "SELECT e.name, e.role, d.name AS department, e.salary\n"
                    "FROM employees e\n"
                    "INNER JOIN departments d ON e.department_id = d.id\n"
                    "WHERE e.salary > (SELECT AVG(salary) FROM employees)\n"
                    "ORDER BY e.salary DESC;"
                )
            return (
                "SELECT name, role, salary, hire_date\n"
                "FROM employees\n"
                "WHERE salary > (SELECT AVG(salary) FROM employees)\n"
                "ORDER BY salary DESC;"
            )
        if "products" in has_tables and ("price" in p_low or matched_tables[0]["name"].lower() == "products"):
            return (
                "SELECT name, category, price, stock\n"
                "FROM products\n"
                "WHERE price > (SELECT AVG(price) FROM products)\n"
                "ORDER BY price DESC;"
            )
        if "students" in has_tables and ("gpa" in p_low or matched_tables[0]["name"].lower() == "students"):
            return (
                "SELECT name, major, year, gpa\n"
                "FROM students\n"
                "WHERE gpa > (SELECT AVG(gpa) FROM students)\n"
                "ORDER BY gpa DESC;"
            )
        if "orders" in has_tables and ("amount" in p_low or "total" in p_low or "order" in p_low):
            return (
                "SELECT id, customer_id, order_date, status, total_amount\n"
                "FROM orders\n"
                "WHERE total_amount > (SELECT AVG(total_amount) FROM orders)\n"
                "ORDER BY total_amount DESC;"
            )

    # Pattern C: Multi-table revenue by category / best-selling products
    if {"products", "order_items"} <= has_tables and (
        ("category" in p_low and any(k in p_low for k in ("revenue", "sales", "total")))
        or ("best" in p_low and "selling" in p_low)
        or ("most sold" in p_low)
    ):
        lim = _extract_limit(p_low)
        if "category" in p_low:
            sql = (
                "SELECT p.category,\n"
                "       SUM(oi.quantity) AS total_units_sold,\n"
                "       ROUND(SUM(oi.quantity * oi.unit_price), 2) AS total_revenue\n"
                "FROM products p\n"
                "INNER JOIN order_items oi ON p.id = oi.product_id\n"
                "GROUP BY p.category\n"
                "ORDER BY total_revenue DESC"
            )
        else:
            sql = (
                "SELECT p.name AS product_name,\n"
                "       p.category,\n"
                "       SUM(oi.quantity) AS total_units_sold,\n"
                "       ROUND(SUM(oi.quantity * oi.unit_price), 2) AS total_revenue\n"
                "FROM products p\n"
                "INNER JOIN order_items oi ON p.id = oi.product_id\n"
                "GROUP BY p.id, p.name, p.category\n"
                "ORDER BY total_units_sold DESC"
            )
        if lim:
            sql += f"\nLIMIT {lim}"
        return sql + ";"

    # Pattern D: Monthly / yearly revenue or order trends
    if "orders" in has_tables and any(k in p_low for k in ("per month", "by month", "monthly")):
        date_expr = (
            "TO_CHAR(order_date, 'YYYY-MM')" if dialect == "postgresql"
            else "strftime('%Y-%m', order_date)" if dialect == "sqlite"
            else "DATE_FORMAT(order_date, '%Y-%m')"
        )
        return (
            f"SELECT {date_expr} AS order_month,\n"
            "       COUNT(*) AS total_orders,\n"
            "       ROUND(SUM(total_amount), 2) AS total_revenue\n"
            "FROM orders\n"
            f"GROUP BY {date_expr}\n"
            "ORDER BY order_month ASC;"
        )

    # Pattern E: Employees with managers (self-join)
    if "employees" in has_tables and "manager" in p_low:
        return (
            "SELECT e.name AS employee_name,\n"
            "       e.role,\n"
            "       m.name AS manager_name\n"
            "FROM employees e\n"
            "LEFT JOIN employees m ON e.manager_id = m.id\n"
            "ORDER BY m.name ASC, e.name ASC;"
        )

    # Pattern F: Students enrolled in courses with instructors / grades
    if {"students", "enrollments", "courses"} <= has_tables and any(k in p_low for k in ("enrolled", "taking", "grade", "course", "score")):
        if "instructor" in p_low and "instructors" in has_tables:
            return (
                "SELECT s.name AS student_name,\n"
                "       c.title AS course_title,\n"
                "       i.name AS instructor_name,\n"
                "       e.semester,\n"
                "       e.grade,\n"
                "       e.score\n"
                "FROM enrollments e\n"
                "INNER JOIN students s ON e.student_id = s.id\n"
                "INNER JOIN courses c ON e.course_id = c.id\n"
                "INNER JOIN instructors i ON c.instructor_id = i.id\n"
                "ORDER BY s.name ASC, c.title ASC;"
            )
        if any(k in p_low for k in ("average score", "avg score", "per course", "by course", "each course")):
            return (
                "SELECT c.title AS course_title,\n"
                "       COUNT(e.id) AS enrolled_students,\n"
                "       ROUND(AVG(e.score), 2) AS average_score\n"
                "FROM courses c\n"
                "LEFT JOIN enrollments e ON c.id = e.course_id\n"
                "GROUP BY c.id, c.title\n"
                "ORDER BY average_score DESC;"
            )

    # ------------------------------------------------------------------
    # General-purpose schema-aware query builder (works for ANY schema!)
    # ------------------------------------------------------------------
    primary = matched_tables[0]
    selected_tables: list[dict[str, Any]] = [primary]

    # Pick up to 2 additional related tables if mentioned and connected
    want_join = any(k in p_low for k in ("join", "with their", "along with", "per ", "by ", "each ", "spend", "spent", "revenue", "enrolled", "ordered"))
    for cand in matched_tables[1:]:
        if len(selected_tables) >= 3:
            break
        path = _find_join_path(graph, primary["name"], cand["name"])
        if path and (want_join or cand in matched_tables[:2]):
            for _, _, to_tbl, _ in path:
                if to_tbl in table_by_name and table_by_name[to_tbl] not in selected_tables:
                    selected_tables.append(table_by_name[to_tbl])

    # Assign clean table aliases
    used_aliases: set[str] = set()
    aliases: dict[str, str] = {}
    for t in selected_tables:
        aliases[t["name"]] = _alias_for(t["name"], used_aliases)

    use_alias = len(selected_tables) > 1
    def ref(tname: str, cname: str) -> str:
        return f"{aliases[tname]}.{cname}" if use_alias else cname

    # Build FROM + JOIN lines
    from_lines = [f"FROM {primary['name']}" + (f" {aliases[primary['name']]}" if use_alias else "")]
    joined = {primary["name"]}
    for t in selected_tables[1:]:
        if t["name"] in joined:
            continue
        path = _find_join_path(graph, primary["name"], t["name"])
        for frm_t, frm_c, to_t, to_c in path:
            if to_t not in joined:
                join_kw = "LEFT JOIN" if "all " in p_low and "including" in p_low else "INNER JOIN"
                from_lines.append(
                    f"{join_kw} {to_t} {aliases[to_t]} ON {aliases[frm_t]}.{frm_c} = {aliases[to_t]}.{to_c}"
                )
                joined.add(to_t)

    # Detect aggregate intent
    agg_fn = None
    if any(k in p_low for k in ("how many", "count", "number of", "total number")):
        agg_fn = "COUNT"
    elif any(k in p_low for k in ("average", "avg", "mean")):
        agg_fn = "AVG"
    elif any(k in p_low for k in ("sum of", "total spending", "total spent", "total revenue", "total sales", "total amount", "total salary", "total budget", "sum")):
        agg_fn = "SUM"
    elif re.search(r"\b(?:minimum|min|lowest|cheapest|smallest|earliest)\b", p_low) and any(k in p_low for k in ("value", "price of", "salary of", "gpa of", "score of", "amount")):
        agg_fn = "MIN"
    elif re.search(r"\b(?:maximum|max)\b", p_low):
        agg_fn = "MAX"

    # Detect GROUP BY dimension
    group_col_info: tuple[str, str] | None = None
    group_match = re.search(r"\b(?:per|grouped by|group by|by|for each|each)\s+([a-z_]+(?:\s+[a-z_]+)?)", p_low)
    if group_match:
        dim = group_match.group(1).strip()
        dim_words = dim.split()
        first_dim = dim_words[0]
        # Match column across selected tables first, then any schema table
        for t in selected_tables:
            for c in t.get("columns", []):
                cl = c["name"].lower()
                if cl == first_dim or _singularize(cl) == _singularize(first_dim) or cl == dim.replace(" ", "_"):
                    group_col_info = (t["name"], c["name"])
                    break
            if group_col_info:
                break
        if not group_col_info:
            for t in selected_tables:
                if _singularize(t["name"].lower()) == _singularize(first_dim):
                    group_col_info = (t["name"], _pick_display_col(t))
                    break

    # Detect WHERE filters
    where_clauses: list[str] = []

    # Numeric comparison filters: "greater than 500", "over 100", "below 50", ">= 3.5"
    num_patterns = [
        (r"(?:greater than|more than|above|over|exceeds?)\s+\$?(\d+(?:\.\d+)?)", ">"),
        (r"(?:at least|>=)\s*\$?(\d+(?:\.\d+)?)", ">="),
        (r"(?:less than|below|under)\s+\$?(\d+(?:\.\d+)?)", "<"),
        (r"(?:at most|<=)\s*\$?(\d+(?:\.\d+)?)", "<="),
        (r"\bbetween\s+\$?(\d+(?:\.\d+)?)\s+and\s+\$?(\d+(?:\.\d+)?)", "BETWEEN"),
    ]
    having_clauses: list[str] = []

    metric_table = selected_tables[-1] if len(selected_tables) > 1 and _pick_numeric_metric(selected_tables[-1], p_low) else primary
    metric_col = _pick_numeric_metric(metric_table, p_low)
    if not metric_col:
        for t in selected_tables:
            mc = _pick_numeric_metric(t, p_low)
            if mc:
                metric_table, metric_col = t, mc
                break

    for pat, op in num_patterns:
        m = re.search(pat, p_low)
        if m:
            if op == "BETWEEN":
                if metric_col:
                    where_clauses.append(f"{ref(metric_table['name'], metric_col)} BETWEEN {m.group(1)} AND {m.group(2)}")
            else:
                # Check if referring to HAVING count (e.g., "more than 2 orders")
                trailing = p_low[m.end():m.end() + 25]
                if group_col_info and any(k in trailing for k in ("order", "purchase", "course", "student", "employee", "item", "row", "enrollment")):
                    having_clauses.append(f"COUNT(*) {op} {m.group(1)}")
                elif group_col_info and agg_fn in ("SUM", "AVG") and metric_col and any(w in p_low[max(0, m.start()-15):m.start()] for w in ("total", "spending", "spent", "average", "avg", "revenue")):
                    having_clauses.append(f"{agg_fn}({ref(metric_table['name'], metric_col)}) {op} {m.group(1)}")
                elif metric_col:
                    where_clauses.append(f"{ref(metric_table['name'], metric_col)} {op} {m.group(1)}")
            break

    # Year filter: "in 2024", "from 2025"
    year_m = re.search(r"\b(?:in|during|year|from)\s+(20\d{2})\b", p_low)
    if year_m:
        yr = year_m.group(1)
        for t in selected_tables:
            date_cols = [c["name"] for c in t.get("columns", []) if _col_type_category(c.get("type", "")) == "date"]
            if date_cols:
                where_clauses.append(f"{_date_year_expr(ref(t['name'], date_cols[0]), dialect)} = {yr}")
                break

    # Status / category / city / country / major / role / department quoted or keyword filters
    quoted_m = re.search(r"['\"]([^'\"]+)['\"]", p)
    like_m = re.search(r"\b(?:starts?\s+with|beginning\s+with)\s+['\"]?([A-Za-z0-9]+)['\"]?", p_low)
    contains_m = re.search(r"\b(?:contains?|including|named)\s+['\"]?([A-Za-z0-9 ]{2,25})['\"]?(?:\s|$)", p_low)
    if like_m:
        txt_col = _pick_display_col(primary)
        where_clauses.append(f"{ref(primary['name'], txt_col)} LIKE '{like_m.group(1).title()}%'")
    elif contains_m:
        txt_col = _pick_display_col(primary)
        where_clauses.append(f"{ref(primary['name'], txt_col)} LIKE '%{contains_m.group(1).strip()}%'")
    elif quoted_m:
        val = quoted_m.group(1).replace("'", "''")
        for t in selected_tables:
            text_cols = [c["name"] for c in t.get("columns", []) if _col_type_category(c.get("type", "")) == "text"]
            if text_cols:
                target_col = next((c for c in text_cols if c in ("status", "category", "city", "country", "major", "department", "name")), text_cols[0])
                where_clauses.append(f"{ref(t['name'], target_col)} = '{val}'")
                break
    else:
        # Known status values
        status_match = re.search(r"\b(completed|pending|cancelled|canceled|shipped|processing|delivered)\b", p_low)
        if status_match:
            for t in selected_tables:
                if any(c["name"].lower() == "status" for c in t.get("columns", [])):
                    where_clauses.append(f"{ref(t['name'], 'status')} = '{status_match.group(1).title()}'")
                    break

        # Known common category/country/city phrases
        for col_kw, vals in [
            ("category", ("electronics", "accessories", "furniture", "books", "clothing", "office")),
            ("country", ("usa", "uk", "india", "canada", "germany", "france", "australia")),
            ("major", ("computer science", "data science", "mathematics", "physics", "engineering", "biology")),
            ("department", ("engineering", "marketing", "sales", "finance", "human resources", "computer science")),
        ]:
            for v in vals:
                if re.search(rf"\b{re.escape(v)}\b", p_low):
                    matched_col_ref = None
                    for t in selected_tables:
                        for c in t.get("columns", []):
                            if c["name"].lower() == col_kw or (col_kw == "department" and t["name"].lower() == "departments" and c["name"].lower() == "name"):
                                matched_col_ref = ref(t["name"], c["name"])
                                break
                        if matched_col_ref:
                            break
                    if matched_col_ref:
                        formatted_v = v.upper() if v in ("usa", "uk") else v.title()
                        where_clauses.append(f"{matched_col_ref} = '{formatted_v}'")
                        break

    # Detect sorting & LIMIT
    limit_n = _extract_limit(p_low)
    order_clauses: list[str] = []
    desc_intent = any(k in p_low for k in ("highest", "most", "top ", "largest", "biggest", "expensive", "newest", "latest", "recent", "desc", "descending", "best"))
    asc_intent = any(k in p_low for k in ("lowest", "cheapest", "smallest", "oldest", "earliest", "ascending", "asc", "alphabetical", "a-z"))

    # Build SELECT & GROUP BY
    select_parts: list[str] = []
    group_by_parts: list[str] = []
    distinct_kw = "DISTINCT " if any(k in p_low for k in ("unique", "distinct")) and not agg_fn else ""

    if group_col_info:
        gt, gc = group_col_info
        g_ref = ref(gt, gc)
        select_parts.append(g_ref)
        group_by_parts.append(g_ref)
        # Include id in GROUP BY if grouping by a table's display name for correctness
        tbl_obj = table_by_name[gt]
        col_names = [c["name"] for c in tbl_obj.get("columns", [])]
        if gc in ("name", "title") and "id" in col_names:
            group_by_parts.insert(0, ref(gt, "id"))

        if agg_fn == "COUNT" or not agg_fn:
            count_alias = "total_count"
            select_parts.append(f"COUNT(*) AS {count_alias}")
            if desc_intent or limit_n or "order" in p_low:
                order_clauses.append(f"{count_alias} DESC")
            elif asc_intent:
                order_clauses.append(f"{count_alias} ASC")
            else:
                order_clauses.append(f"{g_ref} ASC")
        elif agg_fn in ("SUM", "AVG", "MIN", "MAX") and metric_col:
            m_ref = ref(metric_table["name"], metric_col)
            metric_alias = f"{agg_fn.lower()}_{metric_col}"
            if agg_fn in ("AVG", "SUM"):
                select_parts.append(f"ROUND({agg_fn}({m_ref}), 2) AS {metric_alias}")
            else:
                select_parts.append(f"{agg_fn}({m_ref}) AS {metric_alias}")
            if asc_intent:
                order_clauses.append(f"{metric_alias} ASC")
            else:
                order_clauses.append(f"{metric_alias} DESC")
    elif agg_fn:
        if agg_fn == "COUNT":
            select_parts.append(f"COUNT(*) AS total_{primary['name']}")
        elif metric_col:
            m_ref = ref(metric_table["name"], metric_col)
            if agg_fn in ("AVG", "SUM"):
                select_parts.append(f"ROUND({agg_fn}({m_ref}), 2) AS {agg_fn.lower()}_{metric_col}")
            else:
                select_parts.append(f"{agg_fn}({m_ref}) AS {agg_fn.lower()}_{metric_col}")
        else:
            select_parts.append("COUNT(*) AS total_count")
    else:
        # Select specific clean columns
        if use_alias:
            for t in selected_tables:
                cols = [c["name"] for c in t.get("columns", [])]
                chosen = [c for c in cols if not c.lower().endswith("_id")][:3]
                for c in chosen:
                    col_alias = f" AS {t['name']}_{c}" if c in ("id", "name", "email") else ""
                    select_parts.append(f"{aliases[t['name']]}.{c}{col_alias}")
        else:
            cols = [c["name"] for c in primary.get("columns", [])]
            select_parts.extend(cols if cols else ["*"])

        # ORDER BY for non-grouped queries
        if (desc_intent or asc_intent) and metric_col and any(k in p_low for k in ("price", "salary", "amount", "gpa", "score", "budget", "stock", "expensive", "cheapest", "highest", "lowest", "paid", "top")):
            direction = "ASC" if asc_intent and not desc_intent else "DESC"
            order_clauses.append(f"{ref(metric_table['name'], metric_col)} {direction}")
        elif any(k in p_low for k in ("newest", "latest", "recent", "oldest", "earliest", "date")):
            for t in selected_tables:
                d_cols = [c["name"] for c in t.get("columns", []) if _col_type_category(c.get("type", "")) == "date"]
                if d_cols:
                    direction = "ASC" if "oldest" in p_low or "earliest" in p_low else "DESC"
                    order_clauses.append(f"{ref(t['name'], d_cols[0])} {direction}")
                    break
        elif "alphabetical" in p_low or "by name" in p_low or "a-z" in p_low:
            order_clauses.append(f"{ref(primary['name'], _pick_display_col(primary))} ASC")

    # Assemble final query
    lines = [f"SELECT {distinct_kw}{', '.join(select_parts)}"]
    lines.extend(from_lines)
    if where_clauses:
        lines.append("WHERE " + "\n  AND ".join(dict.fromkeys(where_clauses)))
    if group_by_parts:
        lines.append("GROUP BY " + ", ".join(dict.fromkeys(group_by_parts)))
    if having_clauses:
        lines.append("HAVING " + " AND ".join(having_clauses))
    if order_clauses:
        lines.append("ORDER BY " + ", ".join(order_clauses))
    if limit_n is not None:
        lines.append(f"LIMIT {limit_n}")

    return "\n".join(lines) + ";"


# ---------------------------------------------------------------------------
# Public API & SQL Formatter
# ---------------------------------------------------------------------------

def format_sql(sql: str) -> str:
    """Cleanly format a SQL SELECT query with consistent uppercase clauses and newlines."""
    if not sql or not sql.strip():
        return ""
    s = re.sub(r"\s+", " ", sql.strip().rstrip(";"))
    clause_breaks = [
        "INNER JOIN", "LEFT OUTER JOIN", "RIGHT OUTER JOIN", "LEFT JOIN",
        "RIGHT JOIN", "FULL OUTER JOIN", "CROSS JOIN", "JOIN",
        "FROM", "WHERE", "GROUP BY", "HAVING", "ORDER BY", "LIMIT", "OFFSET", "UNION ALL", "UNION",
    ]
    for kw in sorted(clause_breaks, key=len, reverse=True):
        s = re.sub(rf"\s+\b({kw})\b", lambda m: f"\n{m.group(1).upper()}", s, flags=re.IGNORECASE)
    s = re.sub(r"^\s*select\b", "SELECT", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(AND|OR)\b", lambda m: m.group(1).upper(), s, flags=re.IGNORECASE)
    s = re.sub(r"\b(AS|ON|IN|IS|NOT|NULL|LIKE|ILIKE|BETWEEN|DESC|ASC|DISTINCT)\b", lambda m: m.group(1).upper(), s, flags=re.IGNORECASE)
    return s.strip() + ";"


def generate_sql(
    prompt: str,
    dialect: str = "mysql",
    schema: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate a SQL SELECT query using the active LLM provider or Smart Local Engine."""
    dialect = (dialect or "mysql").lower()
    if dialect not in ("mysql", "postgresql", "sqlite"):
        dialect = "mysql"
    schema = schema or []

    status = Config.llm_status()
    engine_used = "local"
    engine_label = "Smart Local SQL Engine"
    llm_note = ""
    sql = ""
    ai_explanation = ""

    if status["active"] == "gemini":
        try:
            sql, ai_explanation = _call_gemini(prompt, dialect, schema)
            engine_used = "gemini"
            engine_label = status["label"]
        except Exception as exc:  # noqa: BLE001
            llm_note = f"External Gemini API unavailable ({type(exc).__name__}); used Smart Local SQL Engine instead."
    elif status["active"] == "openai":
        try:
            sql, ai_explanation = _call_openai(prompt, dialect, schema)
            engine_used = "openai"
            engine_label = status["label"]
        except Exception as exc:  # noqa: BLE001
            llm_note = f"External OpenAI-compatible API unavailable ({type(exc).__name__}); used Smart Local SQL Engine instead."

    if not sql:
        sql = _local_generate_sql(prompt, dialect, schema)
        engine_used = "local"
        engine_label = "Smart Local SQL Engine"
    else:
        # Ensure external LLM never returns unsafe SQL
        safe, reason = is_safe_select(sql)
        if not safe:
            sql = _local_generate_sql(prompt, dialect, schema)
            engine_used = "local"
            engine_label = "Smart Local SQL Engine"
            llm_note = f"AI output blocked for safety ({reason}); fell back to safe local generator."

    sql = sql.strip()
    if not sql.endswith(";"):
        sql += ";"

    return {
        "sql": sql,
        "dialect": dialect,
        "engine_used": engine_used,
        "engine_label": engine_label,
        "ai_explanation": ai_explanation,
        "note": llm_note,
    }
