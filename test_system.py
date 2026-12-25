"""End-to-end tests on a snapshot of the sandbox with an in-memory CRM. No network."""
import copy
import json
from pathlib import Path
import pytest
from bellhaven import normalize as n
from bellhaven.apply import Stale, approve, reject
from bellhaven.crm import CRM, SOPViolation
from bellhaven.matcher import Matcher
from bellhaven.store import Store

FIX = json.loads((Path(__file__).parent / "fixture.json").read_text())


class FakeCRM(CRM):
    def __init__(self):
        self.rows = {a["account_id"]: copy.deepcopy(a) for a in FIX["accounts"]}
        self.writes, self.fail_next_patch = 0, False

    def _call(self, method, path, **kw):
        if method == "GET" and path == "/accounts":
            return {"data": copy.deepcopy(list(self.rows.values())), "total": len(self.rows)}
        if method == "GET":
            return dict(self.rows[path.split("/")[-1]])
        self.writes += 1
        if method == "POST":
            i = f"NEW{len(self.rows)}"
            base = dict(lifetime_revenue=0, outstanding_ar=0, chow_current_account="", duplicate_of_account="", note="")
            self.rows[i] = {**base, **kw["json"], "account_id": i, "parent_name": ""}
            return self.rows[i]
        if self.fail_next_patch:
            self.fail_next_patch = False
            raise RuntimeError("network blip")
        self.rows[path.split("/")[-1]].update(kw["json"])
        return {}

    def named(self, name, **kw):
        return [a for a in self.rows.values() if a["name"] == name and all(a[k] == v for k, v in kw.items())]


def plan(crm):
    m = Matcher(FIX["locations"], crm.accounts(), FIX["contacts"])
    m.run()
    return m


@pytest.fixture
def env(tmp_path):
    crm, store = FakeCRM(), Store(str(tmp_path / "t.db"))
    m = plan(crm)
    store.sync(m.proposals, len(m.matches))
    return crm, store, m


def approve_all(crm, store):
    for _ in range(3):
        for r in store.all():
            if r["status"] == "pending":
                try:
                    approve(store, crm, r["key"])
                except Stale:
                    pass
        m = plan(crm)
        store.sync(m.proposals, len(m.matches))


def key(store, text):
    return next(r["key"] for r in store.all() if text in r["title"])


def test_pipeline_never_writes(env):
    assert env[0].writes == 0


def test_end_state(env):
    crm, store, m = env
    approve_all(crm, store)
    pid = m.pid
    # Every website community has exactly one live account under Bellhaven at its address.
    for loc in FIX["locations"]:
        live = [a for a in crm.rows.values() if a["parent_id"] == pid and a["status"] == "Active"
                and n.street(a["billing_street"]) == n.street(loc["street"]) and a["billing_zip"] == loc["zip"]]
        assert len(live) == 1, loc["name"]
        assert n.name(live[0]["name"]) == n.name(loc["name"])
    # SOP cases: old account untouched except for the CHOW link.
    for old_name in ("Bellhaven of Tiffin", "Bellhaven of Marietta", "Bellhaven of Sandusky"):
        before = next(a for a in FIX["accounts"] if a["name"] == old_name)
        after = crm.rows[before["account_id"]]
        assert after["chow_current_account"] in crm.rows
        assert {**after, "chow_current_account": ""} == before
    # Accounts unrelated to Bellhaven were not touched.
    touched = {o.get("account_id") for r in store.all() for o in r["body"]["ops"]}
    for a in FIX["accounts"]:
        if a["account_id"] not in touched:
            assert crm.rows[a["account_id"]] == a
    # Duplicates point at a live account.
    for a in crm.rows.values():
        if a["duplicate_of_account"]:
            assert a["status"] == "Inactive" and crm.rows[a["duplicate_of_account"]]["status"] == "Active"


def test_lookalikes_are_not_matched(env):
    crm, store, _ = env
    approve_all(crm, store)
    for name in ("Amberly Manor", "Union Square Senior Living", "Maplewood Senior Care Center"):
        a = next(x for x in FIX["accounts"] if x["name"] == name)
        assert crm.rows[a["account_id"]] == a


def test_rerun_after_approvals_is_quiet(env):
    crm, store, _ = env
    approve_all(crm, store)
    writes = crm.writes
    assert plan(crm).proposals == []
    approve_all(crm, store)
    assert crm.writes == writes


def test_rejected_item_stays_rejected(env):
    crm, store, _ = env
    k = key(store, "Coldwater")
    reject(store, k, "checking with sales")
    m = plan(crm)
    s = store.sync(m.proposals, len(m.matches))
    assert s["new"] == 0 and s["already_decided"] == 1
    assert store.get(k)["status"] == "rejected"


def test_chow_retry_does_not_create_twice(env):
    crm, store, _ = env
    k, before = key(store, "Tiffin"), len(crm.rows)
    crm.fail_next_patch = True
    with pytest.raises(RuntimeError):
        approve(store, crm, k)
    assert store.get(k)["status"] == "pending"
    approve(store, crm, k)
    assert len(crm.rows) == before + 1


def test_sop_guard_blocks_reparent_even_if_asked(env):
    crm, _, m = env
    a = crm.named("Bellhaven of Tiffin")[0]
    with pytest.raises(SOPViolation):
        crm.patch(a["account_id"], {"parent_id": m.pid})


def test_stale_proposal_is_refused(env):
    crm, store, _ = env
    crm.named("Bellhaven Crossings of Lima")[0]["outstanding_ar"] = 900
    with pytest.raises(Stale):
        approve(store, crm, key(store, "Lima"))
    assert crm.writes == 0


def test_dependent_duplicate_waits_for_survivor(env):
    crm, store, _ = env
    with pytest.raises(Stale):
        approve(store, crm, key(store, "Kettering Senior Campus"))


def test_normalisation():
    assert n.street("4850 Northwest Sylvania Avenue") == n.street("4850 NW Sylvania Ave")
    assert n.name("Bellhaven Health Care Center of Ashland") == n.name("Bellhaven Healthcare Centre of Ashland")
    assert n.name("Bellhaven of Carlisle") != n.name("Bellhaven of New Carlisle")
