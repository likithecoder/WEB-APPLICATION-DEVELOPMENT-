"""Automated test suite for SQL Query Generator backend & security checks."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Use isolated temp SQLite database during tests
_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()
os.environ["DB_ENGINE"] = "sqlite"
os.environ["LLM_PROVIDER"] = "local"
os.environ["SQLITE_DB_PATH"] = _tmp_db.name

from app import create_app  # noqa: E402
from db import SCHEMA_PRESETS, parse_ddl_to_schema  # noqa: E402
from sql_engine.explainer import explain_sql  # noqa: E402
from sql_engine.validator import auto_fix_sql, is_safe_select, validate_sql  # noqa: E402


def run_all() -> None:
    # 1. Security / SQL Injection blocking
    assert is_safe_select("SELECT * FROM customers;")[0] is True
    assert is_safe_select("SELECT * FROM orders WHERE status = 'deleted';")[0] is True
    assert is_safe_select("DELETE FROM customers;")[0] is False
    assert is_safe_select("DROP TABLE customers;")[0] is False
    assert is_safe_select("SELECT * FROM customers; DROP TABLE orders;")[0] is False
    assert is_safe_select("SELECT * FROM customers WHERE name = '' OR 1=1 --")[0] is False
    assert is_safe_select("SELECT SLEEP(5);")[0] is False
    assert is_safe_select("SELECT * FROM mysql.user;")[0] is False
    print("[PASS] Security & SQL injection guards")

    # 2. Error detection & Auto-fix
    fixed, fixes = auto_fix_sql(
        "SELCT TOP 5 name, FROM custmers WHERE email = NULL",
        dialect="mysql",
        schema=SCHEMA_PRESETS["ecommerce"]["tables"],
    )
    assert "SELECT" in fixed and "LIMIT 5" in fixed and "IS NULL" in fixed and "customers" in fixed
    assert len(fixes) >= 3

    report = validate_sql(
        "SELECT category, SUM(price) FROM products;",
        dialect="mysql",
        schema=SCHEMA_PRESETS["ecommerce"]["tables"],
    )
    assert report["valid"] is False
    assert any(e["code"] == "GROUP_BY" for e in report["errors"])
    assert "GROUP BY category" in report["suggested_sql"]
    print("[PASS] Error detection & auto-fix")

    # 3. Explanation
    exp = explain_sql(
        "SELECT c.name, COUNT(o.id) AS total_orders FROM customers c LEFT JOIN orders o ON c.id = o.customer_id GROUP BY c.id, c.name ORDER BY total_orders DESC LIMIT 5;",
        dialect="mysql",
    )
    assert exp["complexity"] in ("Intermediate", "Advanced")
    assert len(exp["breakdown"]) >= 4
    print("[PASS] Plain-English SQL explainer")

    # 4. DDL parser
    parsed = parse_ddl_to_schema(
        "CREATE TABLE books (id INT PRIMARY KEY, title VARCHAR(100), author_id INT, FOREIGN KEY (author_id) REFERENCES authors(id));"
    )
    assert len(parsed) == 1 and parsed[0]["name"] == "books"
    assert parsed[0]["columns"][2]["foreign_key"] == "authors.id"
    print("[PASS] DDL parser")

    # 5. Flask API End-to-End
    app = create_app()
    client = app.test_client()

    assert client.get("/").status_code == 200
    health = client.get("/api/health").get_json()
    assert health["status"] == "ok" and health["database"]["engine"] == "sqlite"

    gen = client.post("/api/generate", json={
        "prompt": "Find the top 5 customers by total spending",
        "dialect": "mysql",
        "schema_preset": "ecommerce",
        "schema": SCHEMA_PRESETS["ecommerce"]["tables"],
    })
    assert gen.status_code == 200
    gen_data = gen.get_json()
    assert "SELECT" in gen_data["sql"].upper()
    assert gen_data["validation"]["safe"] is True

    exec_res = client.post("/api/execute", json={"sql": gen_data["sql"]})
    assert exec_res.status_code == 200
    exec_data = exec_res.get_json()
    assert exec_data["ok"] is True and exec_data["row_count"] >= 1

    # Complex query test: revenue by category
    gen2 = client.post("/api/generate", json={
        "prompt": "Show total revenue by product category sorted highest first",
        "dialect": "postgresql",
        "schema": SCHEMA_PRESETS["ecommerce"]["tables"],
    })
    assert gen2.status_code == 200
    assert "GROUP BY" in gen2.get_json()["sql"].upper()
    assert client.post("/api/execute", json={"sql": gen2.get_json()["sql"]}).status_code == 200

    # Block unsafe query execution
    bad_exec = client.post("/api/execute", json={"sql": "DROP TABLE customers;"})
    assert bad_exec.status_code == 400

    # History endpoints
    hist = client.get("/api/history").get_json()
    assert hist["count"] >= 2
    first_id = hist["items"][0]["id"]
    assert client.post(f"/api/history/{first_id}/favorite").status_code == 200
    assert client.delete(f"/api/history/{first_id}").status_code == 200
    assert client.delete("/api/history").status_code == 200
    print("[PASS] All Flask API endpoints")

    os.unlink(_tmp_db.name)
    print("\nALL TESTS PASSED SUCCESSFULLY!")


if __name__ == "__main__":
    run_all()
