"""SQLite ledger: WAL, synchronous FULL, FK per connection.

Corrected schema (Revision 2): logical tasks complete once; attempts and
executions are append-only beneath them. Every logical validation step has a
stable non-null step key independent of attempt id. Budgets are keyed by
(ledger, scope, scope_id) with non-null ids. Model requests move through
RESERVED -> IN_FLIGHT -> COMPLETED | OUTCOME_UNKNOWN. Sonar submission and
completion are stored separately.
"""
import hashlib
import json
import sqlite3

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, repo_id TEXT NOT NULL, commit_sha TEXT NOT NULL,
  phase TEXT NOT NULL, status TEXT NOT NULL,
  started_at TEXT NOT NULL, ended_at TEXT,
  budget_cap_micros INTEGER NOT NULL, config_json TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS repositories(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, remote_url TEXT NOT NULL,
  auth_basis TEXT NOT NULL, allowlisted INTEGER NOT NULL, pinned_sha TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
  type TEXT NOT NULL, subject_key TEXT NOT NULL, status TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 0,
  lease_owner TEXT, lease_pid INTEGER, lease_host_boot_id TEXT, heartbeat_at TEXT,
  completed_result_sha TEXT,
  UNIQUE(run_id, type, subject_key));

CREATE TABLE IF NOT EXISTS task_attempts(
  id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
  attempt_no INTEGER NOT NULL, worker_kind TEXT NOT NULL,
  status TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
  exit_code INTEGER, artifact_sha TEXT,
  UNIQUE(task_id, attempt_no));

CREATE TABLE IF NOT EXISTS mutations(
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
  mutation_key TEXT NOT NULL, function_ref TEXT NOT NULL,
  operator TEXT NOT NULL, diff TEXT NOT NULL, status TEXT NOT NULL,
  UNIQUE(run_id, mutation_key));

CREATE TABLE IF NOT EXISTS candidates(
  id TEXT PRIMARY KEY, mutation_id TEXT NOT NULL REFERENCES mutations(id),
  candidate_no INTEGER NOT NULL, source_attempt_id TEXT REFERENCES task_attempts(id),
  test_diff TEXT NOT NULL, status TEXT NOT NULL, reject_reason TEXT,
  UNIQUE(mutation_id, candidate_no));

CREATE TABLE IF NOT EXISTS step_receipts(
  step_key TEXT NOT NULL PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
  task_id TEXT NOT NULL REFERENCES tasks(id),
  candidate_id TEXT REFERENCES candidates(id),
  kind TEXT NOT NULL, outcome TEXT NOT NULL, execution_id TEXT,
  completed_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS executions(
  id TEXT PRIMARY KEY, task_attempt_id TEXT NOT NULL REFERENCES task_attempts(id),
  candidate_id TEXT REFERENCES candidates(id), mutation_id TEXT REFERENCES mutations(id),
  phase TEXT NOT NULL, repeat_index INTEGER NOT NULL DEFAULT 0,
  suite_scope TEXT NOT NULL DEFAULT 'single',
  step_key TEXT NOT NULL, candidate_marker TEXT NOT NULL DEFAULT 'none',
  exit_code INTEGER NOT NULL,
  duration_ms INTEGER NOT NULL, stdout_sha TEXT NOT NULL, container_id TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(step_key));
-- One completed receipt per logical step: step_key (which embeds run,
-- mutation/baseline, candidate marker, variant, stage, repeat index and
-- suite scope) is unique independent of any attempt, so duplicate
-- completion within or across attempts is impossible. Intentional repeats
-- are distinct step_keys via repeat_index; attempts stay append-only.

CREATE TABLE IF NOT EXISTS evidence_items(
  id TEXT PRIMARY KEY, mutation_id TEXT NOT NULL REFERENCES mutations(id),
  kind TEXT NOT NULL, ref TEXT NOT NULL, excerpt_sha TEXT NOT NULL,
  confidence TEXT NOT NULL, rationale TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS model_requests(
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
  ledger TEXT NOT NULL, purpose TEXT NOT NULL, model TEXT NOT NULL,
  state TEXT NOT NULL, est_cost_micros INTEGER NOT NULL,
  actual_cost_micros INTEGER, charged_micros INTEGER NOT NULL,
  prompt_sha TEXT NOT NULL, response_sha TEXT,
  provider_ref TEXT, billing_account TEXT NOT NULL, task_attempt_id TEXT,
  UNIQUE(run_id, purpose, prompt_sha, task_attempt_id));

CREATE TABLE IF NOT EXISTS budgets(
  ledger TEXT NOT NULL, scope TEXT NOT NULL, scope_id TEXT NOT NULL,
  cap_micros INTEGER NOT NULL, reserved_micros INTEGER NOT NULL DEFAULT 0,
  spent_micros INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(ledger, scope, scope_id));

CREATE TABLE IF NOT EXISTS worker_invocations(
  id TEXT PRIMARY KEY, task_attempt_id TEXT NOT NULL REFERENCES task_attempts(id),
  tool TEXT NOT NULL, session_id TEXT NOT NULL, argv_sha TEXT NOT NULL,
  exit_code INTEGER, timed_out INTEGER NOT NULL DEFAULT 0,
  result_json_sha TEXT, diff_sha TEXT, model_request_id TEXT REFERENCES model_requests(id));

CREATE TABLE IF NOT EXISTS sonar_scans(
  id TEXT PRIMARY KEY, repo_id TEXT NOT NULL REFERENCES repositories(id),
  commit_sha TEXT NOT NULL, patch_sha TEXT NOT NULL,
  scan_request_id TEXT NOT NULL, project_key TEXT NOT NULL,
  submitted_at TEXT NOT NULL, completed_at TEXT,
  ce_task_id TEXT, analysis_id TEXT, gate_status TEXT NOT NULL DEFAULT 'pending');

CREATE TABLE IF NOT EXISTS sonar_findings(
  id TEXT PRIMARY KEY, scan_id TEXT NOT NULL REFERENCES sonar_scans(id),
  rule TEXT NOT NULL, severity TEXT NOT NULL, file TEXT NOT NULL,
  line INTEGER NOT NULL, message TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'OPEN', repair_attempt_id TEXT);

CREATE TABLE IF NOT EXISTS events(
  run_id TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL,
  ts TEXT NOT NULL, type TEXT NOT NULL, payload_json TEXT NOT NULL,
  prev_hash TEXT NOT NULL, hash TEXT NOT NULL,
  PRIMARY KEY(run_id, seq));

CREATE TABLE IF NOT EXISTS interruptions(
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
  detected_at TEXT NOT NULL, phase TEXT NOT NULL,
  detail TEXT NOT NULL, recovered_at TEXT);
"""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=FULL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(path: str) -> sqlite3.Connection:
    conn = connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


class BudgetBlocked(RuntimeError):
    """Raised when a disabled (zero) or exhausted cap prevents dispatch."""


def claim_task(conn, run_id: str, task_type: str, subject_key: str,
               owner: str, pid: int, boot_id: str, now: str) -> bool:
    """Atomically claim PENDING work. Returns True only for the winner."""
    cur = conn.execute(
        "UPDATE tasks SET status='CLAIMED', lease_owner=?, lease_pid=?, "
        "lease_host_boot_id=?, heartbeat_at=? "
        "WHERE run_id=? AND type=? AND subject_key=? AND status='PENDING'",
        (owner, pid, boot_id, now, run_id, task_type, subject_key))
    conn.commit()
    return cur.rowcount == 1


def complete_task(conn, task_id: str, owner: str, step_key: str,
                  kind: str, outcome: str, result_sha: str, now: str) -> None:
    """Write task result + receipt + event in ONE transaction.

    Guarded by the active ownership token: a worker that lost its claim
    cannot complete the task. The step_receipts primary key makes a
    second completion (any attempt) raise IntegrityError.
    """
    if not step_key:
        raise ValueError('step_key must be non-null and non-empty')
    with conn:
        cur = conn.execute(
            "UPDATE tasks SET status='COMPLETED', completed_result_sha=? "
            "WHERE id=? AND lease_owner=? AND status IN ('CLAIMED','RUNNING')",
            (result_sha, task_id, owner))
        if cur.rowcount != 1:
            raise RuntimeError('completion rejected: not the active owner')
        conn.execute(
            'INSERT INTO step_receipts(step_key, run_id, task_id, kind, outcome, completed_at) '
            'SELECT ?, run_id, id, ?, ?, ? FROM tasks WHERE id=?',
            (step_key, kind, outcome, now, task_id))
        seq = conn.execute(
            'SELECT COALESCE(MAX(seq),0)+1 FROM events e JOIN tasks t ON t.run_id=e.run_id '
            'WHERE t.id=?', (task_id,)).fetchone()[0]
        run_id = conn.execute('SELECT run_id FROM tasks WHERE id=?', (task_id,)).fetchone()[0]
        previous = conn.execute(
            "SELECT hash FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        prev_hash = previous[0] if previous else "0" * 64
        payload = json.dumps(
            {"step_key": step_key, "task_id": task_id, "outcome": outcome,
             "result_sha": result_sha, "kind": kind},
            sort_keys=True, separators=(",", ":"),
        )
        # Canonical event encoding for this event type. Reuse when verifying.
        event_type = "task_completed"
        encoded = json.dumps(
            [run_id, seq, now, event_type, payload, prev_hash],
            separators=(",", ":"),
        ).encode("utf-8")
        event_hash = hashlib.sha256(encoded).hexdigest()
        conn.execute(
            "INSERT INTO events(run_id, seq, ts, type, payload_json, prev_hash, hash) "
            "VALUES (?,?,?,?,?,?,?)",
            (run_id, seq, now, event_type, payload, prev_hash, event_hash),
        )


def reserve_budget(conn, ledger_name: str, scopes: list, amount_micros: int) -> None:
    """Reserve against project AND run scopes atomically.

    A zero cap means disabled: dispatch is refused, never uncapped.
    scopes = [('PROJECT', project_id), ('RUN', run_id)] with non-null ids.
    """
    if amount_micros <= 0:
        raise BudgetBlocked('reservation amount must be positive')
    kinds = [scope for scope, _sid in scopes]
    if sorted(kinds) != ['PROJECT', 'RUN']:
        raise BudgetBlocked('exactly one PROJECT and one RUN scope required')
    if len(set(scopes)) != len(scopes):
        raise BudgetBlocked('duplicate budget scopes rejected')
    with conn:
        for scope, scope_id in scopes:
            if not scope_id:
                raise ValueError('budget scope_id must be non-null')
            row = conn.execute(
                'SELECT cap_micros, reserved_micros, spent_micros FROM budgets '
                'WHERE ledger=? AND scope=? AND scope_id=?',
                (ledger_name, scope, scope_id)).fetchone()
            if row is None or row[0] <= 0:
                raise BudgetBlocked(f'{ledger_name}/{scope} cap disabled or missing')
            if row[1] + row[2] + amount_micros > row[0]:
                raise BudgetBlocked(f'{ledger_name}/{scope} cap exhausted')
        for scope, scope_id in scopes:
            conn.execute(
                'UPDATE budgets SET reserved_micros = reserved_micros + ? '
                'WHERE ledger=? AND scope=? AND scope_id=?',
                (amount_micros, ledger_name, scope, scope_id))
