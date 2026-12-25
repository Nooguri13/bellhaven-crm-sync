"""Approve = write to the CRM. Nothing else in the project calls create() or patch()."""
from . import normalize as n
from .store import now


class Stale(RuntimeError):
    pass


def approve(store, crm, key):
    p = store.get(key)
    dep = p["body"]["depends_on"]
    parent = store.get(dep) if dep else None
    if parent and parent["status"] != "approved":
        raise Stale(f"Decide this first: {parent['title']}. This item relies on it being approved.")
    if not store.claim(key):
        raise Stale("Already decided or in progress.")
    try:
        ids = {"$NEW": p["new_account_id"], "$DEP": parent["new_account_id"] if parent else ""}
        ops = p["body"]["ops"]
        for o in ops:  # check everything before writing anything
            if o["op"] == "patch":
                cur = crm.get(o["account_id"])
                moved = {k: cur[k] for k, v in o["expect"].items() if cur[k] != v}
                if moved:
                    raise Stale(f"{cur['name']} changed in the CRM since this was proposed ({', '.join(moved)}). Re-run the pipeline.")
        for o in ops:
            if o["op"] == "create" and not ids["$NEW"]:
                f = o["fields"]
                loc = {"street": f["billing_street"], "city": f["billing_city"], "state": f["billing_state"], "zip": f["billing_zip"]}
                # If an earlier attempt created it and then failed, reuse that account.
                twin = next((a for a in crm.accounts() if a["parent_id"] == f["parent_id"] and n.same_address(
                    {"street": a["billing_street"], "city": a["billing_city"], "state": a["billing_state"], "zip": a["billing_zip"]}, loc)), None)
                ids["$NEW"] = twin["account_id"] if twin else crm.create(f)
                store.set(key, new_account_id=ids["$NEW"])
            elif o["op"] == "patch":
                crm.patch(o["account_id"], {k: ids.get(v, v) for k, v in o["changes"].items()})
        store.set(key, status="approved", decided_at=now(), error="")
    except Exception as e:
        store.set(key, status="pending", error=str(e))
        raise


def reject(store, key, reason=""):
    if store.claim(key):
        store.set(key, status="rejected", reason=reason, decided_at=now())
