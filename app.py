from collections import defaultdict
from datetime import date, datetime
import os
from urllib.parse import urlencode

from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, url_for
import psycopg
from psycopg.rows import dict_row

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-local-expense-tracker")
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
            CREATE TABLE IF NOT EXISTS expenses (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'general',
                price NUMERIC(12, 2) NOT NULL CHECK (price >= 0),
                date TEXT NOT NULL
            )
            """
        )


def load_expenses():
    with get_conn() as conn:
        return conn.execute(
            "SELECT id, title, category, price, date FROM expenses ORDER BY date DESC, id DESC"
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


@app.route("/", methods=["GET"])
def index():
    expenses = load_expenses()
    month = request.args.get("month", "").strip()
    query = request.args.get("q", "").strip()

    rows = filter_expenses(expenses, month=month, query=query)
    total = sum(r["price"] for r in rows)
    summary = build_category_summary(rows)
    months = sorted({e["date"][:7] for e in expenses}, reverse=True)

    return render_template(
        "index.html",
        rows=rows,
        total=total,
        summary=summary,
        months=months,
        selected_month=month,
        search_query=query,
        today=date.today().isoformat(),
    )


@app.route("/add", methods=["POST"])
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
            INSERT INTO expenses (title, category, price, date)
            VALUES (%s, %s, %s, %s)
            """,
            (title, category, price, normalized_date),
        )
    flash(f"Added: {title} [{category}] - ₹{price:.2f} ({normalized_date})", "ok")
    return redirect(url_for("index"))


@app.route("/delete/<int:idx>", methods=["POST"])
def delete(idx):
    with get_conn() as conn:
        row = conn.execute(
            "DELETE FROM expenses WHERE id = %s RETURNING title, price",
            (idx,),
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
