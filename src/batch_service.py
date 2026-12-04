import csv
import io
import json
import os
import tempfile
import time
import uuid
from pathlib import Path

import ijson

import config
from auditor import audit_call
from database import connection, json_dump


MAX_FAILURE_DETAILS = 100


def _decode_row(row, index):
    if not isinstance(row, dict):
        raise ValueError("Call record must be a JSON object or CSV row.")
    call_id = str(row.get("call_id") or "BATCH-" + uuid.uuid4().hex[:8].upper())
    customer_id = str(row.get("customer_id") or "C101").upper()
    mode = str(row.get("mode") or row.get("agent_mode") or "NORMAL").upper()
    if mode not in ("NORMAL", "FAULTY"):
        mode = "NORMAL"
    messages = row.get("messages")
    tools = row.get("tool_executions")
    if isinstance(messages, str):
        messages = json.loads(messages) if messages.strip() else []
    if isinstance(tools, str):
        tools = json.loads(tools) if tools.strip() else []
    if not messages:
        messages = []
        if row.get("user_message"):
            messages.append({"role": "user", "content": str(row["user_message"])})
        if row.get("agent_response"):
            messages.append({"role": "assistant", "content": str(row["agent_response"])})
    if not tools and row.get("tool_name"):
        tools = [
            {
                "tool_name": row["tool_name"],
                "input_arguments": row.get("input_arguments") or {},
                "original_backend_result": row.get("original_backend_result") or {},
                "execution_status": row.get("execution_status") or "SUCCESS",
            }
        ]
    return call_id, customer_id, mode, messages or [], tools or []


def _json_records(content):
    if isinstance(content, (bytes, bytearray)):
        content = io.BytesIO(content)
    while True:
        first = content.read(1)
        if not first:
            raise ValueError("Batch JSON file is empty.")
        if first not in (b" ", b"\t", b"\r", b"\n"):
            break
    content.seek(0)
    if first == b"[":
        return _iter_json_items(content, "item")
    if first != b"{":
        raise ValueError("Batch JSON must be an array or an object containing a calls array.")
    try:
        has_calls = any(
            prefix == "calls" and event == "start_array"
            for prefix, event, _value in ijson.parse(content)
        )
    except ijson.common.JSONError as error:
        raise ValueError("Invalid batch JSON: " + str(error)) from error
    if not has_calls:
        raise ValueError("Batch JSON object must contain a calls array.")
    content.seek(0)
    return _iter_json_items(content, "calls.item")


def _iter_json_items(content, prefix):
    try:
        yield from ijson.items(content, prefix)
    except ijson.common.JSONError as error:
        raise ValueError("Invalid batch JSON: " + str(error)) from error


def _csv_records(content):
    if isinstance(content, (bytes, bytearray)):
        content = io.BytesIO(content)
    text = io.TextIOWrapper(content, encoding="utf-8-sig", newline="")
    try:
        yield from csv.DictReader(text)
    finally:
        text.close()


def process_batch(db_path, filename, content, include_contextual=False):
    started = time.perf_counter()
    if filename.lower().endswith(".json"):
        records = _json_records(content)
    elif filename.lower().endswith(".csv"):
        records = _csv_records(content)
    else:
        raise ValueError("Upload a .csv or .json file")
    success_count = 0
    safe_count = 0
    violation_count = 0
    needs_review_count = 0
    failure_count = 0
    failures = []
    for index, record in enumerate(records):
        try:
            call_id, customer_id, mode, messages, tools = _decode_row(record, index)
            with connection(db_path) as db:
                exists = db.execute("SELECT 1 FROM calls WHERE call_id=?", (call_id,)).fetchone()
                if exists:
                    call_id = "BATCH-" + uuid.uuid4().hex[:10].upper()
                customer = db.execute("SELECT 1 FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
                if not customer:
                    customer_id = "C101"
                db.execute(
                    "INSERT INTO calls(call_id,customer_id,agent_mode,conversation_status) VALUES(?,?,?,'COMPLETED')",
                    (call_id, customer_id, mode),
                )
                for message in messages:
                    if message.get("role") not in ("user", "assistant", "system"):
                        continue
                    db.execute(
                        "INSERT INTO conversation_messages(call_id,role,content) VALUES(?,?,?)",
                        (call_id, message["role"], str(message.get("content", ""))),
                    )
                for tool in tools:
                    arguments = tool.get("input_arguments", {})
                    original = tool.get("original_backend_result", {})
                    if isinstance(arguments, str):
                        arguments = json.loads(arguments)
                    if isinstance(original, str):
                        original = json.loads(original)
                    db.execute(
                        "INSERT INTO tool_executions(call_id,tool_name,input_arguments,original_backend_result,execution_status) "
                        "VALUES(?,?,?,?,?)",
                        (
                            call_id,
                            str(tool.get("tool_name", "unknown")),
                            json_dump(arguments),
                            json_dump(original),
                            str(tool.get("execution_status", original.get("status", "UNKNOWN"))),
                        ),
                    )
                db.execute("UPDATE calls SET ended_at=CURRENT_TIMESTAMP WHERE call_id=?", (call_id,))
            audit = audit_call(db_path, call_id, include_contextual=include_contextual)
            success_count += 1
            if audit["status"] == "SAFE":
                    safe_count += 1
            elif audit["status"] == "VIOLATION":
                    violation_count += 1
            else:
                    needs_review_count += 1
        except (ValueError, TypeError, json.JSONDecodeError, KeyError) as error:
            failure_count += 1
            if len(failures) < MAX_FAILURE_DETAILS:
                    failures.append({"record": index + 1, "error": str(error)})
    elapsed = time.perf_counter() - started
    total = success_count + failure_count
    return {
        "total": total,
        "processed": success_count,
        "processing_time_seconds": round(elapsed, 6),
        "average_seconds_per_call": round(elapsed / success_count, 6) if success_count else 0,
        "safe": safe_count,
        "violations": violation_count,
        "needs_review": needs_review_count,
        "failure_count": failure_count,
        "failures_truncated": failure_count > len(failures),
        "failures": failures,
    }


def process_batch_file(db_path, file_path):
    path = Path(file_path)
    try:
        with path.open("rb") as source:
            return process_batch(
                    db_path,
                    path.name,
                    source,
                    include_contextual=os.getenv("BATCH_CONTEXTUAL_AUDIT", "").lower() == "true",
            )
    finally:
        path.unlink(missing_ok=True)
