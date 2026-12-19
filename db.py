"""Database layer supporting MySQL (primary) with automatic SQLite sandbox fallback.

Provides:
- Built-in preset schemas & realistic sample datasets (E-Commerce, University, HR)
- Safe read-only SELECT execution with row limits and timing
- Parameterized CRUD for persistent Query History (zero SQL injection risk)
- Optional custom table execution sandbox when users define custom schemas
"""

from __future__ import annotations

import re
import sqlite3
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from config import Config
from sql_engine.validator import is_safe_select

try:
    import pymysql
    from pymysql.cursors import DictCursor
except ImportError:  # pragma: no cover
    pymysql = None
    DictCursor = None


# ---------------------------------------------------------------------------
# Curated Schema Presets & Beginner Sample Prompts
# ---------------------------------------------------------------------------

SCHEMA_PRESETS: dict[str, dict[str, Any]] = {
    "ecommerce": {
        "id": "ecommerce",
        "name": "E-Commerce Store",
        "description": "Customers, products, orders, and order line items.",
        "tables": [
            {
                "name": "customers",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "name", "type": "VARCHAR(100)", "primary_key": False, "foreign_key": ""},
                    {"name": "email", "type": "VARCHAR(120)", "primary_key": False, "foreign_key": ""},
                    {"name": "city", "type": "VARCHAR(60)", "primary_key": False, "foreign_key": ""},
                    {"name": "country", "type": "VARCHAR(60)", "primary_key": False, "foreign_key": ""},
                    {"name": "signup_date", "type": "DATE", "primary_key": False, "foreign_key": ""},
                ],
            },
            {
                "name": "products",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "name", "type": "VARCHAR(100)", "primary_key": False, "foreign_key": ""},
                    {"name": "category", "type": "VARCHAR(60)", "primary_key": False, "foreign_key": ""},
                    {"name": "price", "type": "DECIMAL(10,2)", "primary_key": False, "foreign_key": ""},
                    {"name": "stock", "type": "INT", "primary_key": False, "foreign_key": ""},
                ],
            },
            {
                "name": "orders",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "customer_id", "type": "INT", "primary_key": False, "foreign_key": "customers.id"},
                    {"name": "order_date", "type": "DATE", "primary_key": False, "foreign_key": ""},
                    {"name": "status", "type": "VARCHAR(30)", "primary_key": False, "foreign_key": ""},
                    {"name": "total_amount", "type": "DECIMAL(10,2)", "primary_key": False, "foreign_key": ""},
                ],
            },
            {
                "name": "order_items",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "order_id", "type": "INT", "primary_key": False, "foreign_key": "orders.id"},
                    {"name": "product_id", "type": "INT", "primary_key": False, "foreign_key": "products.id"},
                    {"name": "quantity", "type": "INT", "primary_key": False, "foreign_key": ""},
                    {"name": "unit_price", "type": "DECIMAL(10,2)", "primary_key": False, "foreign_key": ""},
                ],
            },
        ],
        "samples": [
            {"level": "Beginner", "prompt": "Show all customers from India ordered alphabetically"},
            {"level": "Beginner", "prompt": "List all products in Electronics category with price greater than 100"},
            {"level": "Intermediate", "prompt": "Count total orders grouped by status"},
            {"level": "Intermediate", "prompt": "Find the top 5 customers by total spending"},
            {"level": "Advanced", "prompt": "Show total revenue by product category sorted highest first"},
            {"level": "Advanced", "prompt": "Find customers who have never placed any order"},
            {"level": "Advanced", "prompt": "Show monthly order count and total revenue"},
            {"level": "Advanced", "prompt": "List orders with total amount higher than average"},
        ],
    },
    "university": {
        "id": "university",
        "name": "University",
        "description": "Students, courses, instructors, and enrollments.",
        "tables": [
            {
                "name": "instructors",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "name", "type": "VARCHAR(100)", "primary_key": False, "foreign_key": ""},
                    {"name": "department", "type": "VARCHAR(80)", "primary_key": False, "foreign_key": ""},
                    {"name": "email", "type": "VARCHAR(120)", "primary_key": False, "foreign_key": ""},
                ],
            },
            {
                "name": "courses",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "title", "type": "VARCHAR(120)", "primary_key": False, "foreign_key": ""},
                    {"name": "department", "type": "VARCHAR(80)", "primary_key": False, "foreign_key": ""},
                    {"name": "credits", "type": "INT", "primary_key": False, "foreign_key": ""},
                    {"name": "instructor_id", "type": "INT", "primary_key": False, "foreign_key": "instructors.id"},
                ],
            },
            {
                "name": "students",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "name", "type": "VARCHAR(100)", "primary_key": False, "foreign_key": ""},
                    {"name": "major", "type": "VARCHAR(80)", "primary_key": False, "foreign_key": ""},
                    {"name": "year", "type": "INT", "primary_key": False, "foreign_key": ""},
                    {"name": "gpa", "type": "DECIMAL(3,2)", "primary_key": False, "foreign_key": ""},
                    {"name": "email", "type": "VARCHAR(120)", "primary_key": False, "foreign_key": ""},
                ],
            },
            {
                "name": "enrollments",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "student_id", "type": "INT", "primary_key": False, "foreign_key": "students.id"},
                    {"name": "course_id", "type": "INT", "primary_key": False, "foreign_key": "courses.id"},
                    {"name": "semester", "type": "VARCHAR(30)", "primary_key": False, "foreign_key": ""},
                    {"name": "grade", "type": "VARCHAR(5)", "primary_key": False, "foreign_key": ""},
                    {"name": "score", "type": "INT", "primary_key": False, "foreign_key": ""},
                ],
            },
        ],
        "samples": [
            {"level": "Beginner", "prompt": "Show all students majoring in Computer Science with GPA greater than 3.5"},
            {"level": "Intermediate", "prompt": "Count students grouped by major"},
            {"level": "Intermediate", "prompt": "Find the top 3 students with highest GPA"},
            {"level": "Advanced", "prompt": "Show average score for each course"},
            {"level": "Advanced", "prompt": "List all students enrolled in courses along with instructor names and grades"},
            {"level": "Advanced", "prompt": "Find students with no enrollments"},
        ],
    },
    "hr": {
        "id": "hr",
        "name": "HR & Employees",
        "description": "Departments, employees, salaries, and reporting hierarchy.",
        "tables": [
            {
                "name": "departments",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "name", "type": "VARCHAR(80)", "primary_key": False, "foreign_key": ""},
                    {"name": "location", "type": "VARCHAR(80)", "primary_key": False, "foreign_key": ""},
                    {"name": "budget", "type": "DECIMAL(12,2)", "primary_key": False, "foreign_key": ""},
                ],
            },
            {
                "name": "employees",
                "columns": [
                    {"name": "id", "type": "INT", "primary_key": True, "foreign_key": ""},
                    {"name": "name", "type": "VARCHAR(100)", "primary_key": False, "foreign_key": ""},
                    {"name": "role", "type": "VARCHAR(80)", "primary_key": False, "foreign_key": ""},
                    {"name": "department_id", "type": "INT", "primary_key": False, "foreign_key": "departments.id"},
                    {"name": "salary", "type": "DECIMAL(10,2)", "primary_key": False, "foreign_key": ""},
                    {"name": "hire_date", "type": "DATE", "primary_key": False, "foreign_key": ""},
                    {"name": "manager_id", "type": "INT", "primary_key": False, "foreign_key": "employees.id"},
                ],
            },
        ],
        "samples": [
            {"level": "Beginner", "prompt": "List all employees ordered by salary descending"},
            {"level": "Beginner", "prompt": "Show the top 3 highest-paid employees"},
            {"level": "Intermediate", "prompt": "Find average salary by department"},
            {"level": "Intermediate", "prompt": "Count employees per department"},
            {"level": "Advanced", "prompt": "List employees earning above average salary with their department"},
            {"level": "Advanced", "prompt": "Show each employee along with their manager name"},
        ],
    },
}


# ---------------------------------------------------------------------------
# Seed SQL (SQLite compatible & clean realistic sample data)
# ---------------------------------------------------------------------------

SQLITE_INIT_SQL = """
CREATE TABLE IF NOT EXISTS query_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  prompt TEXT NOT NULL,
  sql_query TEXT NOT NULL,
  explanation TEXT DEFAULT '',
  dialect TEXT NOT NULL DEFAULT 'mysql',
  schema_preset TEXT DEFAULT 'ecommerce',
  engine_used TEXT DEFAULT 'local',
  is_favorite INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE,
  city TEXT NOT NULL,
  country TEXT NOT NULL,
  signup_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  category TEXT NOT NULL,
  price REAL NOT NULL,
  stock INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL,
  order_date TEXT NOT NULL,
  status TEXT NOT NULL,
  total_amount REAL NOT NULL,
  FOREIGN KEY (customer_id) REFERENCES customers(id)
);

CREATE TABLE IF NOT EXISTS order_items (
  id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL,
  product_id INTEGER NOT NULL,
  quantity INTEGER NOT NULL,
  unit_price REAL NOT NULL,
  FOREIGN KEY (order_id) REFERENCES orders(id),
  FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE TABLE IF NOT EXISTS instructors (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  department TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS courses (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  department TEXT NOT NULL,
  credits INTEGER NOT NULL,
  instructor_id INTEGER NOT NULL,
  FOREIGN KEY (instructor_id) REFERENCES instructors(id)
);

CREATE TABLE IF NOT EXISTS students (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  major TEXT NOT NULL,
  year INTEGER NOT NULL,
  gpa REAL NOT NULL,
  email TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS enrollments (
  id INTEGER PRIMARY KEY,
  student_id INTEGER NOT NULL,
  course_id INTEGER NOT NULL,
  semester TEXT NOT NULL,
  grade TEXT,
  score INTEGER,
  FOREIGN KEY (student_id) REFERENCES students(id),
  FOREIGN KEY (course_id) REFERENCES courses(id)
);

CREATE TABLE IF NOT EXISTS departments (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  location TEXT NOT NULL,
  budget REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS employees (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  role TEXT NOT NULL,
  department_id INTEGER NOT NULL,
  salary REAL NOT NULL,
  hire_date TEXT NOT NULL,
  manager_id INTEGER,
  FOREIGN KEY (department_id) REFERENCES departments(id),
  FOREIGN KEY (manager_id) REFERENCES employees(id)
);
"""


def _seed_sqlite_data(conn: sqlite3.Connection) -> None:
    """Populate realistic sample data idempotently."""
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM customers")
    if cur.fetchone()[0] > 0:
        return

    cur.executemany(
        "INSERT INTO customers (id, name, email, city, country, signup_date) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, "Aarav Sharma", "aarav@example.com", "Bengaluru", "India", "2024-01-12"),
            (2, "Maya Patel", "maya@example.com", "Mumbai", "India", "2024-02-05"),
            (3, "Liam Carter", "liam@example.com", "Austin", "USA", "2024-02-19"),
            (4, "Sofia Gomez", "sofia@example.com", "Madrid", "Spain", "2024-03-08"),
            (5, "Noah Kim", "noah@example.com", "Toronto", "Canada", "2024-04-21"),
            (6, "Priya Nair", "priya@example.com", "Hyderabad", "India", "2024-05-14"),
            (7, "Emma Watson", "emma@example.com", "London", "UK", "2024-06-03"),
            (8, "Lucas Weber", "lucas@example.com", "Berlin", "Germany", "2024-07-11"),
        ],
    )
    cur.executemany(
        "INSERT INTO products (id, name, category, price, stock) VALUES (?, ?, ?, ?, ?)",
        [
            (1, "Mechanical Keyboard", "Electronics", 129.99, 42),
            (2, "4K Monitor 27-inch", "Electronics", 389.00, 18),
            (3, "Ergonomic Chair", "Furniture", 279.50, 12),
            (4, "Standing Desk", "Furniture", 499.00, 9),
            (5, "USB-C Hub", "Accessories", 49.99, 85),
            (6, "Noise Cancelling Headphones", "Electronics", 249.00, 27),
            (7, "Laptop Backpack", "Accessories", 69.50, 60),
            (8, "SQL Mastery Book", "Books", 39.95, 110),
        ],
    )
    cur.executemany(
        "INSERT INTO orders (id, customer_id, order_date, status, total_amount) VALUES (?, ?, ?, ?, ?)",
        [
            (1, 1, "2024-03-10", "Completed", 518.99),
            (2, 2, "2024-03-18", "Completed", 279.50),
            (3, 3, "2024-04-02", "Completed", 548.99),
            (4, 1, "2024-04-25", "Shipped", 249.00),
            (5, 4, "2024-05-11", "Completed", 109.94),
            (6, 5, "2024-05-29", "Pending", 389.00),
            (7, 2, "2024-06-14", "Completed", 199.49),
            (8, 6, "2024-07-04", "Completed", 628.99),
            (9, 3, "2024-07-19", "Cancelled", 69.50),
            (10, 7, "2024-08-08", "Completed", 318.95),
        ],
    )
    cur.executemany(
        "INSERT INTO order_items (id, order_id, product_id, quantity, unit_price) VALUES (?, ?, ?, ?, ?)",
        [
            (1, 1, 1, 1, 129.99),
            (2, 1, 2, 1, 389.00),
            (3, 2, 3, 1, 279.50),
            (4, 3, 4, 1, 499.00),
            (5, 3, 5, 1, 49.99),
            (6, 4, 6, 1, 249.00),
            (7, 5, 7, 1, 69.50),
            (8, 5, 8, 1, 39.95),
            (9, 6, 2, 1, 389.00),
            (10, 7, 1, 1, 129.99),
            (11, 7, 7, 1, 69.50),
            (12, 8, 4, 1, 499.00),
            (13, 8, 1, 1, 129.99),
            (14, 9, 7, 1, 69.50),
            (15, 10, 3, 1, 279.50),
            (16, 10, 8, 1, 39.95),
        ],
    )

    cur.executemany(
        "INSERT INTO instructors (id, name, department, email) VALUES (?, ?, ?, ?)",
        [
            (1, "Dr. Ananya Rao", "Computer Science", "ananya.rao@uni.edu"),
            (2, "Prof. David Miller", "Data Science", "david.miller@uni.edu"),
            (3, "Dr. Elena Rossi", "Mathematics", "elena.rossi@uni.edu"),
            (4, "Prof. Kenji Sato", "Computer Science", "kenji.sato@uni.edu"),
        ],
    )
    cur.executemany(
        "INSERT INTO courses (id, title, department, credits, instructor_id) VALUES (?, ?, ?, ?, ?)",
        [
            (1, "Database Systems", "Computer Science", 4, 1),
            (2, "Machine Learning", "Data Science", 4, 2),
            (3, "Linear Algebra", "Mathematics", 3, 3),
            (4, "Web Engineering", "Computer Science", 3, 4),
            (5, "Data Structures", "Computer Science", 4, 1),
        ],
    )
    cur.executemany(
        "INSERT INTO students (id, name, major, year, gpa, email) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, "Rohan Verma", "Computer Science", 3, 3.88, "rohan.v@uni.edu"),
            (2, "Ishita Sen", "Data Science", 2, 3.76, "ishita.s@uni.edu"),
            (3, "Daniel Brooks", "Computer Science", 4, 3.45, "daniel.b@uni.edu"),
            (4, "Chloe Nguyen", "Mathematics", 1, 3.92, "chloe.n@uni.edu"),
            (5, "Arjun Mehta", "Data Science", 3, 3.21, "arjun.m@uni.edu"),
            (6, "Hannah Lee", "Computer Science", 2, 3.64, "hannah.l@uni.edu"),
        ],
    )
    cur.executemany(
        "INSERT INTO enrollments (id, student_id, course_id, semester, grade, score) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, 1, 1, "Fall 2024", "A", 94),
            (2, 1, 4, "Fall 2024", "A-", 90),
            (3, 2, 1, "Fall 2024", "A", 92),
            (4, 2, 2, "Fall 2024", "B+", 88),
            (5, 3, 1, "Fall 2024", "B", 82),
            (6, 3, 5, "Fall 2024", "B+", 86),
            (7, 4, 3, "Fall 2024", "A", 97),
            (8, 5, 2, "Fall 2024", "B-", 79),
        ],
    )

    cur.executemany(
        "INSERT INTO departments (id, name, location, budget) VALUES (?, ?, ?, ?)",
        [
            (1, "Engineering", "Bengaluru", 850000.00),
            (2, "Marketing", "Mumbai", 320000.00),
            (3, "Sales", "Austin", 480000.00),
            (4, "Human Resources", "London", 210000.00),
        ],
    )
    cur.executemany(
        "INSERT INTO employees (id, name, role, department_id, salary, hire_date, manager_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (1, "Vikram Desai", "VP of Engineering", 1, 145000.00, "2020-02-10", None),
            (2, "Neha Kapoor", "Senior Backend Engineer", 1, 112000.00, "2021-06-15", 1),
            (3, "Ethan Wright", "Frontend Engineer", 1, 92000.00, "2022-09-01", 1),
            (4, "Zara Ali", "Marketing Director", 2, 118000.00, "2020-11-20", None),
            (5, "Karan Joshi", "Growth Specialist", 2, 68000.00, "2023-01-12", 4),
            (6, "Olivia Martinez", "Sales Lead", 3, 105000.00, "2021-03-08", None),
            (7, "Ryan Foster", "Account Executive", 3, 76000.00, "2023-04-17", 6),
            (8, "Meera Iyer", "HR Manager", 4, 88000.00, "2022-02-01", None),
        ],
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Database Manager (MySQL primary, SQLite automatic fallback)
# ---------------------------------------------------------------------------

class DatabaseManager:
    def __init__(self) -> None:
        self.engine = "sqlite"
        self.mysql_error: str | None = None
        self._init_storage()

    def _can_connect_mysql(self) -> bool:
        if pymysql is None or Config.DB_ENGINE == "sqlite":
            return False
        if Config.DB_ENGINE == "auto" and (
            not Config.MYSQL_PASSWORD or Config.MYSQL_PASSWORD.startswith("your_")
        ):
            return False
        try:
            conn = pymysql.connect(
                host=Config.MYSQL_HOST,
                port=Config.MYSQL_PORT,
                user=Config.MYSQL_USER,
                password=Config.MYSQL_PASSWORD,
                database=Config.MYSQL_DATABASE,
                connect_timeout=2,
            )
            conn.close()
            return True
        except Exception as exc:  # noqa: BLE001
            self.mysql_error = str(exc)
            return False

    def _get_mysql_conn(self):
        return pymysql.connect(
            host=Config.MYSQL_HOST,
            port=Config.MYSQL_PORT,
            user=Config.MYSQL_USER,
            password=Config.MYSQL_PASSWORD,
            database=Config.MYSQL_DATABASE,
            cursorclass=DictCursor,
            connect_timeout=3,
            read_timeout=Config.QUERY_TIMEOUT_SECONDS,
            autocommit=True,
        )

    def _get_sqlite_conn(self) -> sqlite3.Connection:
        db_path = Path(Config.SQLITE_DB_PATH)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=Config.QUERY_TIMEOUT_SECONDS)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_storage(self) -> None:
        if self._can_connect_mysql():
            self.engine = "mysql"
            conn = self._get_mysql_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS query_history (
                          id INT AUTO_INCREMENT PRIMARY KEY,
                          prompt TEXT NOT NULL,
                          sql_query TEXT NOT NULL,
                          explanation TEXT,
                          dialect VARCHAR(20) NOT NULL DEFAULT 'mysql',
                          schema_preset VARCHAR(60) DEFAULT 'ecommerce',
                          engine_used VARCHAR(60) DEFAULT 'local',
                          is_favorite TINYINT(1) NOT NULL DEFAULT 0,
                          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                        )
                        """
                    )
            finally:
                conn.close()
        else:
            self.engine = "sqlite"
            conn = self._get_sqlite_conn()
            try:
                conn.executescript(SQLITE_INIT_SQL)
                _seed_sqlite_data(conn)
            finally:
                conn.close()

    def status(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "label": "MySQL Server" if self.engine == "mysql" else "SQLite Sandbox (built-in sample data)",
            "mysql_configured": bool(Config.MYSQL_PASSWORD and not Config.MYSQL_PASSWORD.startswith("your_")),
        }

    @staticmethod
    def _serialize_value(val: Any) -> Any:
        if isinstance(val, Decimal):
            return float(val)
        if isinstance(val, (datetime,)):
            return val.isoformat(sep=" ", timespec="seconds")
        if hasattr(val, "isoformat"):
            return val.isoformat()
        if isinstance(val, bytes):
            return val.decode("utf-8", errors="replace")
        return val

    @staticmethod
    def _translate_for_sqlite(sql: str) -> str:
        """Lightly translate common MySQL/PostgreSQL functions so cross-dialect queries run in sandbox."""
        s = sql
        s = re.sub(r"\bIFNULL\s*\(", "COALESCE(", s, flags=re.IGNORECASE)
        s = re.sub(r"\bILIKE\b", "LIKE", s, flags=re.IGNORECASE)
        s = re.sub(r"\bDATE_FORMAT\s*\(\s*([^,]+?)\s*,\s*'%Y-%m'\s*\)", r"strftime('%Y-%m', \1)", s, flags=re.IGNORECASE)
        s = re.sub(r"\bDATE_FORMAT\s*\(\s*([^,]+?)\s*,\s*'%Y'\s*\)", r"strftime('%Y', \1)", s, flags=re.IGNORECASE)
        s = re.sub(r"\bTO_CHAR\s*\(\s*([^,]+?)\s*,\s*'YYYY-MM'\s*\)", r"strftime('%Y-%m', \1)", s, flags=re.IGNORECASE)
        s = re.sub(r"\bYEAR\s*\(\s*([^)]+?)\s*\)", r"CAST(strftime('%Y', \1) AS INTEGER)", s, flags=re.IGNORECASE)
        s = re.sub(r"\bEXTRACT\s*\(\s*YEAR\s+FROM\s+([^)]+?)\s*\)", r"CAST(strftime('%Y', \1) AS INTEGER)", s, flags=re.IGNORECASE)
        s = re.sub(r"\bNOW\s*\(\s*\)", "CURRENT_TIMESTAMP", s, flags=re.IGNORECASE)
        s = re.sub(r"\bCHAR_LENGTH\s*\(", "LENGTH(", s, flags=re.IGNORECASE)
        return s

    def execute_select(self, sql: str) -> dict[str, Any]:
        """Safely execute a single read-only SELECT query with row limit and timing."""
        safe, err = is_safe_select(sql)
        if not safe:
            return {"ok": False, "error": err or "Unsafe query blocked."}

        clean_sql = sql.strip().rstrip(";")
        start = time.perf_counter()

        try:
            if self.engine == "mysql":
                conn = self._get_mysql_conn()
                try:
                    with conn.cursor() as cur:
                        cur.execute(clean_sql)
                        raw_rows = cur.fetchmany(Config.MAX_QUERY_ROWS + 1)
                        columns = [desc[0] for desc in (cur.description or [])]
                        truncated = len(raw_rows) > Config.MAX_QUERY_ROWS
                        rows = [
                            [self._serialize_value(r.get(c)) for c in columns]
                            for r in raw_rows[: Config.MAX_QUERY_ROWS]
                        ]
                finally:
                    conn.close()
            else:
                exec_sql = self._translate_for_sqlite(clean_sql)
                # Open SQLite in read-only URI mode for an extra defense-in-depth layer!
                db_path = Path(Config.SQLITE_DB_PATH).resolve()
                ro_uri = f"file:{db_path.as_posix()}?mode=ro"
                conn = sqlite3.connect(ro_uri, uri=True, timeout=Config.QUERY_TIMEOUT_SECONDS)
                try:
                    cur = conn.cursor()
                    cur.execute(exec_sql)
                    raw_rows = cur.fetchmany(Config.MAX_QUERY_ROWS + 1)
                    columns = [desc[0] for desc in (cur.description or [])]
                    truncated = len(raw_rows) > Config.MAX_QUERY_ROWS
                    rows = [
                        [self._serialize_value(v) for v in r]
                        for r in raw_rows[: Config.MAX_QUERY_ROWS]
                    ]
                finally:
                    conn.close()

            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            return {
                "ok": True,
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "truncated": truncated,
                "execution_ms": elapsed_ms,
                "engine": self.engine,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": self._friendly_db_error(str(exc)),
            }

    @staticmethod
    def _friendly_db_error(msg: str) -> str:
        low = msg.lower()
        if "no such table" in low or "doesn't exist" in low:
            return f"Table not found in the active sandbox database ({msg}). Note: custom user-defined tables can be generated and validated, while built-in presets (E-Commerce, University, HR) have live sample rows ready to execute."
        if "no such column" in low or "unknown column" in low:
            return f"Column not found: {msg}. Try clicking 'Check & Auto-Fix' to spot typos."
        if "syntax error" in low:
            return f"SQL syntax error: {msg}. Try clicking 'Check & Auto-Fix' to inspect and repair it."
        return f"Query execution failed: {msg}"

    # -----------------------------------------------------------------------
    # Parameterized Query History CRUD
    # -----------------------------------------------------------------------

    def save_history(
        self,
        prompt: str,
        sql_query: str,
        explanation: str = "",
        dialect: str = "mysql",
        schema_preset: str = "ecommerce",
        engine_used: str = "local",
    ) -> dict[str, Any]:
        created_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        if self.engine == "mysql":
            conn = self._get_mysql_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO query_history
                          (prompt, sql_query, explanation, dialect, schema_preset, engine_used, is_favorite, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, 0, %s)
                        """,
                        (prompt, sql_query, explanation, dialect, schema_preset, engine_used, created_at),
                    )
                    item_id = cur.lastrowid
            finally:
                conn.close()
        else:
            conn = self._get_sqlite_conn()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO query_history
                      (prompt, sql_query, explanation, dialect, schema_preset, engine_used, is_favorite, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (prompt, sql_query, explanation, dialect, schema_preset, engine_used, created_at),
                )
                conn.commit()
                item_id = cur.lastrowid
            finally:
                conn.close()

        return {
            "id": item_id,
            "prompt": prompt,
            "sql_query": sql_query,
            "explanation": explanation,
            "dialect": dialect,
            "schema_preset": schema_preset,
            "engine_used": engine_used,
            "is_favorite": False,
            "created_at": created_at,
        }

    def list_history(self, search: str = "", dialect: str = "", limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        clauses = []
        params: list[Any] = []
        placeholder = "%s" if self.engine == "mysql" else "?"

        if search:
            clauses.append(f"(prompt LIKE {placeholder} OR sql_query LIKE {placeholder})")
            like_val = f"%{search}%"
            params.extend([like_val, like_val])
        if dialect and dialect in ("mysql", "postgresql", "sqlite"):
            clauses.append(f"dialect = {placeholder}")
            params.append(dialect)

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        query = f"SELECT * FROM query_history {where} ORDER BY is_favorite DESC, id DESC LIMIT {limit}"

        if self.engine == "mysql":
            conn = self._get_mysql_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(query, params)
                    rows = cur.fetchall()
            finally:
                conn.close()
        else:
            conn = self._get_sqlite_conn()
            try:
                rows = [dict(r) for r in conn.execute(query, params).fetchall()]
            finally:
                conn.close()

        for row in rows:
            row["is_favorite"] = bool(row.get("is_favorite"))
            row["created_at"] = self._serialize_value(row.get("created_at"))
        return rows

    def toggle_favorite(self, item_id: int) -> bool:
        if self.engine == "mysql":
            conn = self._get_mysql_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE query_history SET is_favorite = IF(is_favorite = 1, 0, 1) WHERE id = %s",
                        (item_id,),
                    )
                    return cur.rowcount > 0
            finally:
                conn.close()
        else:
            conn = self._get_sqlite_conn()
            try:
                cur = conn.execute(
                    "UPDATE query_history SET is_favorite = CASE WHEN is_favorite = 1 THEN 0 ELSE 1 END WHERE id = ?",
                    (item_id,),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def delete_history(self, item_id: int) -> bool:
        if self.engine == "mysql":
            conn = self._get_mysql_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM query_history WHERE id = %s", (item_id,))
                    return cur.rowcount > 0
            finally:
                conn.close()
        else:
            conn = self._get_sqlite_conn()
            try:
                cur = conn.execute("DELETE FROM query_history WHERE id = ?", (item_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def clear_history(self) -> int:
        if self.engine == "mysql":
            conn = self._get_mysql_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM query_history")
                    return cur.rowcount
            finally:
                conn.close()
        else:
            conn = self._get_sqlite_conn()
            try:
                cur = conn.execute("DELETE FROM query_history")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()


def parse_ddl_to_schema(ddl: str) -> list[dict[str, Any]]:
    """Parse one or more CREATE TABLE statements into the structured schema JSON format."""
    tables: list[dict[str, Any]] = []
    if not ddl or not ddl.strip():
        return tables

    pattern = re.compile(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?\s*\((.*?)\)\s*;",
        re.IGNORECASE | re.DOTALL,
    )
    for m in pattern.finditer(ddl if ddl.strip().endswith(";") else ddl.strip() + ";"):
        tname = m.group(1)
        body = m.group(2)
        columns: list[dict[str, Any]] = []
        fk_map: dict[str, str] = {}

        # Split by top-level commas
        parts = []
        buf = []
        depth = 0
        for ch in body:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
                continue
            buf.append(ch)
        if buf:
            parts.append("".join(buf).strip())

        for line in parts:
            if not line:
                continue
            fk_match = re.search(
                r"FOREIGN\s+KEY\s*\(\s*[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?\s*\)\s*REFERENCES\s+[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?\s*\(\s*[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?\s*\)",
                line,
                re.IGNORECASE,
            )
            if fk_match:
                fk_map[fk_match.group(1).lower()] = f"{fk_match.group(2)}.{fk_match.group(3)}"
                continue
            if re.match(r"^(?:PRIMARY\s+KEY|UNIQUE|KEY|INDEX|CONSTRAINT|CHECK)\b", line, re.IGNORECASE):
                continue
            col_match = re.match(r"^[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?\s+([A-Za-z0-9_()., ]+)", line)
            if col_match:
                cname = col_match.group(1)
                raw_type = col_match.group(2).strip().split()[0]
                if "DECIMAL" in col_match.group(2).upper():
                    dm = re.search(r"DECIMAL\s*\([^)]+\)", col_match.group(2), re.IGNORECASE)
                    if dm:
                        raw_type = dm.group(0).upper().replace(" ", "")
                is_pk = bool(re.search(r"\bPRIMARY\s+KEY\b", line, re.IGNORECASE))
                inline_fk = re.search(
                    r"REFERENCES\s+[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?\s*\(\s*[`\"]?([A-Za-z_][A-Za-z0-9_]*)[`\"]?\s*\)",
                    line,
                    re.IGNORECASE,
                )
                fk_val = f"{inline_fk.group(1)}.{inline_fk.group(2)}" if inline_fk else ""
                columns.append({
                    "name": cname,
                    "type": raw_type.upper(),
                    "primary_key": is_pk,
                    "foreign_key": fk_val,
                })

        for col in columns:
            if not col["foreign_key"] and col["name"].lower() in fk_map:
                col["foreign_key"] = fk_map[col["name"].lower()]

        if columns:
            tables.append({"name": tname, "columns": columns})

    return tables
