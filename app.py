import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import Flask, g, redirect, render_template, request, url_for, jsonify, flash

APP_DIR = Path(__file__).parent
DB_PATH = APP_DIR / "diet.db"

app = Flask(__name__)
app.secret_key = "local-only-diet-tracker"


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS foods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL DEFAULT 'food',
            serving_unit TEXT NOT NULL DEFAULT 'serving',
            calories REAL NOT NULL,
            protein REAL NOT NULL,
            carbs REAL NOT NULL,
            fat REAL NOT NULL,
            notes TEXT
        );

        CREATE TABLE IF NOT EXISTS log_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_date TEXT NOT NULL,
            meal TEXT NOT NULL DEFAULT 'other',
            food_id INTEGER NOT NULL,
            servings REAL NOT NULL DEFAULT 1.0,
            FOREIGN KEY (food_id) REFERENCES foods(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS exercise_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_date TEXT NOT NULL,
            activity TEXT NOT NULL,
            duration_min REAL NOT NULL DEFAULT 0,
            distance_km REAL NOT NULL DEFAULT 0,
            pace TEXT NOT NULL DEFAULT 'moderate',
            calories_burned REAL NOT NULL DEFAULT 0,
            notes TEXT
        );
        """
    )

    existing_cols = {r["name"] for r in con.execute("PRAGMA table_info(exercise_entries)")}
    for col, ddl in (
        ("distance_km", "ALTER TABLE exercise_entries ADD COLUMN distance_km REAL NOT NULL DEFAULT 0"),
        ("pace", "ALTER TABLE exercise_entries ADD COLUMN pace TEXT NOT NULL DEFAULT 'moderate'"),
    ):
        if col not in existing_cols:
            con.execute(ddl)

    if "distance_mi" in existing_cols and "distance_km" not in existing_cols:
        con.execute("UPDATE exercise_entries SET distance_km = distance_mi * 1.60934")

    defaults = {
        "age": "34",
        "height_in": "73",
        "weight_lb": "180",
        "target_calories": "2500",
        "target_protein": "180",
        "target_carbs": "250",
        "target_fat": "80",
        "target_walk_km": "0",
    }
    for k, v in defaults.items():
        con.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
        )
    con.commit()
    con.close()


def get_settings():
    rows = get_db().execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


def macros_for_entry(food_row, servings):
    return {
        "calories": food_row["calories"] * servings,
        "protein": food_row["protein"] * servings,
        "carbs": food_row["carbs"] * servings,
        "fat": food_row["fat"] * servings,
    }


MET_BY_PACE = {"slow": 2.8, "moderate": 3.5, "brisk": 5.0}
DEFAULT_KMH = {"slow": 3.2, "moderate": 5.0, "brisk": 6.5}

SEDENTARY_MULTIPLIER = 1.2


def compute_maintenance(settings):
    try:
        age = float(settings.get("age", 34))
        height_in = float(settings.get("height_in", 73))
        weight_lb = float(settings.get("weight_lb", 180))
    except (TypeError, ValueError):
        return 0.0
    weight_kg = weight_lb * 0.453592
    height_cm = height_in * 2.54
    bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + 5
    return bmr * SEDENTARY_MULTIPLIER


def estimate_walk(distance_km, duration_min, pace, weight_lb):
    pace = pace if pace in MET_BY_PACE else "moderate"
    met = MET_BY_PACE[pace]
    weight_kg = float(weight_lb) * 0.453592

    if duration_min and duration_min > 0:
        hours = duration_min / 60.0
        if not distance_km or distance_km <= 0:
            distance_km = DEFAULT_KMH[pace] * hours
    elif distance_km and distance_km > 0:
        hours = distance_km / DEFAULT_KMH[pace]
        duration_min = hours * 60.0
    else:
        return 0.0, 0.0, 0.0

    return met * weight_kg * hours, duration_min, distance_km


def exercise_burned(entry_date):
    row = get_db().execute(
        "SELECT COALESCE(SUM(calories_burned), 0) AS burned FROM exercise_entries WHERE entry_date = ?",
        (entry_date,),
    ).fetchone()
    return float(row["burned"]) if row else 0.0


def day_totals(entry_date):
    rows = get_db().execute(
        """
        SELECT f.calories, f.protein, f.carbs, f.fat, l.servings
        FROM log_entries l
        JOIN foods f ON f.id = l.food_id
        WHERE l.entry_date = ?
        """,
        (entry_date,),
    ).fetchall()
    totals = {"calories": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0}
    for r in rows:
        totals["calories"] += r["calories"] * r["servings"]
        totals["protein"] += r["protein"] * r["servings"]
        totals["carbs"] += r["carbs"] * r["servings"]
        totals["fat"] += r["fat"] * r["servings"]
    return totals


@app.route("/")
def index():
    today = date.today().isoformat()
    return redirect(url_for("day_view", entry_date=today))


@app.route("/day/<entry_date>", methods=["GET", "POST"])
def day_view(entry_date):
    try:
        d = datetime.strptime(entry_date, "%Y-%m-%d").date()
    except ValueError:
        return redirect(url_for("index"))

    db = get_db()

    if request.method == "POST":
        food_id = int(request.form["food_id"])
        servings = float(request.form.get("servings", 1) or 1)
        meal = request.form.get("meal", "other")
        db.execute(
            "INSERT INTO log_entries (entry_date, meal, food_id, servings) VALUES (?, ?, ?, ?)",
            (entry_date, meal, food_id, servings),
        )
        db.commit()
        return redirect(url_for("day_view", entry_date=entry_date))

    entries = db.execute(
        """
        SELECT l.id, l.meal, l.servings, f.name, f.serving_unit,
               f.calories, f.protein, f.carbs, f.fat
        FROM log_entries l
        JOIN foods f ON f.id = l.food_id
        WHERE l.entry_date = ?
        ORDER BY
          CASE l.meal
            WHEN 'breakfast' THEN 1
            WHEN 'lunch' THEN 2
            WHEN 'dinner' THEN 3
            WHEN 'snack' THEN 4
            ELSE 5
          END,
          l.id
        """,
        (entry_date,),
    ).fetchall()

    exercises = db.execute(
        """
        SELECT id, activity, duration_min, distance_km, pace, calories_burned
        FROM exercise_entries
        WHERE entry_date = ?
        ORDER BY id
        """,
        (entry_date,),
    ).fetchall()

    foods = db.execute("SELECT id, name, serving_unit FROM foods ORDER BY name").fetchall()
    totals = day_totals(entry_date)
    burned = exercise_burned(entry_date)
    settings = get_settings()
    prev_day = (d - timedelta(days=1)).isoformat()
    next_day = (d + timedelta(days=1)).isoformat()

    return render_template(
        "day.html",
        entry_date=entry_date,
        display_date=d.strftime("%A, %B %d, %Y"),
        prev_day=prev_day,
        next_day=next_day,
        entries=entries,
        exercises=exercises,
        foods=foods,
        totals=totals,
        burned=burned,
        settings=settings,
    )


@app.route("/log/<int:entry_id>/delete", methods=["POST"])
def delete_log(entry_id):
    db = get_db()
    row = db.execute("SELECT entry_date FROM log_entries WHERE id = ?", (entry_id,)).fetchone()
    db.execute("DELETE FROM log_entries WHERE id = ?", (entry_id,))
    db.commit()
    if row:
        return redirect(url_for("day_view", entry_date=row["entry_date"]))
    return redirect(url_for("index"))


@app.route("/exercise/<entry_date>", methods=["POST"])
def log_exercise(entry_date):
    try:
        datetime.strptime(entry_date, "%Y-%m-%d")
    except ValueError:
        return redirect(url_for("index"))

    activity = request.form.get("activity", "Walking").strip() or "Walking"
    pace = request.form.get("pace", "moderate")
    distance_km = float(request.form.get("distance_km") or 0)
    duration_min = float(request.form.get("duration_min") or 0)
    notes = request.form.get("notes", "").strip() or None

    weight_lb = float(get_settings().get("weight_lb", 180))
    calories, duration_min, distance_km = estimate_walk(
        distance_km, duration_min, pace, weight_lb
    )

    if calories <= 0:
        flash("Enter a distance or duration to log exercise.", "err")
        return redirect(url_for("day_view", entry_date=entry_date))

    db = get_db()
    db.execute(
        """INSERT INTO exercise_entries
           (entry_date, activity, duration_min, distance_km, pace, calories_burned, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (entry_date, activity, duration_min, distance_km, pace, calories, notes),
    )
    db.commit()
    return redirect(url_for("day_view", entry_date=entry_date))


@app.route("/exercise/<int:entry_id>/delete", methods=["POST"])
def delete_exercise(entry_id):
    db = get_db()
    row = db.execute(
        "SELECT entry_date FROM exercise_entries WHERE id = ?", (entry_id,)
    ).fetchone()
    db.execute("DELETE FROM exercise_entries WHERE id = ?", (entry_id,))
    db.commit()
    if row:
        return redirect(url_for("day_view", entry_date=row["entry_date"]))
    return redirect(url_for("index"))


@app.route("/foods", methods=["GET", "POST"])
def foods():
    db = get_db()
    if request.method == "POST":
        try:
            db.execute(
                """INSERT INTO foods (name, kind, serving_unit, calories, protein, carbs, fat, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    request.form["name"].strip(),
                    request.form.get("kind", "food"),
                    request.form.get("serving_unit", "serving").strip() or "serving",
                    float(request.form.get("calories", 0) or 0),
                    float(request.form.get("protein", 0) or 0),
                    float(request.form.get("carbs", 0) or 0),
                    float(request.form.get("fat", 0) or 0),
                    request.form.get("notes", "").strip() or None,
                ),
            )
            db.commit()
            flash(f"Added {request.form['name']}", "ok")
        except sqlite3.IntegrityError:
            flash("A food with that name already exists.", "err")
        return redirect(url_for("foods"))

    rows = db.execute("SELECT * FROM foods ORDER BY kind, name").fetchall()
    return render_template("foods.html", foods=rows)


@app.route("/foods/<int:food_id>/delete", methods=["POST"])
def delete_food(food_id):
    db = get_db()
    db.execute("DELETE FROM foods WHERE id = ?", (food_id,))
    db.commit()
    return redirect(url_for("foods"))


@app.route("/overview")
def overview():
    days = int(request.args.get("days", 14))
    days = max(3, min(days, 90))
    end = date.today()
    start = end - timedelta(days=days - 1)

    db = get_db()
    rows = db.execute(
        """
        SELECT l.entry_date, f.calories, f.protein, f.carbs, f.fat, l.servings
        FROM log_entries l
        JOIN foods f ON f.id = l.food_id
        WHERE l.entry_date BETWEEN ? AND ?
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchall()

    by_day = {}
    cur = start
    while cur <= end:
        by_day[cur.isoformat()] = {
            "calories": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0, "burned": 0.0,
        }
        cur += timedelta(days=1)

    for r in rows:
        d = by_day.setdefault(
            r["entry_date"],
            {"calories": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0, "burned": 0.0},
        )
        d["calories"] += r["calories"] * r["servings"]
        d["protein"] += r["protein"] * r["servings"]
        d["carbs"] += r["carbs"] * r["servings"]
        d["fat"] += r["fat"] * r["servings"]

    exercise_rows = db.execute(
        """
        SELECT entry_date, SUM(calories_burned) AS burned
        FROM exercise_entries
        WHERE entry_date BETWEEN ? AND ?
        GROUP BY entry_date
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    for r in exercise_rows:
        d = by_day.setdefault(
            r["entry_date"],
            {"calories": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0, "burned": 0.0},
        )
        d["burned"] += float(r["burned"] or 0)

    settings = get_settings()
    maintenance = compute_maintenance(settings)

    labels = sorted(by_day.keys())
    series = {
        "calories": [round(by_day[d]["calories"], 1) for d in labels],
        "protein": [round(by_day[d]["protein"], 1) for d in labels],
        "carbs": [round(by_day[d]["carbs"], 1) for d in labels],
        "fat": [round(by_day[d]["fat"], 1) for d in labels],
        "burned": [round(by_day[d]["burned"], 1) for d in labels],
        "net": [round(by_day[d]["calories"] - by_day[d]["burned"], 1) for d in labels],
        "deficit": [
            round(maintenance + by_day[d]["burned"] - by_day[d]["calories"], 1)
            if by_day[d]["calories"] > 0 else 0
            for d in labels
        ],
    }
    try:
        target_walk_km = float(settings.get("target_walk_km", 0) or 0)
    except ValueError:
        target_walk_km = 0.0
    try:
        weight_lb = float(settings.get("weight_lb", 180))
    except ValueError:
        weight_lb = 180.0
    walk_goal_kcal, _, _ = estimate_walk(target_walk_km, 0, "moderate", weight_lb)

    targets = {
        "calories": float(settings.get("target_calories", 2500)),
        "protein": float(settings.get("target_protein", 180)),
        "carbs": float(settings.get("target_carbs", 250)),
        "fat": float(settings.get("target_fat", 80)),
        "walk_km": target_walk_km,
        "burned": round(walk_goal_kcal, 1),
    }
    today_iso = date.today().isoformat()
    today_totals = day_totals(today_iso)
    today_burned = exercise_burned(today_iso)

    return render_template(
        "overview.html",
        labels=labels,
        series=series,
        targets=targets,
        days=days,
        today_totals=today_totals,
        today_burned=today_burned,
        settings=settings,
        maintenance=round(maintenance, 0),
    )


@app.route("/settings", methods=["GET", "POST"])
def settings():
    db = get_db()
    if request.method == "POST":
        for key in [
            "age",
            "height_in",
            "weight_lb",
            "target_calories",
            "target_protein",
            "target_carbs",
            "target_fat",
            "target_walk_km",
        ]:
            value = request.form.get(key, "").strip()
            if value:
                db.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
        db.commit()
        flash("Settings saved.", "ok")
        return redirect(url_for("settings"))

    s = get_settings()
    return render_template("settings.html", settings=s)


@app.route("/api/day/<entry_date>")
def api_day(entry_date):
    return jsonify(day_totals(entry_date))


if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=5000, debug=False)
