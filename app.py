"""Review app: python app.py, then open http://127.0.0.1:5000"""
import secrets
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
import pipeline
from bellhaven import config
from bellhaven.apply import approve, reject
from bellhaven.crm import CRM
from bellhaven.store import Store

app = Flask(__name__)
app.secret_key = secrets.token_hex(16)
TABS = ["pending", "approved", "rejected", "superseded"]


@app.before_request
def csrf():
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400, "Page expired. Reload and try again.")


@app.get("/")
def index():
    store = Store()
    tab = request.args.get("tab", "pending")
    rows = store.all()
    counts = {t: sum(r["status"] == t for r in rows) for t in TABS}
    titles = {r["key"]: r for r in rows}
    return render_template("index.html", rows=[r for r in rows if r["status"] == tab], tab=tab, tabs=TABS,
                           counts=counts, by_key=titles, run=store.last_run(), base=config.BASE_URL)


@app.post("/run")
def run():
    try:
        s = pipeline.run(Store())
        flash(f"Pipeline finished: {s['new']} new, {s['already_decided']} already decided, {s['matched_no_change']} matched with no change.")
    except Exception as e:
        flash(f"Pipeline stopped: {e}")
    return redirect(url_for("index"))


@app.post("/decide/<key>")
def decide(key):
    store = Store()
    p = store.get(key) or abort(404)
    try:
        if request.form["action"] == "approve":
            approve(store, CRM(), key)
            flash(f"Written to CRM: {p['title']}")
        else:
            reject(store, key, request.form.get("reason", "").strip())
            flash(f"Rejected: {p['title']}")
    except Exception as e:
        flash(f"Not applied: {e}")
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)
