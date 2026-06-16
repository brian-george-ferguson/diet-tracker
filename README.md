# Diet Tracker

Local-only diet & macro tracker. Stores everything in a SQLite file (`diet.db`) next to `app.py`. Nothing leaves your machine.

## What it does
- Maintain a **library of foods and meals** with calories, protein, carbs, fat per serving.
- Pick **any day** (calendar / prev / next) and log what you ate.
- See per-day **totals vs targets** with progress bars.
- **Overview** page with line/bar/doughnut charts: last 7/14/30/60/90 days, today's macro split, average vs target.
- **Settings**: edit age / height / weight and daily macro targets.

Defaults assume a 34 yr / 6'1" / 180 lb male at moderate activity (TDEE ~2,500 kcal, 180 g protein / 250 g carbs / 80 g fat).

## Run it
Double-click `run.bat`. It creates a virtual environment on first run, installs Flask, opens your browser to <http://127.0.0.1:5000>, and serves the app.

Manual run:
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

## Where the data lives
- `diet.db` — SQLite database (foods, log entries, settings, exercise entries placeholder).
  Back it up by copying that one file.

## Tech
Python 3 + Flask + SQLite + Chart.js (loaded from CDN). No build step.
