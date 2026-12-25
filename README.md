# Bellhaven CRM ownership sync

Scrapes Bellhaven's website, compares it with the CRM, and queues proposed fixes. A person approves or rejects each one. Only approved items are written.

## Run it

```
python -m venv .venv
.venv/bin/pip install -r requirements.txt     # Windows: .venv\Scripts\pip
cp .env.example .env                          # paste your CRM token into .env
.venv/bin/python pipeline.py                  # scrape, match, queue
.venv/bin/python app.py                       # review at http://127.0.0.1:5000
.venv/bin/python -m pytest                    # tests, no network needed
```

## Daily schedule

See `crontab.example`. On Windows:

```
schtasks /create /tn BellhavenSync /sc daily /st 06:15 /tr "cmd /c cd /d C:\path\to\bellhaven-crm-sync && .venv\Scripts\python pipeline.py"
```

It runs on the machine that hosts the review app because both share `review.db`, which holds the decisions.

## How it fits together

| File | Job |
|---|---|
| `bellhaven/scraper.py` | Follows the directory pager and any community linked only from the homepage or About page. Stops if the count does not equal the number the site states. |
| `bellhaven/normalize.py` | Address, name and phone cleanup |
| `bellhaven/matcher.py` | Matching and classification. Pure logic, no network. |
| `bellhaven/store.py` | SQLite record of proposals and decisions |
| `bellhaven/apply.py` | The only code that writes, and only on approval |
| `bellhaven/crm.py` | API client. Also blocks any parent change that breaks the billing SOP. |
| `app.py` | Review app |

## Why re-runs are safe

- Each proposal is identified by a hash of the exact change. A decided change is never queued again.
- If the underlying data changes so that a different fix is needed, that is a new proposal.
- Retired duplicates and accounts with a CHOW link are treated as settled.
- An approval is refused if the account changed after the proposal was made.
- If a change of ownership fails halfway, retrying reuses the account already created.
