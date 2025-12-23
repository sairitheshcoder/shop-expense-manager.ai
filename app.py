import os
import sqlite3
from datetime import datetime

from flask import (
    Flask,
    request,
    jsonify,
    render_template,
    g,
    redirect,
    url_for,
    session,
    flash,
)
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv

# Load variables from .env (GEMINI_API_KEY, FLASK_SECRET_KEY, etc.)
load_dotenv()

# Optional: Gemini AI (new Google Gen AI SDK)
try:
    from google import genai
except ImportError:
    genai = None

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if genai and GEMINI_API_KEY:
    client = genai.Client(api_key=GEMINI_API_KEY)
else:
    client = None

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "dev-secret-change-me")
CORS(app)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "expenses.db")

# ----------------- DB helpers -----------------


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()

    # Users table (with profile fields)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            business_name TEXT DEFAULT '',
            shop_description TEXT DEFAULT ''
        )
        """
    )

    # Expenses table with user_id
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT NOT NULL,
            amount REAL NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
        """
    )

    db.commit()


@app.before_request
def ensure_db_initialized():
    if not hasattr(app, "_db_initialized"):
        init_db()
        app._db_initialized = True


def current_user_id():
    return session.get("user_id")


# ----------------- Auth routes -----------------


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = (request.form.get("password") or "").strip()

        if not username or not password:
            flash("Username and password are required.", "error")
            return redirect(url_for("register"))

        db = get_db()
        existing = db.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if existing:
            flash("Username already taken. Choose another.", "error")
            return redirect(url_for("register"))

        pw_hash = generate_password_hash(password)
        db.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?)",
            (username, pw_hash),
        )
        db.commit()

        flash("Account created. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = (request.form.get("password") or "").strip()

        db = get_db()
        user = db.execute(
            "SELECT id, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if not user or not check_password_hash(user["password_hash"], password):
            flash("Invalid username or password.", "error")
            return redirect(url_for("login"))

        session["user_id"] = user["id"]
        session["username"] = username
        flash("Logged in successfully.", "success")
        # IMPORTANT: redirect to index (dashboard)
        return redirect(url_for("index"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Logged out.", "success")
    return redirect(url_for("login"))


# ----------------- HTML main page (index) -----------------


@app.route("/")
def index():
    if not current_user_id():
        return redirect(url_for("login"))
    return render_template("index.html", username=session.get("username"))


# ----------------- Profile page -----------------


@app.route("/profile", methods=["GET", "POST"])
def profile():
    uid = current_user_id()
    if not uid:
        return redirect(url_for("login"))

    db = get_db()

    if request.method == "POST":
        business_name = (request.form.get("business_name") or "").strip()
        shop_description = (request.form.get("shop_description") or "").strip()

        db.execute(
            """
            UPDATE users
            SET business_name = ?, shop_description = ?
            WHERE id = ?
            """,
            (business_name, shop_description, uid),
        )
        db.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("profile"))

    row = db.execute(
        "SELECT username, business_name, shop_description FROM users WHERE id = ?",
        (uid,),
    ).fetchone()

    if row is None:
        # Session has invalid user_id; force re-login
        session.clear()
        return redirect(url_for("login"))

    return render_template(
        "profile.html",
        username=row["username"],
        business_name=row["business_name"] or "",
        shop_description=row["shop_description"] or "",
    )


# ----------------- Expenses API (per user) -----------------


@app.route("/api/expense", methods=["GET"])
def list_expenses():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Not logged in"}), 401

    db = get_db()
    rows = db.execute(
        """
        SELECT date, description, category, amount
        FROM expenses
        WHERE user_id = ?
        ORDER BY date DESC
        """,
        (uid,),
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/expense", methods=["POST"])
def add_expense():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Not logged in"}), 401

    data = request.get_json(force=True)

    date_str = data.get("date", "")
    amount = data.get("amount", "")
    category = (data.get("category") or "Other").strip()
    description = (data.get("description") or "No description").strip()

    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d").date()
    except Exception:
        return jsonify({"error": "Invalid date"}), 400

    try:
        amount_val = float(amount)
    except Exception:
        return jsonify({"error": "Invalid amount"}), 400

    db = get_db()
    db.execute(
        """
        INSERT INTO expenses (user_id, date, description, category, amount)
        VALUES (?, ?, ?, ?, ?)
        """,
        (uid, dt.isoformat(), description, category, amount_val),
    )
    db.commit()

    return jsonify({"message": "Saved"}), 201


# ----------------- AI: parse text -----------------


@app.route("/api/ai/parse-text", methods=["POST"])
def ai_parse_text():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Not logged in"}), 401

    data = request.get_json(force=True)
    text = (data.get("text") or "").strip()

    if not text:
        return jsonify({"error": "No text"}), 400

    # Fallback if no Gemini client
    if not client:
        words = text.split()
        amount = 0.0
        for w in words:
            try:
                amount = float(w)
                break
            except ValueError:
                continue
        return jsonify(
            {
                "amount": amount,
                "category": "General",
                "description": text,
                "note": "Local parse (no Gemini key set)",
            }
        )

    prompt = f"""
You are an assistant that extracts expense details from text.
From this text: "{text}"
Return ONLY valid JSON with keys:
- amount (number)
- category (string)
- description (string)
"""

    try:
        resp = client.models.generate_content(
            model="gemini-1.5-flash",
            contents=prompt,
        )

        import json
        import re

        m = re.search(r"\{.*\}", resp.text, re.S)
        parsed = json.loads(m.group(0)) if m else {}
        return jsonify(parsed)
    except Exception:
        return jsonify(
            {
                "amount": 0,
                "category": "General",
                "description": text,
                "note": "Gemini parse failed, fallback used",
            }
        )


# ----------------- AI: insights -----------------


@app.route("/api/ai/insights", methods=["GET"])
def ai_insights():
    uid = current_user_id()
    if not uid:
        return jsonify({"error": "Not logged in"}), 401

    db = get_db()
    rows = db.execute(
        """
        SELECT date, description, category, amount
        FROM expenses
        WHERE user_id = ?
        ORDER BY date DESC
        """,
        (uid,),
    ).fetchall()
    expenses = [dict(r) for r in rows]

    if not expenses:
        return jsonify({"insights": "No expenses yet. Add some first!"})

    total = sum(e["amount"] for e in expenses)
    by_cat = {}
    for e in expenses:
        by_cat[e["category"]] = by_cat.get(e["category"], 0) + e["amount"]

    # Simple local insight if no Gemini client
    if not client:
        top_cat = max(by_cat.items(), key=lambda x: x[1])[0]
        txt = (
            f"Total spend: ₹{total:.2f}. "
            f"Highest category: {top_cat} (₹{by_cat[top_cat]:.2f}). "
            f"Try reducing this category to save more."
        )
        return jsonify({"insights": txt})

    msg = "Here are my recent expenses:\n"
    for e in expenses:
        msg += f"- {e['date']} {e['category']} {e['amount']}: {e['description']}\n"
    msg += "\nGive 3 short bullet insights to save money, simple English."

    try:
        resp = client.models.generate_content(
            model="gemini-1.5-flash",
            contents=msg,
        )
        return jsonify({"insights": resp.text})
    except Exception:
        return jsonify(
            {
                "insights": "Could not get AI insights, but total spend is "
                f"₹{total:.2f}.",
            }
        )


# ----------------- Main -----------------


if __name__ == "__main__":
    app.run(debug=True)
