# QueryCraft — SQL Query Generator

A modern, beginner-friendly web application that converts **plain English descriptions into accurate, safe SQL `SELECT` queries** for **MySQL**, **PostgreSQL**, and **SQLite** — complete with syntax highlighting, plain-English explanations, automatic error detection & correction, safe live execution, and persistent query history.

## Features

- **Multi-Database Dialect Selection**: Generate tailored SQL for **MySQL**, **PostgreSQL**, or **SQLite**.
- **Interactive Table Schema Builder**: Add/remove tables and columns with data types, primary/foreign keys, built-in presets (*E-Commerce*, *University*, *HR & Employees*), plus **Import/Export DDL (`CREATE TABLE`)**.
- **AI + Smart Local SQL Engine**: Uses **Google Gemini** or any **OpenAI-compatible LLM API** when configured via `.env`, and gracefully falls back to a deterministic schema-aware NLP → SQL engine so it runs out-of-the-box with zero API keys.
- **Complex Queries Supported**: `INNER JOIN`, `LEFT JOIN`, `GROUP BY`, `HAVING`, `ORDER BY`, `LIMIT`, `COUNT`, `SUM`, `AVG`, `MIN`, `MAX`, `DISTINCT`, `LIKE`, `BETWEEN`, date grouping, self-joins, and subqueries.
- **Editable Syntax-Highlighted SQL Editor**: Live highlighting, line numbers, Tab indentation, SQL formatter, Copy, and Download `.sql`.
- **Error Detection & One-Click Auto-Fix**: Detects keyword typos, missing `GROUP BY`, `= NULL` mistakes, unbalanced quotes/parentheses, dialect mismatches (`TOP N`, `GETDATE()`, `NVL()`, `ILIKE`, backticks), and unknown table/column names.
- **Plain-English Query Explanation**: Overall summary, complexity badge, clause-by-clause breakdown, aggregate function guide, and beginner tips.
- **Safe Read-Only Query Execution**: Strictly blocks `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `TRUNCATE`, stacked statements, and SQL injection patterns. Results render in a sortable, searchable table with **CSV export**.
- **Persistent Query History**: Search, filter by dialect, star favorites, reload into the editor, copy, download, or delete.
- **Responsive Modern UI**: Light & Dark mode, mobile-friendly navigation (**Home**, **Generate SQL**, **History**, **About**), loading animations, and clear inline error messages.

## Tech Stack

| Layer | Technology |
| --- | --- |
| Frontend | HTML5, CSS3 (Responsive + Light/Dark Theme), Vanilla JavaScript |
| Backend | Python Flask REST API |
| Database | MySQL 8.x (primary) with automatic embedded SQLite sandbox fallback |
| AI Engine | LLM API (Gemini / OpenAI-compatible) + Smart Local SQL Engine |
| Code Display | Zero-dependency SQL Syntax Highlighter |

## Project Structure

```text
sql-query-generator/
├── app.py                     # Flask application & REST API endpoints
├── config.py                  # Environment variable configuration
├── db.py                      # MySQL/SQLite manager, sample seed data, DDL parser, history CRUD
├── schema.sql                 # Reference MySQL schema DDL script
├── sql_engine/
│   ├── __init__.py
│   ├── generator.py           # LLM API integration + Smart Local NLP -> SQL engine
│   ├── validator.py           # SQL injection guard, error detection & auto-fixer
│   └── explainer.py           # Plain-English clause-by-clause SQL explainer
├── templates/
│   └── index.html             # Single-page responsive interface
├── static/
│   ├── css/styles.css         # Light/dark theme, layout, animations & SQL tokens
│   └── js/
│       ├── highlighter.js     # SQL syntax highlighter
│       └── app.js             # Interactive frontend controller
├── tests/
│   └── test_app.py            # Automated security, engine & API tests
├── requirements.txt
├── .env.example
└── .gitignore
```

## Local Setup

### 1. Prerequisites
- Python **3.10+**
- *(Optional)* MySQL Server **8.x** (if omitted, the app runs seamlessly using its built-in SQLite sandbox pre-loaded with sample data!)
- *(Optional)* Google Gemini API key or OpenAI-compatible API key

### 2. Install Dependencies

```bash
git clone https://github.com/likithecoder/WEB-APPLICATION-DEVELOPMENT-.git
cd WEB-APPLICATION-DEVELOPMENT-

python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your values (never commit `.env`!):

```bash
cp .env.example .env
```

Key environment variables:

| Variable | Description | Default |
| --- | --- | --- |
| `DB_ENGINE` | `auto`, `mysql`, or `sqlite` | `auto` |
| `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE` | Your MySQL connection details | `127.0.0.1:3306` |
| `LLM_PROVIDER` | `auto`, `gemini`, `openai`, or `local` | `auto` |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Optional Google Gemini API config | `gemini-2.0-flash` |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL` | Optional OpenAI-compatible API config | `gpt-4o-mini` |
| `MAX_QUERY_ROWS` | Maximum rows returned per query | `250` |

### 4. (Optional) Initialize MySQL

If you want to connect to your own MySQL 8.x server, run:

```bash
mysql -u root -p < schema.sql
```

Then set `DB_ENGINE=mysql` and your credentials in `.env`.

### 5. Run the App

```bash
python app.py
```

Open **http://127.0.0.1:5000** in your browser.

### 6. Run Tests

```bash
python tests/test_app.py
```

## Security Notes

- Only single read-only `SELECT` / `WITH ... SELECT` statements can be executed.
- All modifying commands (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `TRUNCATE`, etc.), stacked queries, time-delay functions (`SLEEP`, `BENCHMARK`), and SQL injection tautologies are blocked server-side.
- Internal query history operations strictly use parameterized SQL queries.
- SQLite sandbox execution uses read-only URI mode (`?mode=ro`).
- All secrets are loaded strictly from environment variables and excluded via `.gitignore`.
