"""Daily job: scrape, match, queue proposals. Read-only against the CRM.

    python pipeline.py            queue proposals for review
    python pipeline.py --dry-run  print them, store nothing
"""
import sys
from bellhaven import config
from bellhaven.crm import CRM
from bellhaven.matcher import Matcher
from bellhaven.scraper import scrape
from bellhaven.store import Store


def run(store=None, dry=False):
    crm = CRM()
    m = Matcher(scrape(), crm.accounts(), crm.contacts())
    m.run()
    if dry:
        for p in m.proposals:
            print(f"[{p['confidence']:6}] {p['kind']:9} {p['title']}")
        return {"matched_no_change": len(m.matches), "proposed": len(m.proposals)}
    return (store or Store()).sync(m.proposals, len(m.matches))


if __name__ == "__main__":
    if not config.CRM_TOKEN:
        sys.exit("Set CRM_TOKEN in .env first (see .env.example)")
    print(run(dry="--dry-run" in sys.argv))
