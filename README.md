# Leave Manager

A Flask web application where employees apply for leave and a manager approves or
rejects it. The leave rules are applied automatically.

Only Python is used: the Flask framework, the standard library (`sqlite3`, `datetime`)
and plain HTML/CSS for the interface. The animated, interactive charts are drawn with
SVG and CSS, so there is no JavaScript and no chart library.

## Run it

```bash
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 . The database (`leave_manager.db`) and the demo users are
created automatically on the first run. Delete the file to reset all data.

| Role     | Login page                      | Username | Password   |
|----------|---------------------------------|----------|------------|
| Manager  | http://127.0.0.1:5000/manager/login | manager  | manager123 |
| Employee | http://127.0.0.1:5000/login         | alice    | alice123   |
| Employee | http://127.0.0.1:5000/login         | bob      | bob123     |
| Employee | http://127.0.0.1:5000/login         | carol    | carol123   |

Employees and the manager have separate login pages with different looks. A manager
cannot sign in on the employee page and an employee cannot sign in on the manager page.

## Screens

- **Employee login / Manager login**: background image, separate design for each portal.
- **Employee dashboard**: balance, days used, pending requests and next leave; an animated
  donut for balance usage; a column chart of leave days by month with an
  Approved / Approved + pending switch; the full request history table.
- **Manager dashboard**: summary numbers, donut of requests by status, leave used per
  employee, team leave by month, pending requests with Approve / Reject, recent decisions.
- **Employees (manager only)**: every employee with position, department, contact details
  and leave usage.
- **My profile (both roles)**: all personal and job details (employee ID, position,
  department, email, phone, location, date of joining, reports to), leave activity and a
  timeline of everything the user did.
- **Apply for leave (employee only)**.

## Requirements and where they are handled

| Requirement | Where |
|---|---|
| Login page, error on wrong details | `app.py` `login()`, `manager_login()`, `attempt_login()`, `templates/login_employee.html`, `login_manager.html` |
| Blocked after 3 failed attempts (5 minute block, kept in the database) | `database.py` `record_failed_attempt()`, `get_lock_minutes_left()` |
| Only logged-in users open pages; logout ends the session | `login_required` decorator, `logout()` clears the session |
| 12-day starting balance and request table with status | `database.py` `DEFAULT_BALANCE`, `templates/employee_dashboard.html` |
| From date not in the past, to date not before from date | `rules.py` `validate_leave_request()` |
| No overlap with Pending or Approved leave | `database.py` `find_overlapping_request()` |
| Sundays not counted | `rules.py` `count_leave_days()` |
| Approval blocked if days exceed balance; balance reduced on approval | `database.py` `approve_request()` |
| Employee dashboard with balance and history | `app.py` `dashboard()`, `templates/employee_dashboard.html` |
| Manager dashboard: pending requests with name and days | `app.py` `manager_dashboard()`, `templates/manager_dashboard.html` |
| Manager cannot apply for leave | `@role_required("employee")` on `apply_leave()` returns 403 |
| Clean code, templates separate from Python logic | `app.py` (routes), `rules.py` (rules), `analytics.py` (chart numbers), `database.py` (data), `templates/` (HTML) |

## Project structure

```
leave_manager/
  app.py            routes, login, access control
  rules.py          date validation and Sunday-free day counting
  analytics.py      turns requests into chart numbers and the activity timeline
  database.py       SQLite access, profiles, lockout tracking, approve/reject
  templates/        login pages, dashboards, employees, profile, apply form, chart macros
  static/css/       style.css (layout, charts, animations)
  static/img/       login background images (SVG)
  tests/            automated checks
  requirements.txt
```

## Extra safety

- An older `leave_manager.db` from the first version is upgraded automatically with the new profile fields.
- Passwords are stored as hashes, never as plain text.
- Every form carries a CSRF token.
- Approval uses a locked database transaction, so two approvals cannot spend the same balance twice.
- Private pages are not cached by the browser, so Back after logout shows nothing.

## Tests

```bash
python -m unittest discover -s tests -v
```

## Notes on the rules

- Pending requests do not reserve days. The balance is checked when the manager approves, as the problem statement says.
- A request that contains only Sundays is refused because it would use zero leave days.
