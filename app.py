"""Leave Manager - Flask routes.

Only web logic lives here. Business rules are in rules.py, chart numbers in
analytics.py, database access in database.py and all HTML in templates/.
"""
import random
import secrets
from datetime import date
from functools import wraps

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

import analytics
import database as db
import rules

app = Flask(__name__)
# Demo key. In a real deployment read this from an environment variable.
app.config["SECRET_KEY"] = "leave-manager-demo-secret-key"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


# --------------------------------------------------------------------------
# Request helpers: current user, CSRF protection, no caching of private pages
# --------------------------------------------------------------------------
@app.before_request
def load_current_user():
    """Put the logged-in user (or None) on g so every view and template can use it."""
    user_id = session.get("user_id")
    g.user = db.get_user_by_id(user_id) if user_id else None


@app.before_request
def check_csrf_token():
    """Reject any form post that does not carry this session's CSRF token."""
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            abort(400)


@app.after_request
def stop_browser_caching(response):
    """Stops the Back button from showing private pages after logout."""
    response.headers["Cache-Control"] = "no-store"
    return response


@app.context_processor
def inject_template_helpers():
    def csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_hex(16)
        return session["csrf_token"]

    return {"csrf_token": csrf_token, "annual_days": db.DEFAULT_BALANCE}


@app.template_filter("pretty_date")
def pretty_date_filter(iso_text):
    return rules.pretty_date(iso_text)


@app.template_filter("short_date")
def short_date_filter(iso_text):
    return rules.short_date(iso_text)


@app.template_filter("initials")
def initials_filter(full_name):
    """'Alice Fernandes' -> 'AF'"""
    words = full_name.split()
    return (words[0][0] + words[-1][0]).upper() if len(words) > 1 else full_name[:2].upper()


# --------------------------------------------------------------------------
# Access control decorators
# --------------------------------------------------------------------------
def login_required(view):
    """Only logged-in users may open the page."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Log in to continue.", "info")
            portal = "manager_login" if request.path.startswith("/manager") else "login"
            return redirect(url_for(portal))
        return view(*args, **kwargs)
    return wrapped


def role_required(role):
    """Only users with the given role ('employee' or 'manager') may open the page."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user["role"] != role:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# --------------------------------------------------------------------------
# Login and logout (separate pages for employees and managers)
# --------------------------------------------------------------------------
WRONG_PORTAL_MESSAGES = {
    "employee": "This is the employee login. Managers must use the manager login.",
    "manager": "This is the manager login. Employees must use the employee login.",
}


def attempt_login(username, password, portal_role):
    """Check the credentials and the 3-attempt rule. Returns (user, error_message)."""
    if not username or not password:
        return None, "Enter both username and password."

    minutes_left = db.get_lock_minutes_left(username)
    if minutes_left > 0:
        return None, f"Too many failed attempts. Login is blocked for {minutes_left} more minute(s)."

    user = db.get_user_by_username(username)
    if user and check_password_hash(user["password_hash"], password):
        if user["role"] != portal_role:
            return None, WRONG_PORTAL_MESSAGES[portal_role]
        db.clear_failed_attempts(username)
        return user, None

    failed = db.record_failed_attempt(username)
    if failed >= db.MAX_FAILED_ATTEMPTS:
        return None, f"Too many failed attempts. Login is blocked for {db.LOCK_MINUTES} minutes."
    left = db.MAX_FAILED_ATTEMPTS - failed
    return None, f"Wrong username or password. {left} attempt(s) left."


def show_login_page(portal_role, template):
    """Shared logic of the employee and manager login pages."""
    if g.user:
        return redirect(url_for("dashboard"))

    error = None
    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        user, error = attempt_login(username, request.form.get("password", ""), portal_role)
        if user:
            # Check if account is pending approval
            if not user["approved"]:
                error = "Your account is pending manager approval. Please wait."
            else:
                # Store OTP in session and redirect to verify page
                otp = str(random.randint(100000, 999999))
                session["otp_code"] = otp
                session["otp_user_id"] = user["id"]
                session["otp_attempts"] = 0
                # In production this would be emailed. For the demo we flash it.
                flash(f"Your OTP is: {otp}  (demo — in production this is emailed)", "info")
                return redirect(url_for("verify_otp"))

    return render_template(template, error=error, username=username,
                           max_attempts=db.MAX_FAILED_ATTEMPTS)


@app.route("/")
def index():
    return redirect(url_for("dashboard" if g.user else "login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    return show_login_page("employee", "login_employee.html")


@app.route("/manager/login", methods=["GET", "POST"])
def manager_login():
    return show_login_page("manager", "login_manager.html")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    was_manager = g.user["role"] == "manager"
    session.clear()                              # ends the session
    flash("You have been logged out.", "info")
    return redirect(url_for("manager_login" if was_manager else "login"))


# --------------------------------------------------------------------------
# OTP verification (shown after successful username/password login)
# --------------------------------------------------------------------------
@app.route("/verify-otp", methods=["GET", "POST"])
def verify_otp():
    # Already fully logged in
    if g.user:
        return redirect(url_for("dashboard"))
    # No OTP pending
    if "otp_code" not in session:
        return redirect(url_for("login"))

    error = None
    if request.method == "POST":
        entered = request.form.get("otp", "").strip()
        session["otp_attempts"] = session.get("otp_attempts", 0) + 1

        if session["otp_attempts"] > 5:
            session.pop("otp_code", None)
            session.pop("otp_user_id", None)
            flash("Too many wrong OTP attempts. Please log in again.", "error")
            return redirect(url_for("login"))

        if secrets.compare_digest(entered, session.get("otp_code", "")):
            user_id = session.pop("otp_user_id")
            session.pop("otp_code", None)
            session.pop("otp_attempts", None)
            session.clear()
            session["user_id"] = user_id
            return redirect(url_for("dashboard"))
        else:
            error = "Incorrect OTP. Please try again."

    return render_template("verify_otp.html", error=error)


# --------------------------------------------------------------------------
# Employee self-registration
# --------------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("dashboard"))

    form = {f: "" for f in ["full_name", "username", "password", "password2",
                              "designation", "department", "email", "phone", "location"]}
    errors = []

    if request.method == "POST":
        form = {k: request.form.get(k, "").strip() for k in form}
        form["username"] = form["username"].lower()

        if not form["full_name"]:
            errors.append("Full name is required.")
        if not form["username"] or len(form["username"]) < 3:
            errors.append("Username must be at least 3 characters.")
        if not form["password"] or len(form["password"]) < 6:
            errors.append("Password must be at least 6 characters.")
        if form["password"] != form["password2"]:
            errors.append("Passwords do not match.")
        if not form["email"]:
            errors.append("Email is required.")

        if not errors:
            ok, msg = db.register_employee(
                form["full_name"], form["username"], form["password"],
                form["designation"], form["department"],
                form["email"], form["phone"], form["location"],
            )
            if ok:
                flash(msg, "success")
                return redirect(url_for("login"))
            else:
                errors.append(msg)

    return render_template("register.html", form=form, errors=errors)


# --------------------------------------------------------------------------
# Manager: approve/reject new employee registrations
# --------------------------------------------------------------------------
@app.route("/manager/registrations")
@login_required
@role_required("manager")
def manager_registrations():
    pending = db.get_pending_registrations()
    return render_template("manager_registrations.html", pending=pending,
                           pending_registrations=len(pending))


@app.route("/manager/registrations/<int:user_id>/decision", methods=["POST"])
@login_required
@role_required("manager")
def decide_registration(user_id):
    action = request.form.get("action")
    if action == "approve":
        ok, msg = db.approve_registration(user_id)
    elif action == "reject":
        ok, msg = db.reject_registration(user_id)
    else:
        abort(400)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("manager_registrations"))


# --------------------------------------------------------------------------
# Manager: edit employee profile / leave balance
# --------------------------------------------------------------------------
@app.route("/manager/employees/<int:employee_id>/edit", methods=["GET", "POST"])
@login_required
@role_required("manager")
def edit_employee(employee_id):
    emp = db.get_user_by_id(employee_id)
    if emp is None or emp["role"] != "employee":
        abort(404)

    errors = []
    if request.method == "POST":
        full_name   = request.form.get("full_name", "").strip()
        designation = request.form.get("designation", "").strip()
        department  = request.form.get("department", "").strip()
        email       = request.form.get("email", "").strip()
        phone       = request.form.get("phone", "").strip()
        location    = request.form.get("location", "").strip()
        try:
            leave_balance = int(request.form.get("leave_balance", emp["leave_balance"]))
            if leave_balance < 0:
                raise ValueError
        except ValueError:
            errors.append("Leave balance must be a whole number ≥ 0.")

        if not full_name:
            errors.append("Full name is required.")

        if not errors:
            ok, msg = db.update_employee(employee_id, full_name, designation, department,
                                          email, phone, location, leave_balance)
            flash(msg, "success" if ok else "error")
            return redirect(url_for("manager_employees"))

    return render_template("edit_employee.html", emp=emp, errors=errors,
                           pending_registrations=len(db.get_pending_registrations()))


# --------------------------------------------------------------------------
# Employee dashboard (charts + request history)
# --------------------------------------------------------------------------
@app.route("/dashboard")
@login_required
def dashboard():
    if g.user["role"] == "manager":
        return redirect(url_for("manager_dashboard"))

    year = date.today().year
    leave_requests = db.get_requests_for_user(g.user["id"])
    summary = analytics.summarize_requests(leave_requests)

    balance = g.user["leave_balance"]
    donut = analytics.make_donut([
        ("Used", db.DEFAULT_BALANCE - balance, "seg-used"),
        ("Remaining", balance, "seg-left"),
    ])
    approved_bars = analytics.make_bars(analytics.days_by_month(leave_requests, year, {"Approved"}))
    all_bars = analytics.make_bars(analytics.days_by_month(leave_requests, year, {"Approved", "Pending"}))

    return render_template(
        "employee_dashboard.html",
        leave_requests=leave_requests, summary=summary, year=year,
        used_days=db.DEFAULT_BALANCE - balance,
        donut=donut, approved_bars=approved_bars, all_bars=all_bars,
    )


# --------------------------------------------------------------------------
# Manager dashboard and Employees page
# --------------------------------------------------------------------------
@app.route("/manager/dashboard")
@login_required
@role_required("manager")
def manager_dashboard():
    year = date.today().year
    all_requests = db.get_all_requests()
    employees = db.get_employees_with_stats()
    counts = analytics.status_counts(all_requests)
    pending_registrations = len(db.get_pending_registrations())

    donut = analytics.make_donut([
        ("Pending", counts["Pending"], "seg-pending"),
        ("Approved", counts["Approved"], "seg-approved"),
        ("Rejected", counts["Rejected"], "seg-rejected"),
    ])
    employee_usage = [{
        "label": e["full_name"], "sub": e["designation"], "value": e["approved_days"],
        "percent": min(100, round(e["approved_days"] / db.DEFAULT_BALANCE * 100)),
    } for e in employees]
    month_bars = analytics.make_bars(analytics.days_by_month(all_requests, year, {"Approved"}))

    return render_template(
        "manager_dashboard.html",
        pending=db.get_pending_requests(), decided=db.get_recent_decisions(),
        counts=counts, employee_count=len(employees), year=year,
        donut=donut, employee_usage=employee_usage, month_bars=month_bars,
        pending_registrations=pending_registrations,
    )


@app.route("/manager/employees")
@login_required
@role_required("manager")
def manager_employees():
    return render_template("manager_employees.html",
                           employees=db.get_employees_with_stats(),
                           pending_registrations=len(db.get_pending_registrations()))


# --------------------------------------------------------------------------
# Profile (both roles)
# --------------------------------------------------------------------------
@app.route("/profile")
@login_required
def profile():
    tenure = analytics.tenure_text(g.user["joined_on"]) if g.user["joined_on"] else ""

    if g.user["role"] == "employee":
        leave_requests = db.get_requests_for_user(g.user["id"])
        summary = analytics.summarize_requests(leave_requests)
        events = analytics.build_timeline(leave_requests)
        used_days = db.DEFAULT_BALANCE - g.user["leave_balance"]
    else:
        decisions = db.get_recent_decisions(8)
        summary = analytics.status_counts(db.get_all_requests())
        summary["employees"] = len(db.get_employees_with_stats())
        used_days = 0
        events = [{
            "date": d["decided_on"], "kind": d["status"].lower(),
            "text": f"{d['status']} {rules.format_days(d['days'])} of leave for {d['full_name']}",
        } for d in decisions]

    return render_template("profile.html", tenure=tenure, summary=summary,
                           events=events, used_days=used_days)


# --------------------------------------------------------------------------
# Employee: apply for leave
# --------------------------------------------------------------------------
@app.route("/leave/apply", methods=["GET", "POST"])
@login_required
@role_required("employee")                       # managers get 403: they cannot apply
def apply_leave():
    form = {"from_date": "", "to_date": "", "reason": ""}
    errors = []

    if request.method == "POST":
        form = {name: request.form.get(name, "").strip() for name in form}
        errors, start, end, days = rules.validate_leave_request(
            form["from_date"], form["to_date"], form["reason"]
        )

        if not errors:
            clash = db.find_overlapping_request(g.user["id"], start, end)
            if clash:
                errors.append(
                    f"These dates overlap with your {clash['status']} leave from "
                    f"{rules.pretty_date(clash['from_date'])} to {rules.pretty_date(clash['to_date'])}."
                )

        if not errors:
            db.create_leave_request(g.user["id"], start, end, days, form["reason"])
            flash(f"Leave request for {rules.format_days(days)} sent to your manager.", "success")
            return redirect(url_for("dashboard"))

    return render_template("apply_leave.html", form=form, errors=errors, today=date.today().isoformat())


# --------------------------------------------------------------------------
# Manager: approve or reject
# --------------------------------------------------------------------------
@app.route("/leave/<int:request_id>/decision", methods=["POST"])
@login_required
@role_required("manager")
def decide_leave(request_id):
    action = request.form.get("action")
    manager_note = request.form.get("manager_note", "").strip()
    if action == "approve":
        ok, message = db.approve_request(request_id, manager_note)
    elif action == "reject":
        ok, message = db.reject_request(request_id, manager_note)
    else:
        abort(400)
    flash(message, "success" if ok else "error")
    return redirect(url_for("manager_dashboard"))


# --------------------------------------------------------------------------
# Error pages
# --------------------------------------------------------------------------
@app.errorhandler(400)
def bad_request(_error):
    return render_template("error.html", code=400, title="Request could not be verified",
                           message="Your form expired. Go back, reload the page and try again."), 400


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, title="Not allowed",
                           message="Your account does not have access to this page."), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, title="Page not found",
                           message="That page does not exist."), 404


if __name__ == "__main__":
    db.init_db()
    app.run(host="127.0.0.1", port=5000, debug=False)
