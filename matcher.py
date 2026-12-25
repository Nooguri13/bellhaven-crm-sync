"""Turn (website locations, CRM accounts, contacts) into proposals. Pure logic, no I/O.

A proposal = {key, kind, title, confidence, location, account_id, ops, evidence, depends_on}
ops are the exact API writes: {"op": "patch", account_id, changes, expect} or {"op": "create", fields}.
"$NEW" in a patch is replaced by the id of the account created earlier in the same proposal.
"""
import hashlib
import json
from . import config, normalize as n
from .crm import billing_hold


def addr(a):
    return {"street": a["billing_street"], "city": a["billing_city"], "state": a["billing_state"], "zip": a["billing_zip"]}


def fmt(a):
    return f"{a['street']}, {a['city']}, {a['state']} {a['zip']}"


def money(a):
    return f"lifetime revenue ${a['lifetime_revenue']:,.0f}, outstanding AR ${a['outstanding_ar']:,.0f}"


def settled(a):
    """Already resolved: a retired duplicate, or an old account preserved after a CHOW."""
    return bool(a["duplicate_of_account"] or a["chow_current_account"])


def fingerprint(kind, subject, ops):
    """Identity of a decision. Notes are excluded so rewording never re-opens a decided item."""
    core = []
    for o in ops:
        f = o.get("changes") or o.get("fields")
        core.append([o["op"], o.get("account_id"), {k: v for k, v in f.items() if k != "note"}])
    return hashlib.sha256(json.dumps([kind, subject, core], sort_keys=True).encode()).hexdigest()[:16]


class Matcher:
    def __init__(self, locations, accounts, contacts=()):
        self.locs, self.accts = locations, accounts
        self.parent = next(a for a in accounts if a["name"] == config.PARENT_NAME)
        self.pid = self.parent["account_id"]
        self.facilities = [a for a in accounts if not a["name"].endswith("(Parent Account)")]
        self.contacts = {}
        for c in contacts:
            self.contacts.setdefault(c["account_id"], []).append(c)
        self.proposals, self.matches = [], []

    # ---------- helpers
    def admin_on(self, loc, a):
        return any(c["name"] == loc["administrator"] for c in self.contacts.get(a["account_id"], []))

    def propose(self, kind, title, confidence, loc, acct, ops, evidence, depends_on=None):
        for o in ops:
            if o["op"] == "patch":
                cur = next(a for a in self.accts if a["account_id"] == o["account_id"])
                watch = set(o["changes"]) | {"parent_id", "lifetime_revenue", "outstanding_ar", "status"}
                o["expect"] = {k: cur[k] for k in sorted(watch)}
                o["account_name"] = cur["name"]
                o["parent_name"] = cur["parent_name"]
        subject = loc["slug"] if loc else acct["account_id"]
        p = {"key": fingerprint(kind, subject, ops), "kind": kind, "title": title, "confidence": confidence,
             "location": loc, "account_id": acct["account_id"] if acct else None,
             "ops": ops, "evidence": evidence, "depends_on": depends_on}
        self.proposals.append(p)
        return p["key"]

    def note(self, a, text):
        return f"{a['note']}\n{text}".strip()

    def new_account(self, loc, note):
        return {"name": loc["name"], "parent_id": self.pid, "billing_street": loc["street"],
                "billing_city": loc["city"], "billing_state": loc["state"], "billing_zip": loc["zip"],
                "care_type": config.CARE_TYPES[loc["care"][0]], "phone": loc["phone"], "status": "Active", "note": note}

    # ---------- matching
    def candidates(self, loc):
        """Accounts for this physical facility. A name alone never matches across cities."""
        hits = []
        for a in self.facilities:
            if settled(a):
                continue
            here = a["billing_state"] == loc["state"] and n.city(a["billing_city"]) == n.city(loc["city"])
            if n.same_address(addr(a), loc):
                hits.append((a, "same street address"))
            elif here and n.is_po_box(a["billing_street"]) and (
                    n.name(a["name"]) == n.name(loc["name"]) or n.phone(a["phone"]) == n.phone(loc["phone"])):
                hits.append((a, "PO box in CRM; same city plus matching name or phone"))
        return hits

    def near_misses(self, loc):
        out = []
        for a in self.facilities:
            if settled(a):
                continue
            sim = n.name_similarity(a["name"], loc["name"])
            here = a["billing_state"] == loc["state"] and n.city(a["billing_city"]) == n.city(loc["city"])
            shared = set(n.name(a["name"]).split()) & set(n.name(loc["name"]).split()) - {"bellhaven", "senior", "living"}
            if sim >= 0.9 or (here and shared):
                out.append(f"Looked at and ruled out: {a['name']}, {fmt(addr(a))}, "
                           f"{a['parent_name'] or 'no parent'}. Different address, so a different building.")
        return out

    def rank(self, loc, a):
        """Which copy survives when one facility has several accounts. Highest wins."""
        legacy = max((v for k, v in config.ACQUIRED.items() if a["parent_name"].startswith(k)), default=0)
        return (a["parent_id"] == self.pid, a["status"] == "Active", n.phone(a["phone"]) == n.phone(loc["phone"]),
                self.admin_on(loc, a), a["lifetime_revenue"] > 0, legacy, a["account_id"])

    def run(self):
        for loc in self.locs:
            hits = self.candidates(loc)
            if hits:
                self.handle_match(loc, hits)
            else:
                ev = [f"Website: {loc['name']}, {fmt(loc)} ({loc['found_on']}).",
                      "No CRM account at this address in any status."] + self.near_misses(loc)
                self.propose("create", f"Create {loc['name']}", "high", loc, None,
                             [{"op": "create", "fields": self.new_account(loc, f"Created from Bellhaven website listing: {loc['url']}")}], ev)
        self.handle_orphans()
        return self.proposals

    def evidence(self, loc, a, how):
        ev = [f"Website: {loc['name']}, {fmt(loc)} ({loc['found_on']}).",
              f"CRM: {a['name']}, {fmt(addr(a))}, parent {a['parent_name'] or 'none'}.", f"Match basis: {how}."]
        same = n.phone(a["phone"]) == n.phone(loc["phone"])
        ev.append(f"Phone: {'matches' if same else 'differs'} (website {loc['phone']}, CRM {a['phone'] or 'blank'}).")
        if self.admin_on(loc, a):
            ev.append(f"Website administrator {loc['administrator']} is a contact on this account.")
        ev.append("Billing: " + money(a) + ".")
        return ev

    def handle_match(self, loc, hits):
        hits.sort(key=lambda h: self.rank(loc, h[0]), reverse=True)
        (win, how), losers = hits[0], hits[1:]
        ev = self.evidence(loc, win, how)
        owned = win["parent_id"] == self.pid
        # A tie-break was needed if nothing solid separates the winner from the runner-up.
        guess = bool(losers) and self.rank(loc, win)[:5] == self.rank(loc, losers[0][0])[:5]
        if guess:
            ev.append("Judgement call: no copy is under Bellhaven and none matches on phone, contacts or revenue. "
                      "Kept the Harborview/Cedar Trail copy in that order, because Bellhaven's About page says it "
                      "absorbed Harborview whole but only select Cedar Trail communities.")
        dep, survivor = None, win["account_id"]

        if not owned and billing_hold(win):
            ev.append("SOP: revenue history and open AR, so the old account keeps its parent. "
                      "Create a new account under Bellhaven and point chow_current_account at it.")
            dep = self.propose("chow", f"Change of ownership: {win['name']}", "high", loc, win, [
                {"op": "create", "fields": self.new_account(
                    loc, f"Change of ownership from {win['parent_name']}. Prior account {win['account_id']} kept for billing.")},
                {"op": "patch", "account_id": win["account_id"], "changes": {"chow_current_account": "$NEW"}}], ev)
            survivor = "$DEP"
        else:
            changes, why = {}, []
            if not owned:
                changes["parent_id"] = self.pid
                why.append(f"moved from {win['parent_name'] or 'no parent'}")
                ev.append("SOP: no revenue history or no open AR, so re-parent this account directly.")
            if n.name(win["name"]) != n.name(loc["name"]):
                changes["name"] = loc["name"]
                why.append(f"formerly {win['name']}")
            for f, k, eq in (("billing_street", "street", lambda x, y: n.street(x) == n.street(y)),
                             ("billing_city", "city", lambda x, y: n.city(x) == n.city(y)),
                             ("billing_zip", "zip", lambda x, y: x == y)):
                if not eq(win[f], loc[k]):
                    changes[f] = loc[k]
                    why.append(f"{f} was {win[f] or 'blank'}")
            if win["status"] != "Active":
                changes["status"] = "Active"
                why.append(f"status was {win['status']}")
            if changes:
                kind = "reparent" if "parent_id" in changes else "rename" if "name" in changes else "fix"
                verb = {"reparent": "Move under Bellhaven", "rename": "Update outdated name", "fix": "Fix address"}[kind]
                changes["note"] = self.note(win, f"Matched to Bellhaven website; {'; '.join(why)}.")
                dep = self.propose(kind, f"{verb}: {win['name']}", "medium" if guess else "high", loc, win,
                                   [{"op": "patch", "account_id": win["account_id"], "changes": changes}], ev)
            else:
                self.matches.append({"location": loc["name"], "account_id": win["account_id"], "account": win["name"]})
                if win["name"] != loc["name"]:
                    self.propose("spelling", f"Optional: match website spelling of {loc['name']}", "low", loc, win,
                                 [{"op": "patch", "account_id": win["account_id"], "changes": {"name": loc["name"]}}],
                                 ev + ["Same facility and correct parent. Only the wording of the name differs, "
                                       "so this is cosmetic and safe to reject."])

        for a, h in losers:
            lev = self.evidence(loc, a, h)
            lev.append(f"Surviving account: {win['name']} ({win['account_id']}), {win['parent_name'] or 'no parent'}, "
                       f"phone {win['phone']}, {money(win)}.")
            if a["parent_id"] != self.pid and billing_hold(a):
                lev.append("SOP: revenue and open AR, so this copy is preserved and linked, not retired.")
                ch, kind, verb = {"chow_current_account": survivor}, "chow_link", "Link old account"
            else:
                ch = {"duplicate_of_account": survivor, "status": "Inactive",
                      "note": self.note(a, f"Duplicate of the Bellhaven account for {loc['name']}, same address.")}
                kind, verb = "duplicate", "Retire duplicate"
            self.propose(kind, f"{verb}: {a['name']} ({a['parent_name'].replace(' (Parent Account)', '') or 'no parent'})",
                         "medium" if guess else "high", loc, a,
                         [{"op": "patch", "account_id": a["account_id"], "changes": ch}], lev, dep)

    def handle_orphans(self):
        """Accounts under Bellhaven that the website no longer lists."""
        for a in self.facilities:
            if a["parent_id"] != self.pid or settled(a) or a["status"] != "Active":
                continue
            if any(h["account_id"] == a["account_id"] for l in self.locs for h, _ in self.candidates(l)):
                continue
            ev = [f"CRM: {a['name']}, {fmt(addr(a))}, under Bellhaven.",
                  f"Not among the {len(self.locs)} communities on the website (directory, homepage and About page).",
                  "Billing: " + money(a) + "."]
            twin = next((b for b in self.facilities if b is not a and not settled(b) and b["status"] == "Active"
                         and b["parent_id"] not in ("", self.pid) and n.same_address(addr(b), addr(a))), None)
            if twin:
                ev.append(f"Another operator now has this address: {twin['name']} ({twin['account_id']}), {twin['parent_name']}. "
                          "Together with the website removal, that points to a sale.")
                if billing_hold(a):
                    ev.append("SOP: revenue and open AR, so leave this account as it is. The new owner's account "
                              "already exists, so link to it instead of creating another copy.")
                    ops = [{"op": "patch", "account_id": a["account_id"], "changes": {"chow_current_account": twin["account_id"]}}]
                    self.propose("chow_link", f"Sold: link {a['name']} to {twin['name']}", "high", None, a, ops, ev)
                else:
                    ops = [{"op": "patch", "account_id": a["account_id"], "changes": {
                        "duplicate_of_account": twin["account_id"], "status": "Inactive",
                        "note": self.note(a, f"Left Bellhaven; now {twin['name']} under {twin['parent_name']}.")}}]
                    self.propose("duplicate", f"Sold: retire {a['name']}", "high", None, a, ops, ev)
            else:
                ev.append("No successor account at this address. Missing from a website does not prove a sale or a closure, "
                          "so flag it for a person to check and leave the parent alone.")
                self.propose("orphan", f"Not on website: {a['name']}", "medium", None, a, [
                    {"op": "patch", "account_id": a["account_id"], "changes": {"status": "Needs Review", "note": self.note(
                        a, "No longer listed on the Bellhaven website and no successor found. Confirm whether it was sold or closed.")}}], ev)
