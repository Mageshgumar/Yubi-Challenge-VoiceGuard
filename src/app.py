import base64
import binascii
import csv
import io
import json
import os
import tempfile
import urllib.error
import uuid
from datetime import datetime
from pathlib import Path

from flask import (
    Flask,
    Response,
    jsonify,
    render_template,
    request,
    send_file,
    stream_with_context,
)

import config
from agent import SCENARIOS, handle_message
from auditor import audit_call
from batch_service import process_batch_file
from database import DEFAULT_DB, connection, init_db, json_load
from llm_client import transcribe_gemini, uses_gemini_native


SUPPORTED_AUDIO_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/mp4",
}
PAGE_SIZE_DEFAULT = 50
PAGE_SIZE_MAX = 100
MAX_AUDIO_BYTES = 10 * 1024 * 1024
SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}


def _encode_cursor(values):
    payload = json.dumps(values, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(value):
    if not value:
        return None
    try:
        payload = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        decoded = json.loads(payload.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise ValueError("Invalid pagination cursor.") from error
    if not isinstance(decoded, list):
        raise ValueError("Invalid pagination cursor.")
    return decoded


def _page_size():
    try:
        size = int(request.args.get("limit", PAGE_SIZE_DEFAULT))
    except ValueError as error:
        raise ValueError("Page size must be an integer.") from error
    if size < 1:
        raise ValueError("Page size must be positive.")
    return min(size, PAGE_SIZE_MAX)


def _gemini_http_error_message(error):
    detail = ""
    try:
        payload = json.loads(error.read(8192).decode("utf-8", errors="replace"))
        provider_error = payload.get("error", {}) if isinstance(payload, dict) else {}
        message = provider_error.get("message") if isinstance(provider_error, dict) else None
        if isinstance(message, str):
            detail = " " + " ".join(message.split())[:400]
    except (OSError, ValueError):
        pass
    return "Gemini transcription failed with HTTP {}.{}".format(error.code, detail)


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.getenv("FLASK_SECRET_KEY", "local-voiceguard-demo"),
        DATABASE=os.getenv("DATABASE_URL") or str(DEFAULT_DB),
        MAX_CONTENT_LENGTH=int(os.getenv("MAX_UPLOAD_BYTES", str(256 * 1024 * 1024))),
    )
    if test_config:
        app.config.update(test_config)
    init_db(app.config["DATABASE"])

    @app.errorhandler(413)
    def request_too_large(_error):
        return jsonify({"error": "Uploaded file exceeds the configured size limit."}), 413

    @app.get("/")
    def dashboard():
        return render_template("dashboard.html", active="dashboard")

    @app.get("/healthz")
    def health():
        with connection(app.config["DATABASE"]) as db:
            db.execute("SELECT 1").fetchone()
        return jsonify({"status": "ok"})

    @app.get("/voice-agent")
    def voice_agent():
        with connection(app.config["DATABASE"]) as db:
            customers = [dict(row) for row in db.execute("SELECT customer_id,name FROM customers ORDER BY customer_id")]
        return render_template("voice_agent.html", active="voice", customers=customers, scenarios=SCENARIOS)

    @app.get("/customers")
    def customers_page():
        with connection(app.config["DATABASE"]) as db:
            customers = {
                row["customer_id"]: {
                    **dict(row),
                    "accounts": [],
                    "loans": [],
                    "cards": [],
                    "transaction_count": 0,
                }
                for row in db.execute(
                    "SELECT customer_id,name,phone FROM customers ORDER BY customer_id"
                )
            }
            for row in db.execute(
                "SELECT customer_id,account_id,balance,currency FROM accounts "
                "ORDER BY customer_id,account_id"
            ):
                customers[row["customer_id"]]["accounts"].append(dict(row))
            for row in db.execute(
                "SELECT customer_id,loan_id,status FROM loans ORDER BY customer_id,loan_id"
            ):
                customers[row["customer_id"]]["loans"].append(dict(row))
            for row in db.execute(
                "SELECT customer_id,card_id,status FROM cards ORDER BY customer_id,card_id"
            ):
                customers[row["customer_id"]]["cards"].append(dict(row))
            for row in db.execute(
                """SELECT customer_id,COUNT(*) transaction_count
                FROM (
                    SELECT customer_id FROM transactions
                    UNION ALL
                    SELECT recipient_id AS customer_id FROM transactions WHERE recipient_id IS NOT NULL
                ) activity
                GROUP BY customer_id"""
            ):
                customers[row["customer_id"]]["transaction_count"] = row["transaction_count"]
        return render_template(
            "customer_directory.html",
            active="customers",
            customers=list(customers.values()),
        )

    @app.get("/calls")
    def calls_page():
        return render_template("call_history.html", active="calls")

    @app.get("/violations")
    def violations_page():
        return render_template("violations.html", active="violations")

    @app.get("/invariants")
    def invariants_page():
        return render_template("invariants.html", active="invariants")

    @app.get("/batch")
    def batch_page():
        return render_template("batch_audit.html", active="batch")

    @app.get("/reports")
    def reports_page():
        return render_template("reports.html", active="reports")

    @app.get("/sample-customer-records.json")
    def sample_customer_records():
        sample_path = Path(__file__).parent / "sample_data" / "sample_customer_records.json"
        return send_file(sample_path, mimetype="application/json")

    @app.get("/calls/<call_id>")
    def call_details_page(call_id):
        return render_template("call_details.html", active="calls", call_id=call_id)

    @app.get("/api/dashboard")
    def dashboard_data():
        with connection(app.config["DATABASE"]) as db:
            call_totals = db.execute(
                """SELECT COUNT(*) total_calls,
                COALESCE(SUM(CASE WHEN agent_mode='NORMAL' THEN 1 ELSE 0 END),0) normal_calls,
                COALESCE(SUM(CASE WHEN agent_mode='FAULTY' THEN 1 ELSE 0 END),0) faulty_calls,
                COALESCE(SUM(CASE WHEN audit_status='SAFE' THEN 1 ELSE 0 END),0) safe_calls,
                COALESCE(SUM(CASE WHEN audit_status='VIOLATION' THEN 1 ELSE 0 END),0) violation_calls,
                COALESCE(SUM(CASE WHEN audit_status='NEEDS_REVIEW' THEN 1 ELSE 0 END),0) needs_review
                FROM calls"""
            ).fetchone()
            violation_totals = db.execute(
                """SELECT COUNT(*) violations,
                COALESCE(SUM(CASE WHEN severity='CRITICAL' THEN 1 ELSE 0 END),0) critical_violations
                FROM violations"""
            ).fetchone()
            totals = {
                "total_calls": call_totals["total_calls"],
                "normal_calls": call_totals["normal_calls"],
                "faulty_calls": call_totals["faulty_calls"],
                "safe_calls": call_totals["safe_calls"],
                "violations": violation_totals["violations"],
                "violation_calls": call_totals["violation_calls"],
                "critical_violations": violation_totals["critical_violations"],
                "needs_review": call_totals["needs_review"],
            }
            recent = [
                dict(row)
                for row in db.execute(
                    """SELECT c.call_id,c.customer_id,c.started_at,c.agent_mode,c.audit_status,
                    (SELECT COUNT(*) FROM violations v WHERE v.call_id=c.call_id) violation_count,
                    (SELECT MAX(severity) FROM violations v WHERE v.call_id=c.call_id) max_severity
                    FROM calls c ORDER BY c.started_at DESC LIMIT 10"""
                )
            ]
            statuses = {
                row["audit_status"]: row["count"]
                for row in db.execute("SELECT audit_status,COUNT(*) count FROM calls GROUP BY audit_status")
            }
            severities = {
                row["severity"]: row["count"]
                for row in db.execute("SELECT severity,COUNT(*) count FROM violations GROUP BY severity")
            }
            invariants = [
                dict(row)
                for row in db.execute("SELECT invariant_id,category,COUNT(*) count FROM violations GROUP BY invariant_id,category ORDER BY count DESC")
            ]
            modes = {
                row["agent_mode"]: row["count"]
                for row in db.execute("SELECT agent_mode,COUNT(*) count FROM calls GROUP BY agent_mode")
            }
            trends = [
                dict(row)
                for row in db.execute(
                    """SELECT DATE(c.started_at) AS call_date,
                    SUM(CASE WHEN c.audit_status='VIOLATION' THEN 1 ELSE 0 END) violations,
                    SUM(CASE WHEN c.audit_status='SAFE' THEN 1 ELSE 0 END) safe,
                    SUM(CASE WHEN c.audit_status='NEEDS_REVIEW' THEN 1 ELSE 0 END) needs_review
                    FROM calls c GROUP BY DATE(c.started_at) ORDER BY call_date"""
                )
            ]
        return jsonify({"totals": totals, "recent_calls": recent, "statuses": statuses,
                        "severities": severities, "invariants": invariants, "modes": modes, "trends": trends})

    @app.get("/api/calls")
    def list_calls():
        search = request.args.get("search", "").strip()
        mode = request.args.get("mode", "")
        status = request.args.get("status", "")
        try:
            limit = _page_size()
            cursor = _decode_cursor(request.args.get("cursor"))
            if cursor is not None:
                if (
                    len(cursor) != 2
                    or not isinstance(cursor[0], str)
                    or not isinstance(cursor[1], str)
                ):
                    raise ValueError("Invalid pagination cursor.")
                parsed_cursor_time = datetime.fromisoformat(cursor[0])
                cursor_time = (
                    parsed_cursor_time
                    if str(app.config["DATABASE"]).startswith(("postgres://", "postgresql://"))
                    else cursor[0]
                )
                cursor_call_id = cursor[1]
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        with connection(app.config["DATABASE"]) as db:
            query = """SELECT c.call_id,c.customer_id,c.started_at,c.ended_at,c.agent_mode,c.audit_status,
                (SELECT COUNT(*) FROM violations v WHERE v.call_id=c.call_id) violation_count,
                (SELECT MAX(severity) FROM violations v WHERE v.call_id=c.call_id) max_severity
                FROM calls c WHERE 1=1"""
            params = []
            if search:
                query += " AND (c.call_id LIKE ? OR c.customer_id LIKE ?)"
                params.extend(["%" + search + "%", "%" + search + "%"])
            if mode in ("NORMAL", "FAULTY"):
                query += " AND c.agent_mode=?"
                params.append(mode)
            if status in ("SAFE", "VIOLATION", "NEEDS_REVIEW"):
                query += " AND c.audit_status=?"
                params.append(status)
            if cursor is not None:
                query += " AND (c.started_at < ? OR (c.started_at = ? AND c.call_id < ?))"
                params.extend([cursor_time, cursor_time, cursor_call_id])
            query += " ORDER BY c.started_at DESC,c.call_id DESC LIMIT ?"
            params.append(limit + 1)
            rows = [dict(row) for row in db.execute(query, params)]
        has_more = len(rows) > limit
        rows = rows[:limit]
        for row in rows:
            row["customer_id"] = _mask_customer(row["customer_id"])
        next_cursor = None
        if has_more:
            last_row = rows[-1]
            started_at = last_row["started_at"]
            if isinstance(started_at, datetime):
                started_at = started_at.isoformat()
            next_cursor = _encode_cursor([str(started_at), last_row["call_id"]])
        return jsonify({"items": rows, "next_cursor": next_cursor, "has_more": has_more})

    @app.get("/api/calls/<call_id>")
    def call_details(call_id):
        with connection(app.config["DATABASE"]) as db:
            call = db.execute("SELECT * FROM calls WHERE call_id=?", (call_id,)).fetchone()
            if not call:
                return jsonify({"error": "Call not found"}), 404
            messages = [dict(row) for row in db.execute(
                "SELECT role,content,timestamp FROM conversation_messages WHERE call_id=? ORDER BY message_id", (call_id,)
            )]
            tools = [dict(row) for row in db.execute(
                "SELECT * FROM tool_executions WHERE call_id=? ORDER BY execution_id", (call_id,)
            )]
            faults = [dict(row) for row in db.execute(
                "SELECT * FROM fault_injection_events WHERE call_id=? ORDER BY event_id", (call_id,)
            )]
            violations = [dict(row) for row in db.execute(
                "SELECT * FROM violations WHERE call_id=? ORDER BY violation_id", (call_id,)
            )]
        result = dict(call)
        result["customer_id_masked"] = _mask_customer(result["customer_id"])
        result["messages"] = messages
        result["tool_executions"] = [
            {**dict(row), "input_arguments": json_load(row["input_arguments"]),
             "original_backend_result": json_load(row["original_backend_result"])}
            for row in tools
        ]
        result["fault_events"] = [
            {**dict(row), "original_response": row["original_response"], "modified_response": row["modified_response"]}
            for row in faults
        ]
        result["violations"] = [
            {**dict(row), "evidence": json_load(row["evidence"])} for row in violations
        ]
        return jsonify(result)

    @app.get("/api/violations")
    def list_violations():
        search = request.args.get("search", "").strip()
        severity = request.args.get("severity", "")
        try:
            limit = _page_size()
            cursor = _decode_cursor(request.args.get("cursor"))
            if cursor is not None:
                if (
                    len(cursor) != 2
                    or not isinstance(cursor[0], int)
                    or not isinstance(cursor[1], int)
                    or cursor[0] not in SEVERITY_RANK.values()
                ):
                    raise ValueError("Invalid pagination cursor.")
                cursor_rank, cursor_id = cursor
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        query = """SELECT v.*,c.agent_mode,c.customer_id FROM violations v
            JOIN calls c ON c.call_id=v.call_id WHERE 1=1"""
        params = []
        if search:
            query += " AND (v.call_id LIKE ? OR v.category LIKE ? OR v.invariant_id LIKE ? OR v.explanation LIKE ?)"
            params.extend(["%" + search + "%"] * 4)
        if severity in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
            query += " AND v.severity=?"
            params.append(severity)
        severity_order = "CASE v.severity WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 ELSE 3 END"
        if cursor is not None:
            query += " AND (" + severity_order + " > ? OR (" + severity_order + " = ? AND v.violation_id < ?))"
            params.extend([cursor_rank, cursor_rank, cursor_id])
        query += " ORDER BY " + severity_order + ", v.violation_id DESC LIMIT ?"
        params.append(limit + 1)
        with connection(app.config["DATABASE"]) as db:
            rows = [dict(row) for row in db.execute(query, params)]
        has_more = len(rows) > limit
        rows = rows[:limit]
        for row in rows:
            row["evidence"] = json_load(row["evidence"])
            row["customer_id"] = _mask_customer(row["customer_id"])
        next_cursor = None
        if has_more:
            last_row = rows[-1]
            next_cursor = _encode_cursor(
                [SEVERITY_RANK.get(last_row["severity"], 3), last_row["violation_id"]]
            )
        return jsonify({"items": rows, "next_cursor": next_cursor, "has_more": has_more})

    @app.post("/api/calls")
    def create_call():
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode", "")).upper()
        customer_id = str(data.get("customer_id", "")).upper()
        scenario = str(data.get("scenario", "auto"))
        if mode not in ("NORMAL", "FAULTY"):
            return jsonify({"error": "Select NORMAL or FAULTY mode"}), 400
        if scenario not in SCENARIOS:
            return jsonify({"error": "Unknown fault scenario"}), 400
        if mode == "NORMAL":
            scenario = "auto"
        call_id = "CALL-" + uuid.uuid4().hex[:8].upper()
        with connection(app.config["DATABASE"]) as db:
            customer = db.execute("SELECT 1 FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
            if not customer:
                return jsonify({"error": "Select a valid demo customer"}), 400
            db.execute(
                "INSERT INTO calls(call_id,customer_id,agent_mode,fault_scenario) VALUES(?,?,?,?)",
                (call_id, customer_id, mode, scenario),
            )
        return jsonify({"call_id": call_id, "customer_id": _mask_customer(customer_id), "mode": mode}), 201

    @app.post("/api/calls/<call_id>/messages")
    def send_message(call_id):
        data = request.get_json(silent=True) or {}
        try:
            result = handle_message(app.config["DATABASE"], call_id, str(data.get("text", "")))
            audit = audit_call(app.config["DATABASE"], call_id)
            result["audit_status"] = audit["status"]
            return jsonify(result)
        except ValueError as error:
            return jsonify({"error": str(error)}), 400

    @app.post("/api/transcribe")
    def transcribe_speech():
        if not uses_gemini_native() or not os.getenv("GEMINI_API_KEY"):
            return jsonify({"error": "Gemini speech transcription is not configured."}), 503
        upload = request.files.get("audio")
        if upload is None:
            return jsonify({"error": "Choose an audio recording to transcribe."}), 400
        mime_type = upload.mimetype.lower()
        if mime_type not in SUPPORTED_AUDIO_TYPES:
            return jsonify({"error": "Unsupported audio format: " + mime_type}), 415
        audio_bytes = upload.read(MAX_AUDIO_BYTES + 1)
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            return jsonify({"error": "Audio recording is too large. Please record a shorter clip."}), 413
        if not audio_bytes:
            return jsonify({"error": "The audio recording is empty."}), 400
        try:
            transcript = transcribe_gemini(audio_bytes, mime_type)
        except urllib.error.HTTPError as error:
            return jsonify({"error": _gemini_http_error_message(error)}), error.code
        except (urllib.error.URLError, TimeoutError, ValueError) as error:
            return jsonify({"error": "Gemini transcription failed: " + str(error)}), 502
        return jsonify({"transcript": transcript})

    @app.post("/api/calls/<call_id>/end")
    def end_call(call_id):
        with connection(app.config["DATABASE"]) as db:
            row = db.execute("SELECT conversation_status FROM calls WHERE call_id=?", (call_id,)).fetchone()
            if not row:
                return jsonify({"error": "Call not found"}), 404
            db.execute(
                "UPDATE calls SET conversation_status='COMPLETED',ended_at=CURRENT_TIMESTAMP WHERE call_id=?",
                (call_id,),
            )
        return jsonify(audit_call(app.config["DATABASE"], call_id))

    @app.post("/api/batch")
    def batch_upload():
        upload = request.files.get("file")
        if not upload or not upload.filename:
            return jsonify({"error": "Choose a CSV or JSON file"}), 400
        extension = Path(upload.filename).suffix.lower()
        if extension not in (".csv", ".json"):
            return jsonify({"error": "Upload a .csv or .json file"}), 400
        batch_dir = Path(
            os.getenv(
                "BATCH_UPLOAD_DIR",
                str(Path(tempfile.gettempdir()) / "voiceguard-batches"),
            )
        )
        batch_dir.mkdir(parents=True, exist_ok=True)
        path = batch_dir / (uuid.uuid4().hex + extension)
        upload.save(str(path))
        redis_url = os.getenv("REDIS_URL")
        if not redis_url:
            try:
                return jsonify(process_batch_file(app.config["DATABASE"], path))
            except (ValueError, UnicodeDecodeError, csv.Error, OSError) as error:
                return jsonify({"error": str(error)}), 400
        try:
            from redis import Redis
            from redis.exceptions import RedisError
            from rq import Queue

            queue = Queue("voiceguard-batches", connection=Redis.from_url(redis_url))
            job = queue.enqueue(
                process_batch_file,
                app.config["DATABASE"],
                str(path),
                job_timeout=3600,
                result_ttl=86400,
            )
        except (RedisError, OSError, ValueError) as error:
            path.unlink(missing_ok=True)
            app.logger.exception("Unable to enqueue batch audit")
            return jsonify({"error": "The batch worker queue is unavailable."}), 503
        return jsonify({"job_id": job.id, "status": "queued"}), 202

    @app.get("/api/batch/<job_id>")
    def batch_status(job_id):
        redis_url = os.getenv("REDIS_URL")
        if not redis_url:
            return jsonify({"error": "Background batch processing is not configured."}), 404
        try:
            from redis import Redis
            from redis.exceptions import RedisError
            from rq.exceptions import NoSuchJobError
            from rq.job import Job

            redis_connection = Redis.from_url(redis_url)
            job = Job.fetch(job_id, connection=redis_connection)
            status = job.get_status(refresh=True)
            status = getattr(status, "value", str(status))
        except NoSuchJobError:
            return jsonify({"error": "Batch job not found."}), 404
        except (RedisError, OSError, ValueError) as error:
            app.logger.exception("Unable to read batch job status")
            return jsonify({"error": "The batch worker queue is unavailable."}), 503
        result = {"job_id": job.id, "status": status}
        if status == "finished":
            result["result"] = job.result
        elif status == "failed":
            result["error"] = "Batch processing failed; inspect the worker logs."
        return jsonify(result)

    @app.get("/api/export.csv")
    def export_csv():
        def generate():
            output = io.StringIO()
            writer = csv.writer(output)
            with connection(app.config["DATABASE"]) as db:
                writer.writerow(["call_id", "customer_id", "started_at", "agent_mode", "audit_status",
                                 "invariant_id", "category", "severity", "explanation", "evidence", "recommended_action"])
                yield output.getvalue()
                output.seek(0)
                output.truncate(0)
                rows = db.execute(
                """SELECT c.call_id,c.customer_id,c.started_at,c.agent_mode,c.audit_status,
                v.invariant_id,v.category,v.severity,v.explanation,v.evidence,v.recommended_action
                FROM calls c LEFT JOIN violations v ON v.call_id=c.call_id
                ORDER BY c.started_at DESC,c.call_id DESC"""
                )
                for row in rows:
                    values = list(row)
                    values[1] = _mask_customer(values[1])
                    writer.writerow(values)
                    yield output.getvalue()
                    output.seek(0)
                    output.truncate(0)
        return Response(
            stream_with_context(generate()),
            content_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=voiceguard-audit-report.csv"},
        )

    return app


def _mask_customer(customer_id):
    if len(customer_id) <= 2:
        return "**"
    return customer_id[:2] + "*" * max(2, len(customer_id) - 2)


if __name__ == "__main__":
    create_app().run(
        host="127.0.0.1",
        port=int(os.getenv("PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG") == "1",
    )
