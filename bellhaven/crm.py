"""CRM API client. Every write goes through here, so the billing SOP is enforced here too."""
import requests
from . import config


class SOPViolation(RuntimeError):
    pass


def billing_hold(acct):
    """SOP: revenue history AND outstanding AR > 0 means the parent must not change."""
    return float(acct.get("lifetime_revenue") or 0) > 0 and float(acct.get("outstanding_ar") or 0) > 0


class CRM:
    def __init__(self, token=None, base=None):
        self.base = (base or config.BASE_URL) + "/api/v1"
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token or config.CRM_TOKEN}"

    def _call(self, method, path, **kw):
        r = self.s.request(method, self.base + path, timeout=30, **kw)
        if not r.ok:
            raise RuntimeError(f"CRM {method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json()

    @staticmethod
    def _one(body):
        for k in ("data", "account"):
            if isinstance(body.get(k), dict):
                return body[k]
        return body

    def _all(self, path):
        out, page = {}, 1
        key = "account_id" if path == "/accounts" else "contact_id"
        while True:
            body = self._call("GET", path, params={"page": page, "page_size": 100})
            out.update({r[key]: r for r in body["data"]})
            if not body["data"] or len(out) >= body["total"]:
                break
            page += 1
        if len(out) != body["total"]:
            raise RuntimeError(f"{path}: expected {body['total']} rows, got {len(out)}")
        return list(out.values())

    def accounts(self):
        return self._all("/accounts")

    def contacts(self):
        return self._all("/contacts")

    def get(self, account_id):
        return self._one(self._call("GET", f"/accounts/{account_id}"))

    def create(self, fields):
        return self._one(self._call("POST", "/accounts", json=fields))["account_id"]

    def patch(self, account_id, changes):
        if "parent_id" in changes:
            cur = self.get(account_id)
            if billing_hold(cur) and cur["parent_id"] != changes["parent_id"]:
                raise SOPViolation(f"{cur['name']} has revenue and open AR; its parent must not change")
        self._call("PATCH", f"/accounts/{account_id}", json=changes)
        after = self.get(account_id)
        bad = {k: after.get(k) for k, v in changes.items() if after.get(k) != v}
        if bad:
            raise RuntimeError(f"CRM did not store the change on {account_id}: {bad}")
