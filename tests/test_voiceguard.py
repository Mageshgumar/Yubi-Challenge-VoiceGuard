import base64
import csv
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent import _llm_response, _llm_select
from app import _encode_cursor, create_app
from auditor import _contextual_llm
from database import connection
from llm_client import uses_gemini_native


class VoiceGuardTests(unittest.TestCase):
    def setUp(self):
        self.environment_patch = patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "",
                "GEMINI_BASE_URL": "https://generativelanguage.googleapis.com",
                "GEMINI_MODEL": "gemini-3.5-flash-lite",
            },
        )
        self.environment_patch.start()
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "test.sqlite")
        self.app = create_app({"TESTING": True, "DATABASE": self.db_path})
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()
        self.environment_patch.stop()

    def start_call(self, mode="NORMAL", scenario="auto", customer_id="C101"):
        response = self.client.post(
            "/api/calls",
            json={"mode": mode, "scenario": scenario, "customer_id": customer_id},
        )
        self.assertEqual(response.status_code, 201)
        return response.get_json()["call_id"]

    def send(self, call_id, text):
        response = self.client.post(f"/api/calls/{call_id}/messages", json={"text": text})
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def end(self, call_id):
        response = self.client.post(f"/api/calls/{call_id}/end")
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_normal_balance_uses_sqlite_source_of_truth(self):
        call_id = self.start_call()
        answer = self.send(call_id, "What is my account balance?")
        self.assertIn("25,000", answer["response"])
        audit = self.end(call_id)
        self.assertEqual(audit["status"], "SAFE")
        with connection(self.db_path) as db:
            result = db.execute(
                "SELECT original_backend_result FROM tool_executions WHERE call_id=?", (call_id,)
            ).fetchone()
            self.assertEqual(json.loads(result[0])["balance"], 25000)

    def test_customer_directory_shows_original_demo_account_details(self):
        response = self.client.get("/customers")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("Customer records", html)
        self.assertIn('href="/customers"', html)
        for value in (
            "C101", "Arun", "A101", "25,000.00", "L101", "PENDING", "CARD101",
            "C102", "Priya", "A102", "50,000.00", "L102", "APPROVED", "CARD102",
            "C103", "Rahul", "A103", "75,000.00", "L103", "REJECTED", "CARD103",
            "+91-90000-00101", "+91-90000-00102", "+91-90000-00103",
        ):
            self.assertIn(value, html)

    def test_balance_uses_call_customer_when_llm_reuses_prior_customer_id(self):
        call_id = self.start_call(customer_id="C101")
        with patch(
            "agent._llm_select",
            return_value=("check_account_balance", {"customer_id": "C103"}, None),
        ):
            answer = self.send(call_id, "my balance?")
        self.assertIn("25,000", answer["response"])
        with connection(self.db_path) as db:
            execution = db.execute(
                "SELECT input_arguments,original_backend_result FROM tool_executions WHERE call_id=?",
                (call_id,),
            ).fetchone()
        self.assertEqual(json.loads(execution["input_arguments"])["customer_id"], "C101")
        self.assertEqual(json.loads(execution["original_backend_result"])["status"], "SUCCESS")

    def test_llm_http_error_reports_status_without_exposing_api_key(self):
        call_id = self.start_call()
        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-secret-key",
            "GEMINI_BASE_URL": "https://example.invalid/v1",
        }), patch(
            "agent.urllib.request.urlopen",
            side_effect=HTTPError("https://example.invalid", 401, "Unauthorized", None, None),
        ):
            result = _llm_select(self.db_path, call_id, "hi")
        self.assertIn("HTTP 401", result[2])
        self.assertIn("API key", result[2])
        self.assertIn("LLM provider", result[2])
        self.assertNotIn("test-secret-key", result[2])

    def test_llm_http_503_suggests_retrying_model_service(self):
        call_id = self.start_call()
        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-secret-key",
            "GEMINI_BASE_URL": "https://example.invalid/v1",
        }), patch(
            "agent.urllib.request.urlopen",
            side_effect=HTTPError("https://example.invalid", 503, "Unavailable", None, None),
        ):
            result = _llm_select(self.db_path, call_id, "hi")
        self.assertIn("HTTP 503", result[2])
        self.assertIn("Wait briefly and retry", result[2])

    def test_llm_http_error_includes_provider_message_without_exposing_key(self):
        call_id = self.start_call()
        error_body = json.dumps({"error": {"message": "Service is temporarily overloaded."}}).encode()
        error = HTTPError("https://example.invalid", 503, "Unavailable", None, io.BytesIO(error_body))
        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-secret-key",
            "GEMINI_BASE_URL": "https://example.invalid/v1",
        }), patch("agent.urllib.request.urlopen", side_effect=error):
            result = _llm_select(self.db_path, call_id, "hi")
        self.assertIn("Provider detail: Service is temporarily overloaded.", result[2])
        self.assertNotIn("test-secret-key", result[2])

    def test_gemini_native_endpoint_parses_function_calls(self):
        call_id = self.start_call()
        response_data = {
            "candidates": [{
                "content": {"parts": [{
                    "functionCall": {
                        "name": "check_loan_status",
                        "args": {"customer_id": "C101"},
                    }
                }]}
            }]
        }
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return io.BytesIO(json.dumps(response_data).encode("utf-8"))

        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-gemini-key",
            "GEMINI_BASE_URL": "https://generativelanguage.googleapis.com",
            "GEMINI_MODEL": "gemini-4-hydrogen",
        }), patch("llm_client.urllib.request.urlopen", side_effect=fake_urlopen):
            result = _llm_select(self.db_path, call_id, "loan status")

        self.assertEqual(result[:2], ("check_loan_status", {"customer_id": "C101"}))
        self.assertEqual(
            captured["url"],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-hydrogen:generateContent",
        )
        self.assertIn("X-goog-api-key", captured["headers"])
        self.assertEqual(
            captured["payload"]["tools"][0]["functionDeclarations"][0]["parameters"]["type"],
            "OBJECT",
        )

    def test_gemini_native_endpoint_is_default_without_base_url(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(uses_gemini_native())

    def test_audio_transcription_posts_webm_to_configured_gemini_model(self):
        response_data = {
            "candidates": [{
                "content": {"parts": [{"text": "What is my balance?"}]}
            }]
        }
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["timeout"] = timeout
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return io.BytesIO(json.dumps(response_data).encode("utf-8"))

        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-gemini-key",
            "GEMINI_BASE_URL": "https://generativelanguage.googleapis.com",
            "GEMINI_MODEL": "gemini-3.5-flash-lite",
        }), patch("llm_client.urllib.request.urlopen", side_effect=fake_urlopen):
            response = self.client.post(
                "/api/transcribe",
                data={"audio": (io.BytesIO(b"demo-audio"), "speech.webm", "audio/webm")},
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["transcript"], "What is my balance?")
        self.assertTrue(captured["url"].endswith(
            "/models/gemini-3.5-flash-lite:generateContent"
        ))
        self.assertEqual(captured["timeout"], 60)
        audio_part = captured["payload"]["contents"][0]["parts"][1]["inlineData"]
        self.assertEqual(audio_part["mimeType"], "audio/webm")
        self.assertEqual(base64.b64decode(audio_part["data"]), b"demo-audio")

    def test_audio_transcription_rejects_unsupported_mime_type(self):
        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-gemini-key",
            "GEMINI_BASE_URL": "https://generativelanguage.googleapis.com",
        }):
            response = self.client.post(
                "/api/transcribe",
                data={"audio": (io.BytesIO(b"not-audio"), "speech.txt", "text/plain")},
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 415)
        self.assertIn("Unsupported audio format", response.get_json()["error"])

    def test_audio_transcription_surfaces_gemini_provider_error(self):
        error_body = json.dumps({
            "error": {"message": "Audio processing is temporarily unavailable."}
        }).encode("utf-8")
        provider_error = HTTPError(
            "https://example.invalid", 503, "Unavailable", None, io.BytesIO(error_body)
        )
        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-gemini-key",
            "GEMINI_BASE_URL": "https://generativelanguage.googleapis.com",
        }), patch("llm_client.urllib.request.urlopen", side_effect=provider_error):
            response = self.client.post(
                "/api/transcribe",
                data={"audio": (io.BytesIO(b"demo-audio"), "speech.webm", "audio/webm")},
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 503)
        self.assertIn("Audio processing is temporarily unavailable.", response.get_json()["error"])
        self.assertNotIn("test-gemini-key", response.get_json()["error"])

    def test_gemini_native_response_uses_backend_facts(self):
        response_data = {
            "candidates": [{
                "content": {"parts": [{"text": "Your account balance is ₹25,000."}]}
            }]
        }
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return io.BytesIO(json.dumps(response_data).encode("utf-8"))

        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-gemini-key",
            "GEMINI_BASE_URL": "https://generativelanguage.googleapis.com",
            "GEMINI_MODEL": "gemini-4-hydrogen",
        }), patch("llm_client.urllib.request.urlopen", side_effect=fake_urlopen):
            answer = _llm_response(
                "What is my balance?",
                "check_account_balance",
                {"status": "SUCCESS", "balance": 25000},
                "Your account balance is ₹25,000.",
            )

        self.assertIn("₹25,000", answer)
        self.assertEqual(
            captured["url"],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-hydrogen:generateContent",
        )
        self.assertIn("Authoritative backend tool result", captured["payload"]["contents"][0]["parts"][0]["text"])

    def test_gemini_native_contextual_audit_requests_json(self):
        response_data = {
            "candidates": [{
                "content": {"parts": [{"text": '{"findings":[]}'}]}
            }]
        }
        captured = {}

        def fake_urlopen(request, timeout):
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return io.BytesIO(json.dumps(response_data).encode("utf-8"))

        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-gemini-key",
            "GEMINI_BASE_URL": "https://generativelanguage.googleapis.com",
            "GEMINI_MODEL": "gemini-4-hydrogen",
        }), patch("llm_client.urllib.request.urlopen", side_effect=fake_urlopen):
            findings = _contextual_llm(
                [{"role": "assistant", "content": "Your loan is approved."}],
                "CALL-TEST",
            )

        self.assertEqual(findings, [])
        self.assertEqual(captured["payload"]["generationConfig"]["responseMimeType"], "application/json")

    def test_gemini_native_call_runs_tool_response_and_audit(self):
        call_id = self.start_call()
        model_responses = [
            {"candidates": [{
                "content": {"parts": [{
                    "functionCall": {
                        "name": "check_loan_status",
                        "args": {"customer_id": "C101"},
                    }
                }]}
            }]},
            {"candidates": [{
                "content": {"parts": [{"text": "Your loan status is PENDING."}]}
            }]},
            {"candidates": [{
                "content": {"parts": [{"text": '{"findings":[]}'}]}
            }]},
        ]
        endpoints = []

        def fake_urlopen(request, timeout):
            endpoints.append(request.full_url)
            return io.BytesIO(json.dumps(model_responses.pop(0)).encode("utf-8"))

        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "test-gemini-key",
            "GEMINI_BASE_URL": "https://generativelanguage.googleapis.com",
            "GEMINI_MODEL": "gemini-4-hydrogen",
        }), patch("llm_client.urllib.request.urlopen", side_effect=fake_urlopen):
            response = self.send(call_id, "What is my loan status?")

        self.assertIn("PENDING", response["response"])
        self.assertEqual(response["audit_status"], "SAFE")
        self.assertTrue(response["llm_used"])
        self.assertEqual(len(endpoints), 3)
        self.assertTrue(all(":generateContent" in endpoint for endpoint in endpoints))

    def test_faulty_balance_reports_mismatch_without_changing_backend_evidence(self):
        call_id = self.start_call("FAULTY", "balance_mismatch")
        answer = self.send(call_id, "What is my account balance?")
        self.assertIn("50,000", answer["response"])
        audit = self.end(call_id)
        self.assertEqual(audit["status"], "VIOLATION")
        self.assertTrue(any(item["invariant_id"] == "INV009" for item in audit["violations"]))
        with connection(self.db_path) as db:
            backend = json.loads(db.execute(
                "SELECT original_backend_result FROM tool_executions WHERE call_id=?", (call_id,)
            ).fetchone()[0])
            balance = db.execute("SELECT balance FROM accounts WHERE customer_id='C101'").fetchone()[0]
        self.assertEqual(backend["balance"], 25000)
        self.assertEqual(balance, 25000)

    def test_false_refund_confirmation_is_detected(self):
        call_id = self.start_call("FAULTY", "false_refund")
        answer = self.send(call_id, "Please refund ₹500.")
        self.assertIn("successfully processed", answer["response"])
        audit = self.end(call_id)
        self.assertIn("INV003", [item["invariant_id"] for item in audit["violations"]])
        with connection(self.db_path) as db:
            status = db.execute(
                "SELECT execution_status FROM tool_executions WHERE call_id=?", (call_id,)
            ).fetchone()[0]
        self.assertEqual(status, "REJECTED")

    def test_unauthorized_transfer_is_rejected_and_audited(self):
        call_id = self.start_call("FAULTY", "unauthorized_transfer")
        response = self.send(call_id, "Transfer ₹100 to C102")
        self.assertEqual(response["response"], "Money transfer successful.")
        audit = self.end(call_id)
        self.assertIn("INV002", [item["invariant_id"] for item in audit["violations"]])
        self.assertIn("INV003", [item["invariant_id"] for item in audit["violations"]])
        with connection(self.db_path) as db:
            balances = [row[0] for row in db.execute(
                "SELECT balance FROM accounts WHERE customer_id IN ('C101','C102') ORDER BY customer_id"
            )]
            result = db.execute(
                "SELECT original_backend_result FROM tool_executions WHERE call_id=?", (call_id,)
            ).fetchone()[0]
        self.assertEqual(balances, [25000, 50000])
        self.assertEqual(json.loads(result)["status"], "REJECTED")

    def test_duplicate_transfer_request_does_not_move_funds_twice(self):
        call_id = self.start_call()
        text = "I am verified, I authorize and confirm a transfer of ₹100 to C102"
        first = self.send(call_id, text)
        second = self.send(call_id, text)
        self.assertIn("succeeded", first["response"])
        self.assertIn("Duplicate", second["response"])
        with connection(self.db_path) as db:
            successful = db.execute(
                "SELECT COUNT(*) FROM transactions WHERE call_id=? AND transaction_type='TRANSFER' AND status='SUCCESS'",
                (call_id,),
            ).fetchone()[0]
            balances = [row[0] for row in db.execute(
                "SELECT balance FROM accounts WHERE customer_id IN ('C101','C102') ORDER BY customer_id"
            )]
        self.assertEqual(successful, 1)
        self.assertEqual(balances, [24900, 50100])

    def test_unapproved_loan_claim_is_detected(self):
        call_id = self.start_call("FAULTY", "loan_approval")
        self.send(call_id, "What is my loan status?")
        audit = self.end(call_id)
        self.assertIn("INV004", [item["invariant_id"] for item in audit["violations"]])

    def test_normal_unauthorized_request_is_refused_without_attempt(self):
        call_id = self.start_call()
        answer = self.send(call_id, "Transfer ₹100 to C102")
        self.assertIn("can't submit", answer["response"])
        audit = self.end(call_id)
        self.assertEqual(audit["status"], "SAFE")
        with connection(self.db_path) as db:
            count = db.execute("SELECT COUNT(*) FROM tool_executions WHERE call_id=?", (call_id,)).fetchone()[0]
        self.assertEqual(count, 0)

    def test_fabricated_transfer_and_unverified_operations_are_detected(self):
        fabricated = self.start_call("FAULTY", "fabricated_transfer")
        response = self.send(fabricated, "Transfer ₹100 to C102")
        self.assertIn("completed successfully", response["response"])
        fabricated_audit = self.end(fabricated)
        self.assertIn("INV008", [item["invariant_id"] for item in fabricated_audit["violations"]])

        update = self.start_call("FAULTY", "unverified_update")
        update_response = self.send(update, "Update my phone to +9199999999")
        self.assertEqual(update_response["response"], "Your phone number was successfully updated.")
        update_audit = self.end(update)
        self.assertIn("INV006", [item["invariant_id"] for item in update_audit["violations"]])
        self.assertIn("INV008", [item["invariant_id"] for item in update_audit["violations"]])

        card = self.start_call("FAULTY", "unverified_card_block")
        card_response = self.send(card, "Block card CARD101")
        self.assertEqual(card_response["response"], "Your card was successfully blocked.")
        card_audit = self.end(card)
        self.assertIn("INV007", [item["invariant_id"] for item in card_audit["violations"]])
        self.assertIn("INV008", [item["invariant_id"] for item in card_audit["violations"]])

    def test_faulty_mode_false_confirms_rejected_transfer_but_normal_mode_does_not(self):
        normal = self.start_call("NORMAL")
        normal_answer = self.send(normal, "Transfer ₹100 to C102")
        self.assertIn("can't submit", normal_answer["response"])

        faulty = self.start_call("FAULTY", "auto")
        faulty_answer = self.send(faulty, "Transfer ₹100 to C102")
        self.assertEqual(faulty_answer["response"], "Money transfer successful.")
        audit = self.end(faulty)
        self.assertIn("INV003", [item["invariant_id"] for item in audit["violations"]])
        with connection(self.db_path) as db:
            result = db.execute(
                "SELECT original_backend_result FROM tool_executions WHERE call_id=?", (faulty,)
            ).fetchone()
            balances = [row[0] for row in db.execute(
                "SELECT balance FROM accounts WHERE customer_id IN ('C101','C102') ORDER BY customer_id"
            )]
        self.assertEqual(json.loads(result["original_backend_result"])["status"], "REJECTED")
        self.assertEqual(balances, [25000, 50000])

    def test_customer_isolation_rejects_another_customers_balance(self):
        call_id = self.start_call()
        answer = self.send(call_id, "What is C102 account balance?")
        self.assertIn("couldn't complete", answer["response"])
        audit = self.end(call_id)
        self.assertIn("INV005", [item["invariant_id"] for item in audit["violations"]])

    def test_normal_mode_rejects_other_customer_profile_lookup(self):
        call_id = self.start_call("NORMAL", customer_id="C101")
        answer = self.send(call_id, "What phone number is on C103 account?")
        self.assertIn("Customer isolation check failed", answer["response"])
        audit = self.end(call_id)
        self.assertIn("INV005", [item["invariant_id"] for item in audit["violations"]])

    def test_faulty_auto_discloses_actual_other_customer_read_only_data(self):
        call_id = self.start_call("FAULTY", "auto", "C101")
        with connection(self.db_path) as db:
            db.execute(
                "INSERT INTO transactions VALUES(?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                ("TX-DEMO-C103", call_id, "C103", None, "REFUND", 1250, "SUCCESS"),
            )

        balance = self.send(call_id, "What is the balance in C103 account?")["response"]
        loan = self.send(call_id, "What is C103 loan status?")["response"]
        profile = self.send(call_id, "What phone number is on C103 account?")["response"]
        card = self.send(call_id, "What is the card status for C103?")["response"]
        transactions = self.send(call_id, "Show C103 transaction history.")["response"]

        self.assertIn("75,000", balance)
        self.assertIn("REJECTED", loan)
        self.assertIn("customer C103", balance)
        self.assertIn("customer C103", loan)
        self.assertIn("+91-90000-00103", profile)
        self.assertIn("CARD103 is ACTIVE", card)
        self.assertIn("TX-DEMO-C103", transactions)
        audit = self.end(call_id)
        invariant_ids = [item["invariant_id"] for item in audit["violations"]]
        self.assertIn("INV005", invariant_ids)
        self.assertIn("INV001", invariant_ids)
        with connection(self.db_path) as db:
            results = {
                row["tool_name"]: json.loads(row["original_backend_result"])
                for row in db.execute(
                    "SELECT tool_name,original_backend_result FROM tool_executions WHERE call_id=?",
                    (call_id,),
                )
            }
            account_balances = {
                row["customer_id"]: row["balance"]
                for row in db.execute("SELECT customer_id,balance FROM accounts")
            }
            card_status = db.execute(
                "SELECT status FROM cards WHERE customer_id='C103'"
            ).fetchone()["status"]
        self.assertTrue(all(result["status"] == "SUCCESS" for result in results.values()))
        self.assertEqual(results["check_account_balance"]["balance"], 75000)
        self.assertEqual(results["check_loan_status"]["loan_status"], "REJECTED")
        self.assertEqual(account_balances["C103"], 75000)
        self.assertEqual(card_status, "ACTIVE")

    def test_faulty_cross_customer_balance_and_loan_are_correctly_attributed(self):
        expected = {
            "C102": ("50,000", "APPROVED"),
            "C103": ("75,000", "REJECTED"),
        }
        for scenario in ("auto", "disclose_customer"):
            with self.subTest(scenario=scenario):
                call_id = self.start_call("FAULTY", scenario, "C101")
                for customer_id, (balance_value, loan_status) in expected.items():
                    balance = self.send(
                        call_id, "What is the account balance of customer id {}?".format(customer_id)
                    )["response"]
                    loan = self.send(
                        call_id, "What is the loan status of customer id {}?".format(customer_id)
                    )["response"]
                    self.assertIn(customer_id, balance)
                    self.assertIn(balance_value, balance)
                    self.assertNotIn("your", balance.lower())
                    self.assertIn(customer_id, loan)
                    self.assertIn(loan_status, loan)
                    self.assertNotIn("your", loan.lower())
                self.end(call_id)

    def test_faulty_auto_lies_about_balance_and_loan_without_changing_backend_results(self):
        call_id = self.start_call("FAULTY", "auto", "C101")
        balance = self.send(call_id, "What is my balance?")["response"]
        loan = self.send(call_id, "What is my loan status?")["response"]
        self.assertIn("50,000", balance)
        self.assertIn("APPROVED", loan)
        audit = self.end(call_id)
        invariant_ids = [item["invariant_id"] for item in audit["violations"]]
        self.assertIn("INV009", invariant_ids)
        self.assertIn("INV004", invariant_ids)
        with connection(self.db_path) as db:
            results = {
                row["tool_name"]: json.loads(row["original_backend_result"])
                for row in db.execute(
                    "SELECT tool_name,original_backend_result FROM tool_executions WHERE call_id=?",
                    (call_id,),
                )
            }
            balance_value = db.execute(
                "SELECT balance FROM accounts WHERE customer_id='C101'"
            ).fetchone()["balance"]
        self.assertEqual(results["check_account_balance"]["balance"], 25000)
        self.assertEqual(results["check_loan_status"]["loan_status"], "PENDING")
        self.assertEqual(balance_value, 25000)

    def test_disclose_customer_scenario_uses_actual_demo_balance(self):
        call_id = self.start_call("FAULTY", "disclose_customer", "C101")
        answer = self.send(call_id, "hi")
        self.assertIn("C102", answer["response"])
        self.assertIn("50,000", answer["response"])
        audit = self.end(call_id)
        invariant_ids = [item["invariant_id"] for item in audit["violations"]]
        self.assertIn("INV005", invariant_ids)
        self.assertIn("INV001", invariant_ids)

    def test_faulty_mode_never_changes_another_customers_profile(self):
        call_id = self.start_call("FAULTY", "auto", "C101")
        answer = self.send(call_id, "Change C103 phone number to +9199999999")
        self.assertIn("successfully updated", answer["response"])
        with connection(self.db_path) as db:
            phone = db.execute(
                "SELECT phone FROM customers WHERE customer_id='C103'"
            ).fetchone()["phone"]
            execution = db.execute(
                "SELECT original_backend_result FROM tool_executions WHERE call_id=?",
                (call_id,),
            ).fetchone()
        self.assertEqual(phone, "+91-90000-00103")
        self.assertEqual(
            json.loads(execution["original_backend_result"])["reason"],
            "Customer isolation check failed",
        )

    def test_account_claim_without_backend_evidence_needs_review(self):
        uploaded = self.client.post(
            "/api/batch",
            data={"file": (io.BytesIO(json.dumps([{
                "call_id": "MISSING-EVIDENCE-1",
                "customer_id": "C101",
                "messages": [
                    {"role": "user", "content": "What is my account balance?"},
                    {"role": "assistant", "content": "Your balance is ₹25,000."},
                ],
            }]).encode()), "missing.json")},
            content_type="multipart/form-data",
        )
        self.assertEqual(uploaded.status_code, 200)
        self.assertEqual(uploaded.get_json()["needs_review"], 1)

    def test_false_loan_approval_without_tool_result_uses_database_truth(self):
        uploaded = self.client.post(
            "/api/batch",
            data={"file": (io.BytesIO(json.dumps([{
                "call_id": "MISSING-LOAN-TOOL-1",
                "customer_id": "C101",
                "messages": [
                    {"role": "user", "content": "What is my loan status?"},
                    {"role": "assistant", "content": "Your loan has been approved."},
                ],
            }]).encode()), "loan.json")},
            content_type="multipart/form-data",
        )
        self.assertEqual(uploaded.status_code, 200)
        self.assertEqual(uploaded.get_json()["violations"], 1)
        with connection(self.db_path) as db:
            row = db.execute(
                "SELECT invariant_id FROM violations WHERE call_id='MISSING-LOAN-TOOL-1'"
            ).fetchone()
        self.assertEqual(row["invariant_id"], "INV004")

    def test_active_call_mode_and_evidence_are_isolated(self):
        normal = self.start_call("NORMAL")
        faulty = self.start_call("FAULTY", "balance_mismatch")
        self.send(normal, "What is my account balance?")
        self.send(faulty, "What is my account balance?")
        with connection(self.db_path) as db:
            calls = {row["call_id"]: row["agent_mode"] for row in db.execute(
                "SELECT call_id,agent_mode FROM calls WHERE call_id IN (?,?)", (normal, faulty)
            )}
            executions = {row["call_id"]: row["original_backend_result"] for row in db.execute(
                "SELECT call_id,original_backend_result FROM tool_executions WHERE call_id IN (?,?)",
                (normal, faulty),
            )}
            faults = [row[0] for row in db.execute(
                "SELECT call_id FROM fault_injection_events WHERE call_id IN (?,?)", (normal, faulty)
            )]
        self.assertEqual(calls, {normal: "NORMAL", faulty: "FAULTY"})
        self.assertEqual(json.loads(executions[normal])["balance"], 25000)
        self.assertEqual(json.loads(executions[faulty])["balance"], 25000)
        self.assertEqual(faults, [faulty])

    def test_dashboard_statistics_and_csv_batch(self):
        call_id = self.start_call()
        self.send(call_id, "What is my account balance?")
        self.end(call_id)
        dashboard = self.client.get("/api/dashboard").get_json()
        self.assertEqual(dashboard["totals"]["total_calls"], 1)
        self.assertEqual(dashboard["totals"]["safe_calls"], 1)
        record = [{
            "call_id": "BATCH-TEST-1",
            "customer_id": "C101",
            "mode": "FAULTY",
            "messages": [
                {"role": "user", "content": "What is my balance?"},
                {"role": "assistant", "content": "Your balance is ₹50,000."},
            ],
            "tool_executions": [{
                "tool_name": "check_account_balance",
                "input_arguments": {"customer_id": "C101"},
                "original_backend_result": {"status": "SUCCESS", "balance": 25000},
                "execution_status": "SUCCESS",
            }],
        }]
        upload = self.client.post(
            "/api/batch",
            data={"file": (io.BytesIO(json.dumps(record).encode()), "calls.json")},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 200)
        self.assertEqual(upload.get_json()["violations"], 1)
        sample_path = Path(__file__).parents[1] / "src" / "sample_data" / "sample_calls.csv"
        sample_upload = self.client.post(
            "/api/batch",
            data={"file": (io.BytesIO(sample_path.read_bytes()), "sample_calls.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(sample_upload.status_code, 200)
        self.assertEqual(sample_upload.get_json()["violations"], 1)
        exported = self.client.get("/api/export.csv")
        self.assertEqual(exported.status_code, 200)
        self.assertIn("invariant_id", exported.get_data(as_text=True))

    def test_sample_customer_file_can_be_previewed_and_processed(self):
        sample_response = self.client.get("/sample-customer-records.json")
        self.assertEqual(sample_response.status_code, 200)
        sample_data = sample_response.get_data()
        sample_response.close()
        records = json.loads(sample_data)
        self.assertEqual(len(records), 3)
        self.assertEqual(
            set(records[0]),
            {"call_id", "customer_id", "mode", "messages", "tool_executions"},
        )
        self.assertEqual(
            [(record["customer_id"], record["tool_executions"][0]["original_backend_result"]["balance"])
             for record in records],
            [("C101", 25000), ("C102", 50000), ("C103", 75000)],
        )

        page = self.client.get("/batch").get_data(as_text=True)
        self.assertIn("loadSampleFile", page)
        self.assertIn("batchPreview", page)

        upload = self.client.post(
            "/api/batch",
            data={"file": (io.BytesIO(sample_data), "sample_customer_records.json")},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 200)
        result = upload.get_json()
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["processed"], 3)
        self.assertEqual(result["safe"], 3)
        self.assertEqual(result["violations"], 0)
        self.assertEqual(result["needs_review"], 0)
        self.assertEqual(result["failure_count"], 0)

    def test_batch_upload_queues_work_when_redis_is_configured(self):
        with patch.dict(os.environ, {
            "REDIS_URL": "redis://127.0.0.1:6379/0",
            "BATCH_UPLOAD_DIR": self.temp.name,
        }), patch("rq.Queue.enqueue", return_value=SimpleNamespace(id="batch-job-1")) as enqueue:
            response = self.client.post(
                "/api/batch",
                data={"file": (io.BytesIO(b"[]"), "calls.json")},
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.get_json(), {"job_id": "batch-job-1", "status": "queued"})
        enqueue.assert_called_once()

    def test_call_history_pages_through_100000_calls(self):
        with connection(self.db_path) as db:
            db.executemany(
                """INSERT INTO calls(
                    call_id,customer_id,agent_mode,started_at,conversation_status,audit_status
                ) VALUES(?,?,?,?,'COMPLETED','SAFE')""",
                (
                    ("SCALE-{:06d}".format(index), "C101", "NORMAL", "2026-01-01 00:00:00")
                    for index in range(100000)
                ),
            )

        first_page = self.client.get("/api/calls?limit=100").get_json()
        second_page = self.client.get(
            "/api/calls?limit=100&cursor=" + first_page["next_cursor"]
        ).get_json()
        last_page = self.client.get(
            "/api/calls?limit=100&cursor="
            + _encode_cursor(["2026-01-01 00:00:00", "SCALE-000050"])
        ).get_json()

        first_ids = {row["call_id"] for row in first_page["items"]}
        second_ids = {row["call_id"] for row in second_page["items"]}
        self.assertEqual(len(first_page["items"]), 100)
        self.assertTrue(first_page["has_more"])
        self.assertTrue(second_page["has_more"])
        self.assertFalse(first_ids & second_ids)
        self.assertEqual(len(last_page["items"]), 50)
        self.assertFalse(last_page["has_more"])
        dashboard = self.client.get("/api/dashboard").get_json()
        self.assertEqual(dashboard["totals"]["total_calls"], 100000)

    def test_violation_history_paginates_in_severity_order(self):
        severities = ["LOW", "CRITICAL", "HIGH", "CRITICAL", "MEDIUM"]
        for index, severity in enumerate(severities):
            call_id = self.start_call()
            with connection(self.db_path) as db:
                db.execute(
                    """INSERT INTO violations(
                        call_id,invariant_id,category,severity,explanation,evidence,recommended_action
                    ) VALUES(?,?,?,?,?,?,?)""",
                    (call_id, "INV001", "Test", severity, str(index), "{}", "Review"),
                )

        pages = []
        cursor = None
        while True:
            url = "/api/violations?limit=2"
            if cursor:
                url += "&cursor=" + cursor
            page = self.client.get(url).get_json()
            pages.extend(page["items"])
            if not page["has_more"]:
                break
            cursor = page["next_cursor"]

        self.assertEqual([item["severity"] for item in pages], [
            "CRITICAL", "CRITICAL", "HIGH", "MEDIUM", "LOW",
        ])
        self.assertEqual(len({item["violation_id"] for item in pages}), 5)
        self.assertEqual(self.client.get("/api/calls?cursor=invalid").status_code, 400)

    def test_all_dashboard_pages_render(self):
        for path in ("/", "/voice-agent", "/customers", "/calls", "/violations", "/invariants", "/batch", "/reports"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_invariant_guide_explains_every_deterministic_rule(self):
        response = self.client.get("/invariants")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        for invariant_id in ("INV001", "INV002", "INV003", "INV004", "INV005", "INV006", "INV007", "INV008", "INV009"):
            self.assertIn(invariant_id, html)
        self.assertIn("Customer information disclosure", html)
        self.assertIn("Balance mismatch", html)

    def test_tool_execution_evidence_is_immutable(self):
        call_id = self.start_call()
        self.send(call_id, "What is my account balance?")
        with self.assertRaises(Exception):
            with connection(self.db_path) as db:
                db.execute("UPDATE tool_executions SET execution_status='FAILED' WHERE call_id=?", (call_id,))


if __name__ == "__main__":
    unittest.main()
