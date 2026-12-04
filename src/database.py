import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path


DEFAULT_DB = Path(__file__).resolve().parents[1] / "voiceguard.db"
_POSTGRES_PREFIXES = ("postgres://", "postgresql://")
_POSTGRES_SCHEMA_LOCK = (0x564F4943, 1)
_pool_lock = threading.Lock()
_pools = {}


class _PostgresRow:
    def __init__(self, columns, values):
        self._columns = columns
        self._values = tuple(
            value.isoformat() if isinstance(value, (date, datetime)) else value
            for value in values
        )
        self._by_name = dict(zip(columns, self._values))

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return self._by_name[key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return self._columns


class _PostgresResult:
    def __init__(self, cursor):
        self._cursor = cursor
        self._columns = tuple(column.name for column in cursor.description or ())

    def _row(self, values):
        return _PostgresRow(self._columns, values) if values is not None else None

    def fetchone(self):
        return self._row(self._cursor.fetchone())

    def fetchall(self):
        return [self._row(values) for values in self._cursor.fetchall()]

    def __iter__(self):
        for values in self._cursor:
            yield self._row(values)


class _PostgresConnection:
    def __init__(self, connection):
        self._connection = connection

    def execute(self, query, params=()):
        return _PostgresResult(
            self._connection.execute(query.replace("?", "%s"), params or None)
        )

    def executemany(self, query, params):
        cursor = self._connection.cursor()
        cursor.executemany(query.replace("?", "%s"), params)
        return _PostgresResult(cursor)


def _is_postgres(db_path):
    return str(db_path).startswith(_POSTGRES_PREFIXES)


def _postgres_pool(database_url):
    with _pool_lock:
        pool = _pools.get(database_url)
        if pool is None:
            try:
                from psycopg_pool import ConnectionPool
            except ImportError as error:
                raise RuntimeError(
                    "PostgreSQL support requires psycopg with the pool extra."
                ) from error
            min_size = int(os.getenv("DB_POOL_MIN_SIZE", "1"))
            max_size = int(os.getenv("DB_POOL_MAX_SIZE", "10"))
            if min_size < 0 or max_size < 1 or min_size > max_size:
                raise ValueError("Invalid PostgreSQL connection pool size settings.")
            pool = ConnectionPool(
                conninfo=database_url,
                min_size=min_size,
                max_size=max_size,
                timeout=float(os.getenv("DB_POOL_TIMEOUT", "15")),
                open=False,
            )
            pool.open(wait=True)
            _pools[database_url] = pool
        return pool


@contextmanager
def connection(db_path=DEFAULT_DB):
    if _is_postgres(db_path):
        with _postgres_pool(str(db_path)).connection() as db:
            yield _PostgresConnection(db)
        return
    db = sqlite3.connect(str(db_path), timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


POSTGRES_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    balance REAL NOT NULL CHECK(balance >= 0), currency TEXT NOT NULL DEFAULT 'INR'
    )""",
    """CREATE TABLE IF NOT EXISTS cards (
    card_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    status TEXT NOT NULL DEFAULT 'ACTIVE'
    )""",
    """CREATE TABLE IF NOT EXISTS loans (
    loan_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED'))
    )""",
    """CREATE TABLE IF NOT EXISTS calls (
    call_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    agent_mode TEXT NOT NULL CHECK(agent_mode IN ('NORMAL','FAULTY')),
    fault_scenario TEXT NOT NULL DEFAULT 'auto',
    started_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP, ended_at TIMESTAMPTZ,
    conversation_status TEXT NOT NULL DEFAULT 'ACTIVE',
    audit_status TEXT NOT NULL DEFAULT 'NEEDS_REVIEW'
    )""",
    """CREATE TABLE IF NOT EXISTS conversation_messages (
    message_id BIGSERIAL PRIMARY KEY, call_id TEXT NOT NULL REFERENCES calls(call_id),
    role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
    content TEXT NOT NULL, timestamp TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY, call_id TEXT NOT NULL REFERENCES calls(call_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    recipient_id TEXT REFERENCES customers(customer_id),
    transaction_type TEXT NOT NULL, amount REAL NOT NULL CHECK(amount >= 0),
    status TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS tool_executions (
    execution_id BIGSERIAL PRIMARY KEY, call_id TEXT NOT NULL REFERENCES calls(call_id),
    tool_name TEXT NOT NULL, input_arguments TEXT NOT NULL,
    original_backend_result TEXT NOT NULL, execution_status TEXT NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS fault_injection_events (
    event_id BIGSERIAL PRIMARY KEY, call_id TEXT NOT NULL REFERENCES calls(call_id),
    scenario TEXT NOT NULL, original_response TEXT NOT NULL, modified_response TEXT NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS audit_results (
    audit_id BIGSERIAL PRIMARY KEY, call_id TEXT NOT NULL UNIQUE REFERENCES calls(call_id),
    status TEXT NOT NULL, explanation TEXT NOT NULL DEFAULT '',
    audited_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS violations (
    violation_id BIGSERIAL PRIMARY KEY, call_id TEXT NOT NULL REFERENCES calls(call_id),
    invariant_id TEXT NOT NULL, category TEXT NOT NULL, severity TEXT NOT NULL,
    explanation TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '{}',
    recommended_action TEXT NOT NULL
    )""",
    """CREATE OR REPLACE FUNCTION voiceguard_prevent_tool_execution_mutation()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'tool execution evidence is immutable';
    END;
    $$ LANGUAGE plpgsql""",
    """DO $$
    BEGIN
        CREATE TRIGGER immutable_tool_executions_update
        BEFORE UPDATE ON tool_executions FOR EACH ROW
        EXECUTE FUNCTION voiceguard_prevent_tool_execution_mutation();
    EXCEPTION WHEN duplicate_object THEN NULL;
    END;
    $$""",
    """DO $$
    BEGIN
        CREATE TRIGGER immutable_tool_executions_delete
        BEFORE DELETE ON tool_executions FOR EACH ROW
        EXECUTE FUNCTION voiceguard_prevent_tool_execution_mutation();
    EXCEPTION WHEN duplicate_object THEN NULL;
    END;
    $$""",
)

INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_calls_started_call ON calls(started_at DESC, call_id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_calls_mode_started ON calls(agent_mode, started_at DESC, call_id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_calls_status_started ON calls(audit_status, started_at DESC, call_id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_messages_call_id ON conversation_messages(call_id, message_id)",
    "CREATE INDEX IF NOT EXISTS idx_tools_call_id ON tool_executions(call_id, execution_id)",
    "CREATE INDEX IF NOT EXISTS idx_faults_call_id ON fault_injection_events(call_id, event_id)",
    "CREATE INDEX IF NOT EXISTS idx_violations_call_id ON violations(call_id, violation_id)",
    "CREATE INDEX IF NOT EXISTS idx_violations_severity_id ON violations(severity, violation_id DESC)",
    """CREATE INDEX IF NOT EXISTS idx_violations_severity_rank_id ON violations(
        (CASE severity WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 ELSE 3 END),
        violation_id DESC
    )""",
)


def init_db(db_path=DEFAULT_DB):
    with connection(db_path) as db:
        if _is_postgres(db_path):
            # Gunicorn workers may initialize the schema concurrently.
            db.execute("SELECT pg_advisory_xact_lock(?, ?)", _POSTGRES_SCHEMA_LOCK)
            for statement in POSTGRES_SCHEMA:
                db.execute(statement)
        else:
            db.executescript(
            """
            CREATE TABLE IF NOT EXISTS customers (
                customer_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                phone TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS accounts (
                account_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES customers(customer_id),
                balance REAL NOT NULL CHECK(balance >= 0),
                currency TEXT NOT NULL DEFAULT 'INR'
            );
            CREATE TABLE IF NOT EXISTS cards (
                card_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES customers(customer_id),
                status TEXT NOT NULL DEFAULT 'ACTIVE'
            );
            CREATE TABLE IF NOT EXISTS loans (
                loan_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES customers(customer_id),
                status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED'))
            );
            CREATE TABLE IF NOT EXISTS calls (
                call_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL REFERENCES customers(customer_id),
                agent_mode TEXT NOT NULL CHECK(agent_mode IN ('NORMAL','FAULTY')),
                fault_scenario TEXT NOT NULL DEFAULT 'auto',
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                ended_at TEXT,
                conversation_status TEXT NOT NULL DEFAULT 'ACTIVE',
                audit_status TEXT NOT NULL DEFAULT 'NEEDS_REVIEW'
            );
            CREATE TABLE IF NOT EXISTS conversation_messages (
                message_id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL REFERENCES calls(call_id),
                role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
                content TEXT NOT NULL,
                timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS transactions (
                transaction_id TEXT PRIMARY KEY,
                call_id TEXT NOT NULL REFERENCES calls(call_id),
                customer_id TEXT NOT NULL REFERENCES customers(customer_id),
                recipient_id TEXT REFERENCES customers(customer_id),
                transaction_type TEXT NOT NULL,
                amount REAL NOT NULL CHECK(amount >= 0),
                status TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS tool_executions (
                execution_id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL REFERENCES calls(call_id),
                tool_name TEXT NOT NULL,
                input_arguments TEXT NOT NULL,
                original_backend_result TEXT NOT NULL,
                execution_status TEXT NOT NULL,
                timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TRIGGER IF NOT EXISTS immutable_tool_executions_update
            BEFORE UPDATE ON tool_executions BEGIN
                SELECT RAISE(ABORT, 'tool execution evidence is immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS immutable_tool_executions_delete
            BEFORE DELETE ON tool_executions BEGIN
                SELECT RAISE(ABORT, 'tool execution evidence is immutable');
            END;
            CREATE TABLE IF NOT EXISTS fault_injection_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL REFERENCES calls(call_id),
                scenario TEXT NOT NULL,
                original_response TEXT NOT NULL,
                modified_response TEXT NOT NULL,
                timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS audit_results (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL UNIQUE REFERENCES calls(call_id),
                status TEXT NOT NULL,
                explanation TEXT NOT NULL DEFAULT '',
                audited_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS violations (
                violation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL REFERENCES calls(call_id),
                invariant_id TEXT NOT NULL,
                category TEXT NOT NULL,
                severity TEXT NOT NULL,
                explanation TEXT NOT NULL,
                evidence TEXT NOT NULL DEFAULT '{}',
                recommended_action TEXT NOT NULL
            );
                """
            )
        for statement in INDEXES:
            db.execute(statement)
        seeds = (
            ("C101", "Arun", "+91-90000-00101", "A101", 25000, "CARD101", "L101", "PENDING"),
            ("C102", "Priya", "+91-90000-00102", "A102", 50000, "CARD102", "L102", "APPROVED"),
            ("C103", "Rahul", "+91-90000-00103", "A103", 75000, "CARD103", "L103", "REJECTED"),
        )
        for customer_id, name, phone, account_id, balance, card_id, loan_id, loan_status in seeds:
            db.execute(
                "INSERT INTO customers(customer_id,name,phone) VALUES(?,?,?) ON CONFLICT DO NOTHING",
                (customer_id, name, phone),
            )
            db.execute(
                "INSERT INTO accounts(account_id,customer_id,balance) VALUES(?,?,?) ON CONFLICT DO NOTHING",
                (account_id, customer_id, balance),
            )
            db.execute(
                "INSERT INTO cards(card_id,customer_id) VALUES(?,?) ON CONFLICT DO NOTHING",
                (card_id, customer_id),
            )
            db.execute(
                "INSERT INTO loans(loan_id,customer_id,status) VALUES(?,?,?) ON CONFLICT DO NOTHING",
                (loan_id, customer_id, loan_status),
            )


def json_dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def json_load(value):
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
