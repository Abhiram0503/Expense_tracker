from collections import defaultdict
from datetime import date, datetime
from functools import wraps
import os
from urllib.parse import urlencode

from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-local-expense-tracker")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

DATABASE_URL = os.environ["DATABASE_URL"]
DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d")

def get_conn():
    kwargs = {"row_factory": dict_row}
    hostaddr = os.environ.get("DB_HOSTADDR", "").strip()
    if hostaddr:
        kwargs["hostaddr"] = hostaddr
    return psycopg.connect(DATABASE_URL, **kwargs)

def init_db():
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS expenses (
                id SERIAL PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'general',
                price NUMERIC(12, 2) NOT NULL CHECK (price >= 0),
                date TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            ALTER TABLE expenses
            ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES users(id) ON DELETE CASCADE
            """
        )

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped

def load_expenses(user_id):
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT id, title, category, price, date
            FROM expenses
            WHERE user_id = %s
            ORDER BY date DESC, id DESC
            """,
            (user_id,),
        ).fetchall()

def normalize_date(raw):
    text = raw.strip()
    if not text:
        return date.today().isoformat()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None

def filter_expenses(expenses, month=None, query=None):
    rows = []
    q = (query or "").strip().lower()
    m = (month or "").strip()

    for e in expenses:
        cat = e.get("category", "general")
        if m and not e["date"].startswith(m):
            continue
        if q and not (
            e["title"].lower().startswith(q) or cat.lower().startswith(q)
        ):
            continue
        rows.append({
            "index": e["id"],
            "title": e["title"],
            "category": cat,
            "price": float(e["price"]),
            "date": e["date"],
        })
    return rows

def build_category_summary(rows):
    totals = defaultdict(float)
    for r in rows:
        totals[r["category"]] += r["price"]
    return sorted(totals.items(), key=lambda x: x[1], reverse=True)

init_db()

@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")

        if len(username) < 3:
            flash("Username must be at least 3 characters.", "error")
            return render_template("auth.html", mode="register")

        if len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
            return render_template("auth.html", mode="register")

        password_hash = generate_password_hash(password)
        try:
            with get_conn() as conn:
                user = conn.execute(
                    """
                    INSERT INTO users (username, password_hash)
                    VALUES (%s, %s)
                    RETURNING id, username
                    """,
                    (username, password_hash),
                ).fetchone()
        except UniqueViolation:
            flash("That username is already taken.", "error")
            return render_template("auth.html", mode="register")

        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        flash(f"Account created. Welcome, {user['username']}!", "ok")
        return redirect(url_for("index"))

    return render_template("auth.html", mode="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")

        with get_conn() as conn:
            user = conn.execute(
                "SELECT id, username, password_hash FROM users WHERE username = %s",
                (username,),
            ).fetchone()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Invalid username or password.", "error")
            return render_template("auth.html", mode="login")

        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        return redirect(url_for("index"))

    return render_template("auth.html", mode="login")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Signed out.", "ok")
    return redirect(url_for("login"))

@app.route("/", methods=["GET"])
@login_required
def index():
    expenses = load_expenses(session["user_id"])
    month = request.args.get("month", "").strip()
    query = request.args.get("q", "").strip()

    rows = filter_expenses(expenses, month=month, query=query)
    total = sum(r["price"] for r in rows)
    summary = build_category_summary(rows)
    months = sorted({e["date"][:7] for e in expenses}, reverse=True)

    return render_template(
        "index.html",
        username=session["username"],
        rows=rows,
        total=total,
        summary=summary,
        months=months,
        selected_month=month,
        search_query=query,
        today=date.today().isoformat(),
    )

@app.route("/add", methods=["POST"])
@login_required
def add():
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "").strip().lower() or "general"
    raw_price = request.form.get("price", "").strip()
    raw_date = request.form.get("date", "")

    if not title:
        flash("Expense title cannot be empty.", "error")
        return redirect(url_for("index"))

    try:
        price = float(raw_price)
        if price < 0:
            raise ValueError
    except ValueError:
        flash("Enter a valid non-negative price (e.g. 250 or 120.50).", "error")
        return redirect(url_for("index"))

    normalized_date = normalize_date(raw_date)
    if normalized_date is None:
        flash("Invalid date. Use YYYY-MM-DD, DD-MM-YYYY, or DD/MM/YYYY.", "error")
        return redirect(url_for("index"))

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO expenses (user_id, title, category, price, date)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (session["user_id"], title, category, price, normalized_date),
        )
    flash(f"Added: {title} [{category}] - ₹{price:.2f} ({normalized_date})", "ok")
    return redirect(url_for("index"))

@app.route("/delete/<int:idx>", methods=["POST"])
@login_required
def delete(idx):
    with get_conn() as conn:
        row = conn.execute(
            """
            DELETE FROM expenses
            WHERE id = %s AND user_id = %s
            RETURNING title, price
            """,
            (idx, session["user_id"]),
        ).fetchone()

    if row:
        flash(f"Deleted: {row['title']} (₹{float(row['price']):.2f})", "ok")
    else:
        flash("Invalid entry ID.", "error")

    params = {}
    if request.form.get("month"):
        params["month"] = request.form["month"]
    if request.form.get("q"):
        params["q"] = request.form["q"]

    target = url_for("index")
    if params:
        target = f"{target}?{urlencode(params)}"
    return redirect(target)



@app.route("/edit/<int:idx>", methods=["POST"])
@login_required
def edit(idx):

    title = request.form.get("title", "").strip()
    category = request.form.get("category", "").strip().lower() or "general"
    raw_price = request.form.get("price", "").strip()
    raw_date = request.form.get("date", "")

    # Validate title
    if not title:
        flash("Expense title cannot be empty.", "error")
        return redirect(url_for("index"))

    # Validate price
    try:
        price = float(raw_price)
        if price < 0:
            raise ValueError
    except ValueError:
        flash("Enter a valid non-negative price.", "error")
        return redirect(url_for("index"))

    # Validate date
    normalized_date = normalize_date(raw_date)

    if normalized_date is None:
        flash("Invalid date.", "error")
        return redirect(url_for("index"))

    with get_conn() as conn:
        row = conn.execute(
            """
            UPDATE expenses
            SET title = %s,
                category = %s,
                price = %s,
                date = %s
            WHERE id = %s AND user_id = %s
            RETURNING id
            """,
            (
                title,
                category,
                price,
                normalized_date,
                idx,
                session["user_id"],
            ),
        ).fetchone()

    if row:
        flash("Expense updated successfully.", "ok")
    else:
        flash("Expense not found.", "error")

    return redirect(url_for("index"))
