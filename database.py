"""Data access layer for Leave Manager (SQLite from the Python standard library)."""
import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from werkzeug.security import generate_password_hash

import rules

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "leave_manager.db")

DEFAULT_BALANCE = 12        # leave days every employee starts with
MAX_FAILED_ATTEMPTS = 3     # wrong passwords allowed before login is blocked
LOCK_MINUTES = 5            # how long the block lasts

STATUS_PENDING = "Pending"
STATUS_APPROVED = "Approved"
STATUS_REJECTED = "Rejected"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    full_name     TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('employee', 'manager')),
    leave_balance INTEGER NOT NULL DEFAULT 0,
    employee_code TEXT NOT NULL DEFAULT '',
    designation   TEXT NOT NULL DEFAULT '',
    department    TEXT NOT NULL DEFAULT '',
    email         TEXT NOT NULL DEFAULT '',
    phone         TEXT NOT NULL DEFAULT '',
    location      TEXT NOT NULL DEFAULT '',
    joined_on     TEXT NOT NULL DEFAULT '',
    reports_to    TEXT NOT NULL DEFAULT '',
    approved       INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS leave_requests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    from_date  TEXT NOT NULL,
    to_date    TEXT NOT NULL,
    days       INTEGER NOT NULL,
    reason     TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'Pending'
               CHECK (status IN ('Pending', 'Approved', 'Rejected')),
    applied_on TEXT NOT NULL,
    decided_on TEXT,
    manager_note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS login_attempts (
    username     TEXT PRIMARY KEY,
    failed_count INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT
);
"""

PROFILE_FIELDS = ["employee_code", "designation", "department", "email",
                  "phone", "location", "joined_on", "reports_to"]

REGISTRATION_FIELDS = ["full_name", "username", "designation", "department",
                        "email", "phone", "location"]

# Demo accounts created on first run
SEED_USERS = [
    dict(username="manager", password="manager123", full_name="Meera Rao", role="manager",
         employee_code="EMP-1001", designation="HR Manager", department="Human Resources",
         email="meera.rao@company.com", phone="+91 98450 10001", location="Bengaluru, Karnataka",
         joined_on="2019-06-03", reports_to="Rajesh Iyer (Director, Operations)"),
    dict(username="alice", password="alice123", full_name="Alice Fernandes", role="employee",
         employee_code="EMP-1002", designation="Software Engineer", department="Engineering",
         email="alice.fernandes@company.com", phone="+91 98450 10002", location="Bengaluru, Karnataka",
         joined_on="2022-08-01", reports_to="Meera Rao (HR Manager)"),
    dict(username="bob", password="bob123", full_name="Bob Mehta", role="employee",
         employee_code="EMP-1003", designation="Marketing Executive", department="Marketing",
         email="bob.mehta@company.com", phone="+91 98450 10003", location="Mysuru, Karnataka",
         joined_on="2023-02-15", reports_to="Meera Rao (HR Manager)"),
    dict(username="carol", password="carol123", full_name="Carol D'Souza", role="employee",
         employee_code="EMP-1004", designation="Finance Analyst", department="Finance",
         email="carol.dsouza@company.com", phone="+91 98450 10004", location="Bengaluru, Karnataka",
         joined_on="2021-11-22", reports_to="Meera Rao (HR Manager)"),
]


@contextmanager
def connection():
    """Open a connection, commit on success, roll back on error, always close."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Create the tables, add missing profile columns and add demo users if the database is empty."""
    with connection() as conn:
        conn.executescript(SCHEMA)
        add_missing_profile_columns(conn)
        # Migrate leave_requests table if manager_note column is missing
        existing_lr = {row["name"] for row in conn.execute("PRAGMA table_info(leave_requests)")}
        if "manager_note" not in existing_lr:
            conn.execute("ALTER TABLE leave_requests ADD COLUMN manager_note TEXT NOT NULL DEFAULT ''")
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            for seed in SEED_USERS:
                balance = DEFAULT_BALANCE if seed["role"] == "employee" else 0
                columns = ["username", "password_hash", "full_name", "role", "leave_balance"] + PROFILE_FIELDS
                values = [seed["username"], generate_password_hash(seed["password"]),
                          seed["full_name"], seed["role"], balance] + [seed[f] for f in PROFILE_FIELDS]
                conn.execute(
                    f"INSERT INTO users ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                    values,
                )


def add_missing_profile_columns(conn):
    """Upgrade a database created by an older version of the app (before profiles existed)."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
    for field in PROFILE_FIELDS:
        if field not in existing:
            conn.execute(f"ALTER TABLE users ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
    if "approved" not in existing:
        conn.execute("ALTER TABLE users ADD COLUMN approved INTEGER NOT NULL DEFAULT 1")
    assignments = ", ".join(f"{field} = ?" for field in PROFILE_FIELDS)
    for seed in SEED_USERS:
        conn.execute(
            f"UPDATE users SET {assignments} WHERE username = ? AND employee_code = ''",
            [seed[field] for field in PROFILE_FIELDS] + [seed["username"]],
        )


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------
def get_user_by_id(user_id):
    with connection() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_user_by_username(username):
    with connection() as conn:
        return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


# --------------------------------------------------------------------------
# Failed login tracking
# --------------------------------------------------------------------------
def get_lock_minutes_left(username):
    """Return the minutes left on a login block, or 0 if the user is not blocked."""
    with connection() as conn:
        row = conn.execute(
            "SELECT locked_until FROM login_attempts WHERE username = ?", (username,)
        ).fetchone()
        if row is None or row["locked_until"] is None:
            return 0
        seconds_left = (datetime.fromisoformat(row["locked_until"]) - datetime.now()).total_seconds()
        if seconds_left > 0:
            return math.ceil(seconds_left / 60)
        # The block has expired: start a fresh set of attempts.
        conn.execute("DELETE FROM login_attempts WHERE username = ?", (username,))
        return 0


def record_failed_attempt(username):
    """Add one failed attempt, block the user at the limit, return the new count."""
    with connection() as conn:
        conn.execute(
            "INSERT INTO login_attempts (username, failed_count) VALUES (?, 1) "
            "ON CONFLICT(username) DO UPDATE SET failed_count = failed_count + 1",
            (username,),
        )
        count = conn.execute(
            "SELECT failed_count FROM login_attempts WHERE username = ?", (username,)
        ).fetchone()["failed_count"]
        if count >= MAX_FAILED_ATTEMPTS:
            locked_until = datetime.now() + timedelta(minutes=LOCK_MINUTES)
            conn.execute(
                "UPDATE login_attempts SET locked_until = ? WHERE username = ?",
                (locked_until.isoformat(), username),
            )
        return count


def clear_failed_attempts(username):
    with connection() as conn:
        conn.execute("DELETE FROM login_attempts WHERE username = ?", (username,))


# --------------------------------------------------------------------------
# Leave requests
# --------------------------------------------------------------------------
def find_overlapping_request(user_id, start, end):
    """Return an existing Pending or Approved request that overlaps start..end, else None."""
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM leave_requests "
            "WHERE user_id = ? AND status IN (?, ?) AND from_date <= ? AND to_date >= ? "
            "ORDER BY from_date LIMIT 1",
            (user_id, STATUS_PENDING, STATUS_APPROVED, end.isoformat(), start.isoformat()),
        ).fetchone()


def create_leave_request(user_id, start, end, days, reason):
    with connection() as conn:
        conn.execute(
            "INSERT INTO leave_requests (user_id, from_date, to_date, days, reason, status, applied_on) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, start.isoformat(), end.isoformat(), days, reason,
             STATUS_PENDING, date.today().isoformat()),
        )


def get_requests_for_user(user_id):
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM leave_requests WHERE user_id = ? ORDER BY from_date DESC, id DESC",
            (user_id,),
        ).fetchall()


def get_pending_requests():
    """All pending requests with the employee name and current balance."""
    with connection() as conn:
        return conn.execute(
            "SELECT r.*, u.full_name, u.leave_balance "
            "FROM leave_requests r JOIN users u ON u.id = r.user_id "
            "WHERE r.status = ? ORDER BY r.from_date, r.id",
            (STATUS_PENDING,),
        ).fetchall()


def get_recent_decisions(limit=10):
    with connection() as conn:
        return conn.execute(
            "SELECT r.*, u.full_name "
            "FROM leave_requests r JOIN users u ON u.id = r.user_id "
            "WHERE r.status != ? ORDER BY r.decided_on DESC, r.id DESC LIMIT ?",
            (STATUS_PENDING, limit),
        ).fetchall()


def get_all_requests():
    """Every leave request in the company (used for manager charts)."""
    with connection() as conn:
        return conn.execute(
            "SELECT r.*, u.full_name FROM leave_requests r JOIN users u ON u.id = r.user_id "
            "ORDER BY r.from_date, r.id"
        ).fetchall()


def get_employees_with_stats():
    """Every employee with their leave totals, for the manager's Employees page and charts."""
    with connection() as conn:
        return conn.execute(
            "SELECT u.*, "
            "  COALESCE(SUM(CASE WHEN r.status = 'Approved' THEN r.days END), 0) AS approved_days, "
            "  COALESCE(SUM(CASE WHEN r.status = 'Pending' THEN 1 END), 0) AS pending_count, "
            "  COUNT(r.id) AS total_requests "
            "FROM users u LEFT JOIN leave_requests r ON r.user_id = u.id "
            "WHERE u.role = 'employee' GROUP BY u.id ORDER BY u.full_name"
        ).fetchall()


def approve_request(request_id, manager_note=""):
    """Approve a pending request and reduce the balance. Returns (ok, message)."""
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")  # lock the database so two approvals cannot race
        row = conn.execute(
            "SELECT r.id, r.days, r.status, r.user_id, u.full_name, u.leave_balance "
            "FROM leave_requests r JOIN users u ON u.id = r.user_id WHERE r.id = ?",
            (request_id,),
        ).fetchone()

        if row is None:
            return False, "Leave request not found."
        if row["status"] != STATUS_PENDING:
            return False, "This request has already been processed."
        if row["days"] > row["leave_balance"]:
            return False, (
                f"Cannot approve: {row['full_name']} asked for {rules.format_days(row['days'])} "
                f"but only has {rules.format_days(row['leave_balance'])} left."
            )

        new_balance = row["leave_balance"] - row["days"]
        conn.execute("UPDATE users SET leave_balance = ? WHERE id = ?", (new_balance, row["user_id"]))
        conn.execute(
            "UPDATE leave_requests SET status = ?, decided_on = ?, manager_note = ? WHERE id = ?",
            (STATUS_APPROVED, date.today().isoformat(), manager_note, request_id),
        )
    return True, (
        f"Approved {rules.format_days(row['days'])} for {row['full_name']}. "
        f"New balance: {rules.format_days(new_balance)}."
    )


def reject_request(request_id, manager_note=""):
    """Reject a pending request (balance is unchanged). Returns (ok, message)."""
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT r.id, r.status, u.full_name FROM leave_requests r "
            "JOIN users u ON u.id = r.user_id WHERE r.id = ?",
            (request_id,),
        ).fetchone()

        if row is None:
            return False, "Leave request not found."
        if row["status"] != STATUS_PENDING:
            return False, "This request has already been processed."

        conn.execute(
            "UPDATE leave_requests SET status = ?, decided_on = ?, manager_note = ? WHERE id = ?",
            (STATUS_REJECTED, date.today().isoformat(), manager_note, request_id),
        )
    return True, f"Rejected the leave request from {row['full_name']}."


# --------------------------------------------------------------------------
# Registration / account management
# --------------------------------------------------------------------------
def register_employee(full_name, username, password, designation, department,
                      email, phone, location):
    """Create a new pending employee account. Returns (ok, message)."""
    with connection() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if existing:
            return False, "That username is already taken."
        # auto-generate employee code
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        employee_code = f"EMP-{2000 + count}"
        conn.execute(
            "INSERT INTO users (username, password_hash, full_name, role, leave_balance, "
            "employee_code, designation, department, email, phone, location, joined_on, approved) "
            "VALUES (?, ?, ?, 'employee', ?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (username, generate_password_hash(password), full_name, DEFAULT_BALANCE,
             employee_code, designation, department, email, phone, location,
             date.today().isoformat()),
        )
    return True, "Account created. You can sign in once a manager approves your account."


def get_pending_registrations():
    """Return employees whose accounts have not yet been approved by a manager."""
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM users WHERE role = 'employee' AND approved = 0 ORDER BY id"
        ).fetchall()


def approve_registration(user_id):
    """Activate a pending employee account. Returns (ok, message)."""
    with connection() as conn:
        row = conn.execute("SELECT full_name, approved FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return False, "Employee not found."
        if row["approved"]:
            return False, "Account is already active."
        conn.execute("UPDATE users SET approved = 1 WHERE id = ?", (user_id,))
    return True, f"{row['full_name']}'s account has been activated."


def reject_registration(user_id):
    """Delete a pending (unapproved) employee account. Returns (ok, message)."""
    with connection() as conn:
        row = conn.execute("SELECT full_name, approved FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return False, "Employee not found."
        if row["approved"]:
            return False, "Cannot delete an already-active account from here."
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return True, f"{row['full_name']}'s registration has been rejected and removed."


def update_employee(user_id, full_name, designation, department, email,
                    phone, location, leave_balance):
    """Update editable fields for an employee. Returns (ok, message)."""
    with connection() as conn:
        row = conn.execute("SELECT full_name FROM users WHERE id = ? AND role = 'employee'",
                           (user_id,)).fetchone()
        if row is None:
            return False, "Employee not found."
        conn.execute(
            "UPDATE users SET full_name=?, designation=?, department=?, email=?, "
            "phone=?, location=?, leave_balance=? WHERE id=?",
            (full_name, designation, department, email, phone, location, leave_balance, user_id),
        )
    return True, f"Profile updated for {full_name}."
