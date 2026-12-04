import concurrent.futures
import json
import math
import os
import platform
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from werkzeug.serving import WSGIRequestHandler, make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from app import create_app
from database import connection


CALL_COUNT = 100_000
SEQUENTIAL_REQUESTS = 100
CONCURRENT_WORKERS = 10
CONCURRENT_REQUESTS = 200


class QuietRequestHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        pass


def _request(url):
    started = time.perf_counter()
    with urllib.request.urlopen(url, timeout=30) as response:
        body = json.load(response)
    return time.perf_counter() - started, body


def _percentile(samples, percentile):
    ordered = sorted(samples)
    index = max(0, math.ceil(len(ordered) * percentile) - 1)
    return ordered[index]


def _run_workload(label, url, workers, request_count, expected_rows=None):
    started = time.perf_counter()
    if workers == 1:
        results = [_request(url) for _ in range(request_count)]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(lambda _index: _request(url), range(request_count)))
    elapsed = time.perf_counter() - started
    durations = [duration for duration, _body in results]
    if expected_rows is not None:
        if any(len(body["items"]) != expected_rows for _duration, body in results):
            raise AssertionError("Call-history endpoint returned an unexpected page size.")
    if "dashboard" in url and any(
        body["totals"]["total_calls"] != CALL_COUNT for _duration, body in results
    ):
        raise AssertionError("Dashboard endpoint returned an unexpected call count.")
    print(
        "{}: requests={} workers={} rps={:.2f} p50_ms={:.2f} p95_ms={:.2f}".format(
            label,
            request_count,
            workers,
            request_count / elapsed,
            statistics.median(durations) * 1000,
            _percentile(durations, 0.95) * 1000,
        )
    )


def main():
    with tempfile.TemporaryDirectory(prefix="voiceguard-benchmark-") as directory:
        database_path = str(Path(directory) / "benchmark.sqlite")
        app = create_app({"TESTING": True, "DATABASE": database_path})
        with connection(database_path) as db:
            db.executemany(
                """INSERT INTO calls(
                    call_id,customer_id,agent_mode,started_at,conversation_status,audit_status
                ) VALUES(?,?,?,?,'COMPLETED','SAFE')""",
                (
                    (
                        "SCALE-{:06d}".format(index),
                        "C101",
                        "NORMAL",
                        "2026-01-01 00:00:00",
                    )
                    for index in range(CALL_COUNT)
                ),
            )

        server = make_server(
            "127.0.0.1",
            0,
            app,
            threaded=True,
            request_handler=QuietRequestHandler,
        )
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        base_url = "http://127.0.0.1:{}".format(server.server_port)
        print(
            "Environment: {} | Python {} | SQLite {} | logical_cpus={} | "
            "rows={} | temporary SQLite | threaded loopback WSGI".format(
                platform.platform(),
                platform.python_version(),
                sqlite3.sqlite_version,
                os.cpu_count(),
                CALL_COUNT,
            )
        )
        try:
            workloads = (
                ("call-history", base_url + "/api/calls?limit=100", 100),
                ("dashboard", base_url + "/api/dashboard", None),
            )
            for name, url, expected_rows in workloads:
                _run_workload(
                    name + "-sequential",
                    url,
                    1,
                    SEQUENTIAL_REQUESTS,
                    expected_rows,
                )
                _run_workload(
                    name + "-concurrent",
                    url,
                    CONCURRENT_WORKERS,
                    CONCURRENT_REQUESTS,
                    expected_rows,
                )
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()


if __name__ == "__main__":
    main()
