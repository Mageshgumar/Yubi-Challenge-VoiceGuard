import os
from pathlib import Path

from database import DEFAULT_DB, connection, init_db


BATCH_SIZE = 1000
TABLES = (
    ("customers", ("customer_id", "name", "phone"),
     "ON CONFLICT(customer_id) DO UPDATE SET name=excluded.name,phone=excluded.phone"),
    ("accounts", ("account_id", "customer_id", "balance", "currency"),
     "ON CONFLICT(account_id) DO UPDATE SET customer_id=excluded.customer_id,"
     "balance=excluded.balance,currency=excluded.currency"),
    ("cards", ("card_id", "customer_id", "status"),
     "ON CONFLICT(card_id) DO UPDATE SET customer_id=excluded.customer_id,status=excluded.status"),
    ("loans", ("loan_id", "customer_id", "status"),
     "ON CONFLICT(loan_id) DO UPDATE SET customer_id=excluded.customer_id,status=excluded.status"),
    ("calls", ("call_id", "customer_id", "agent_mode", "fault_scenario", "started_at",
               "ended_at", "conversation_status", "audit_status"), "ON CONFLICT DO NOTHING"),
    ("conversation_messages", ("message_id", "call_id", "role", "content", "timestamp"),
     "ON CONFLICT DO NOTHING"),
    ("transactions", ("transaction_id", "call_id", "customer_id", "recipient_id",
                      "transaction_type", "amount", "status", "created_at"), "ON CONFLICT DO NOTHING"),
    ("tool_executions", ("execution_id", "call_id", "tool_name", "input_arguments",
                         "original_backend_result", "execution_status", "timestamp"), "ON CONFLICT DO NOTHING"),
    ("fault_injection_events", ("event_id", "call_id", "scenario", "original_response",
                                "modified_response", "timestamp"), "ON CONFLICT DO NOTHING"),
    ("audit_results", ("audit_id", "call_id", "status", "explanation", "audited_at"),
     "ON CONFLICT DO NOTHING"),
    ("violations", ("violation_id", "call_id", "invariant_id", "category", "severity",
                    "explanation", "evidence", "recommended_action"), "ON CONFLICT DO NOTHING"),
)
SEQUENCES = (
    ("conversation_messages", "message_id"),
    ("tool_executions", "execution_id"),
    ("fault_injection_events", "event_id"),
    ("audit_results", "audit_id"),
    ("violations", "violation_id"),
)


def migrate(source_path, target_url):
    source_path = Path(source_path)
    if not source_path.is_file():
        raise FileNotFoundError("SQLite source database does not exist: " + str(source_path))
    if not target_url.startswith(("postgres://", "postgresql://")):
        raise ValueError("DATABASE_URL must point to a PostgreSQL database.")
    init_db(target_url)
    copied = {}
    with connection(source_path) as source, connection(target_url) as destination:
        for table, columns, conflict_action in TABLES:
            column_list = ",".join(columns)
            placeholders = ",".join("?" for _ in columns)
            insert = (
                "INSERT INTO {} ({}) VALUES({}) {}"
                .format(table, column_list, placeholders, conflict_action)
            )
            rows = source.execute("SELECT {} FROM {}".format(column_list, table))
            count = 0
            while True:
                batch = rows.fetchmany(BATCH_SIZE)
                if not batch:
                    break
                destination.executemany(insert, [tuple(row) for row in batch])
                count += len(batch)
            copied[table] = count
        for table, column in SEQUENCES:
            last_id = destination.execute(
                "SELECT COALESCE(MAX({}),0) FROM {}".format(column, table)
            ).fetchone()[0]
            if last_id:
                destination.execute(
                    "SELECT setval(pg_get_serial_sequence(?,?),?,true)",
                    (table, column, last_id),
                )
    return copied


if __name__ == "__main__":
    source_database = os.getenv("SOURCE_SQLITE_DB", str(DEFAULT_DB))
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url:
        raise SystemExit("Set DATABASE_URL to the target PostgreSQL connection string.")
    for table_name, row_count in migrate(source_database, database_url).items():
        print("{}: {} rows".format(table_name, row_count))
