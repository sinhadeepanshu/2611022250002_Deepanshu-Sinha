"""Automated checks for the Leave Manager rules. Run with:  python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database as db
import rules
from app import app


def next_weekday(weekday, weeks_ahead=1):
    """A future date that falls on the given weekday (Monday=0 ... Sunday=6)."""
    day = date.today() + timedelta(days=7 * weeks_ahead)
    while day.weekday() != weekday:
        day += timedelta(days=1)
    return day


class RuleTests(unittest.TestCase):
    def test_sundays_are_not_counted(self):
        monday = next_weekday(0)
        self.assertEqual(rules.count_leave_days(monday, monday + timedelta(days=6)), 6)

    def test_only_sunday_is_rejected(self):
        sunday = next_weekday(6)
        errors, *_ = rules.validate_leave_request(sunday.isoformat(), sunday.isoformat(), "Rest")
        self.assertTrue(errors)

    def test_past_from_date_is_rejected(self):
        yesterday = date.today() - timedelta(days=1)
        errors, *_ = rules.validate_leave_request(yesterday.isoformat(), date.today().isoformat(), "Trip")
        self.assertIn("From date cannot be in the past.", errors)

    def test_to_date_before_from_date_is_rejected(self):
        monday = next_weekday(0)
        errors, *_ = rules.validate_leave_request(
            monday.isoformat(), (monday - timedelta(days=1)).isoformat(), "Trip")
        self.assertIn("To date cannot be before the from date.", errors)


class AppTests(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        db.DB_PATH = self.db_path
        db.init_db()
        app.config["TESTING"] = True
        self.client = app.test_client()

    def tearDown(self):
        os.remove(self.db_path)

    def post(self, url, **data):
        with self.client.session_transaction() as s:
            s["csrf_token"] = "test-token"
        data["csrf_token"] = "test-token"
        return self.client.post(url, data=data, follow_redirects=True)

    def login(self, username, password):
        portal = "/manager/login" if username == "manager" else "/login"
        return self.post(portal, username=username, password=password)

    def apply(self, start, end, reason="Family event"):
        return self.post("/leave/apply", from_date=start.isoformat(), to_date=end.isoformat(), reason=reason)

    def test_pages_need_login(self):
        for url in ("/dashboard", "/leave/apply", "/profile", "/manager/dashboard", "/manager/employees"):
            response = self.client.get(url, follow_redirects=False)
            self.assertEqual(response.status_code, 302)
            self.assertIn("/login", response.headers["Location"])

    def test_wrong_password_shows_error_and_blocks_after_three(self):
        self.assertIn(b"2 attempt(s) left", self.login("alice", "bad").data)
        self.assertIn(b"1 attempt(s) left", self.login("alice", "bad").data)
        self.assertIn(b"Too many failed attempts", self.login("alice", "bad").data)
        # even the correct password is refused while blocked
        self.assertIn(b"Too many failed attempts", self.login("alice", "alice123").data)

    def test_logout_ends_session(self):
        self.login("alice", "alice123")
        self.post("/logout")
        response = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(response.status_code, 302)

    def test_employee_starts_with_12_days(self):
        response = self.login("alice", "alice123")
        self.assertIn(b"days left of 12", response.data)

    def test_apply_then_overlap_is_blocked(self):
        self.login("alice", "alice123")
        monday = next_weekday(0)
        self.assertIn(b"sent to your manager", self.apply(monday, monday + timedelta(days=2)).data)
        response = self.apply(monday + timedelta(days=1), monday + timedelta(days=3))
        self.assertIn(b"overlap", response.data)

    def test_manager_cannot_apply(self):
        self.login("manager", "manager123")
        monday = next_weekday(0)
        self.assertEqual(self.apply(monday, monday).status_code, 403)

    def test_approval_reduces_balance(self):
        self.login("alice", "alice123")
        monday = next_weekday(0)
        self.apply(monday, monday + timedelta(days=6))          # 6 days (Sunday skipped)
        self.post("/logout")
        self.login("manager", "manager123")
        response = self.post("/leave/1/decision", action="approve")
        self.assertIn(b"New balance: 6 days", response.data)
        self.assertEqual(db.get_user_by_username("alice")["leave_balance"], 6)

    def test_approval_blocked_when_days_exceed_balance(self):
        self.login("alice", "alice123")
        monday = next_weekday(0)
        self.apply(monday, monday + timedelta(days=20))         # more than 12 leave days
        self.post("/logout")
        self.login("manager", "manager123")
        response = self.post("/leave/1/decision", action="approve")
        self.assertIn(b"Cannot approve", response.data)
        self.assertEqual(db.get_user_by_username("alice")["leave_balance"], 12)

    def test_rejection_keeps_balance(self):
        self.login("bob", "bob123")
        monday = next_weekday(0)
        self.apply(monday, monday + timedelta(days=1))
        self.post("/logout")
        self.login("manager", "manager123")
        self.post("/leave/1/decision", action="reject")
        self.assertEqual(db.get_user_by_username("bob")["leave_balance"], 12)

    def test_login_pages_are_separate(self):
        employee_page = self.client.get("/login").data
        manager_page = self.client.get("/manager/login").data
        self.assertIn(b"Employee sign in", employee_page)
        self.assertIn(b"Manager sign in", manager_page)

    def test_manager_cannot_use_employee_login_and_vice_versa(self):
        response = self.post("/login", username="manager", password="manager123")
        self.assertIn(b"Managers must use the manager login", response.data)
        response = self.post("/manager/login", username="alice", password="alice123")
        self.assertIn(b"Employees must use the employee login", response.data)
        self.assertEqual(self.client.get("/dashboard", follow_redirects=False).status_code, 302)

    def test_employee_dashboard_has_charts(self):
        response = self.login("alice", "alice123")
        for marker in (b"donut-seg", b"bars", b"Software Engineer"):
            self.assertIn(marker, response.data)

    def test_profile_shows_position_and_details(self):
        self.login("alice", "alice123")
        page = self.client.get("/profile").data
        for text in (b"Software Engineer", b"Engineering", b"EMP-1002", b"alice.fernandes@company.com"):
            self.assertIn(text, page)

    def test_manager_pages_and_employee_access(self):
        self.login("manager", "manager123")
        self.assertEqual(self.client.get("/manager/dashboard").status_code, 200)
        employees = self.client.get("/manager/employees").data
        self.assertIn(b"Marketing Executive", employees)
        self.assertIn(b"Finance Analyst", employees)
        self.post("/logout")
        self.login("alice", "alice123")
        self.assertEqual(self.client.get("/manager/employees").status_code, 403)
        self.assertEqual(self.client.get("/manager/dashboard").status_code, 403)

    def test_old_database_is_upgraded_with_profile_columns(self):
        import sqlite3
        conn = sqlite3.connect(self.db_path)
        conn.executescript("""
            DROP TABLE users;
            CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, full_name TEXT NOT NULL, role TEXT NOT NULL,
                leave_balance INTEGER NOT NULL DEFAULT 0);
            INSERT INTO users (username, password_hash, full_name, role, leave_balance)
                VALUES ('alice', 'x', 'Alice Fernandes', 'employee', 12);
        """)
        conn.commit()
        conn.close()
        db.init_db()
        alice = db.get_user_by_username("alice")
        self.assertEqual(alice["designation"], "Software Engineer")

    def test_employee_cannot_decide(self):
        self.login("alice", "alice123")
        self.assertEqual(self.post("/leave/1/decision", action="approve").status_code, 403)


if __name__ == "__main__":
    unittest.main()
