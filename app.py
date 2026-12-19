"""Flask application entry point for the SQL Query Generator web app."""

from __future__ import annotations

from flask import Flask, jsonify, render_template, request

from config import Config
from db import SCHEMA_PRESETS, DatabaseManager, parse_ddl_to_schema
from sql_engine.explainer import explain_sql
from sql_engine.generator import format_sql, generate_sql
from sql_engine.validator import auto_fix_sql, validate_sql


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["SECRET_KEY"] = Config.SECRET_KEY
    app.config["JSON_SORT_KEYS"] = False

    db = DatabaseManager()

    # ------------------------------------------------------------------
    # Security Headers
    # ------------------------------------------------------------------
    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------
    @app.route("/")
    def index():
        return render_template("index.html")

    # ------------------------------------------------------------------
    # System Info & Presets
    # ------------------------------------------------------------------
    @app.route("/api/health", methods=["GET"])
    def health():
        return jsonify({
            "status": "ok",
            "database": db.status(),
            "llm": Config.llm_status(),
            "dialects": ["mysql", "postgresql", "sqlite"],
            "max_rows": Config.MAX_QUERY_ROWS,
        })

    @app.route("/api/presets", methods=["GET"])
    def presets():
        return jsonify({"presets": list(SCHEMA_PRESETS.values())})

    @app.route("/api/parse-ddl", methods=["POST"])
    def api_parse_ddl():
        data = request.get_json(silent=True) or {}
        ddl = str(data.get("ddl", "")).strip()
        if not ddl:
            return jsonify({"error": "Please paste one or more CREATE TABLE statements."}), 400
        tables = parse_ddl_to_schema(ddl)
        if not tables:
            return jsonify({
                "error": "Could not detect any valid CREATE TABLE statements. Example: CREATE TABLE users (id INT PRIMARY KEY, name VARCHAR(100));"
            }), 400
        return jsonify({"tables": tables, "count": len(tables)})

    # ------------------------------------------------------------------
    # SQL Generation, Explanation, Validation & Formatting
    # ------------------------------------------------------------------
    @app.route("/api/generate", methods=["POST"])
    def api_generate():
        data = request.get_json(silent=True) or {}
        prompt = str(data.get("prompt", "")).strip()
        dialect = str(data.get("dialect", "mysql")).strip().lower()
        schema = data.get("schema")
        preset_id = str(data.get("schema_preset", "ecommerce")).strip()

        if not prompt:
            return jsonify({"error": "Please describe your query in plain English."}), 400
        if len(prompt) < 4:
            return jsonify({"error": "Please provide a slightly longer English description (at least 4 characters)."}), 400
        if len(prompt) > 1500:
            return jsonify({"error": "Prompt is too long. Please keep it under 1,500 characters."}), 400
        if dialect not in ("mysql", "postgresql", "sqlite"):
            return jsonify({"error": "Unsupported database dialect. Choose mysql, postgresql, or sqlite."}), 400
        if not isinstance(schema, list) or len(schema) == 0:
            schema = SCHEMA_PRESETS["ecommerce"]["tables"]

        result = generate_sql(prompt=prompt, dialect=dialect, schema=schema)
        sql_query = result["sql"]

        validation = validate_sql(sql_query, dialect=dialect, schema=schema)
        explanation = explain_sql(sql_query, dialect=dialect)
        if result.get("ai_explanation"):
            explanation["summary"] = result["ai_explanation"]

        # Persist to history automatically
        history_item = None
        try:
            history_item = db.save_history(
                prompt=prompt,
                sql_query=sql_query,
                explanation=explanation["summary"],
                dialect=dialect,
                schema_preset=preset_id,
                engine_used=result["engine_used"],
            )
        except Exception:  # noqa: BLE001
            pass

        return jsonify({
            "sql": sql_query,
            "dialect": dialect,
            "engine_used": result["engine_used"],
            "engine_label": result["engine_label"],
            "note": result.get("note", ""),
            "explanation": explanation,
            "validation": validation,
            "history_item": history_item,
        })

    @app.route("/api/explain", methods=["POST"])
    def api_explain():
        data = request.get_json(silent=True) or {}
        sql = str(data.get("sql", "")).strip()
        dialect = str(data.get("dialect", "mysql")).strip().lower()
        if not sql:
            return jsonify({"error": "Please enter a SQL query to explain."}), 400
        return jsonify({"explanation": explain_sql(sql, dialect=dialect)})

    @app.route("/api/validate", methods=["POST"])
    def api_validate():
        data = request.get_json(silent=True) or {}
        sql = str(data.get("sql", "")).strip()
        dialect = str(data.get("dialect", "mysql")).strip().lower()
        schema = data.get("schema") if isinstance(data.get("schema"), list) else None
        if not sql:
            return jsonify({"error": "Please enter a SQL query to validate."}), 400
        return jsonify({"validation": validate_sql(sql, dialect=dialect, schema=schema)})

    @app.route("/api/fix", methods=["POST"])
    def api_fix():
        data = request.get_json(silent=True) or {}
        sql = str(data.get("sql", "")).strip()
        dialect = str(data.get("dialect", "mysql")).strip().lower()
        schema = data.get("schema") if isinstance(data.get("schema"), list) else None
        if not sql:
            return jsonify({"error": "Please enter a SQL query to fix."}), 400
        fixed_sql, fixes = auto_fix_sql(sql, dialect=dialect, schema=schema)
        validation = validate_sql(fixed_sql, dialect=dialect, schema=schema)
        return jsonify({
            "sql": fixed_sql,
            "fixes": fixes,
            "validation": validation,
            "explanation": explain_sql(fixed_sql, dialect=dialect),
        })

    @app.route("/api/format", methods=["POST"])
    def api_format():
        data = request.get_json(silent=True) or {}
        sql = str(data.get("sql", "")).strip()
        if not sql:
            return jsonify({"error": "Please enter a SQL query to format."}), 400
        return jsonify({"sql": format_sql(sql)})

    # ------------------------------------------------------------------
    # Safe Read-Only Query Execution
    # ------------------------------------------------------------------
    @app.route("/api/execute", methods=["POST"])
    def api_execute():
        data = request.get_json(silent=True) or {}
        sql = str(data.get("sql", "")).strip()
        if not sql:
            return jsonify({"error": "Please enter or generate a SQL query before running it."}), 400

        result = db.execute_select(sql)
        if not result["ok"]:
            return jsonify({"error": result["error"]}), 400
        return jsonify(result)

    # ------------------------------------------------------------------
    # Query History Endpoints
    # ------------------------------------------------------------------
    @app.route("/api/history", methods=["GET"])
    def api_history_list():
        search = request.args.get("search", "").strip()
        dialect = request.args.get("dialect", "").strip().lower()
        items = db.list_history(search=search, dialect=dialect)
        return jsonify({"items": items, "count": len(items)})

    @app.route("/api/history/<int:item_id>/favorite", methods=["POST"])
    def api_history_favorite(item_id: int):
        ok = db.toggle_favorite(item_id)
        if not ok:
            return jsonify({"error": "History entry not found."}), 404
        return jsonify({"ok": True})

    @app.route("/api/history/<int:item_id>", methods=["DELETE"])
    def api_history_delete(item_id: int):
        ok = db.delete_history(item_id)
        if not ok:
            return jsonify({"error": "History entry not found."}), 404
        return jsonify({"ok": True})

    @app.route("/api/history", methods=["DELETE"])
    def api_history_clear():
        removed = db.clear_history()
        return jsonify({"ok": True, "removed": removed})

    # ------------------------------------------------------------------
    # Friendly JSON Error Handlers
    # ------------------------------------------------------------------
    @app.errorhandler(404)
    def not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "API endpoint not found."}), 404
        return render_template("index.html"), 404

    @app.errorhandler(405)
    def method_not_allowed(_err):
        return jsonify({"error": "HTTP method not allowed for this endpoint."}), 405

    @app.errorhandler(500)
    def server_error(_err):
        return jsonify({"error": "An unexpected server error occurred. Please try again."}), 500

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host=Config.HOST, port=Config.PORT, debug=Config.DEBUG)
