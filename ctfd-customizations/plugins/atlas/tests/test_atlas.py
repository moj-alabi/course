"""
Run from the CTFd root:  PYTHONPATH=. pytest CTFd/plugins/atlas/tests -q
Uses the in-memory mock provider, so no Proxmox server is needed.
"""
import os
import time
from datetime import timedelta

import pytest

os.environ["PROXMOX_PROVIDER"] = "mock"
os.environ["PROXMOX_POOL"] = "ctf-students"
os.environ["PROXMOX_NAME_PREFIX"] = "ctfd"
os.environ["PROXMOX_DISABLE_REAPER"] = "1"
os.environ["PROXMOX_MAX_ACTIVE_PER_ACCOUNT"] = "2"
# Provisioning runs in background threads, which need real (per-thread) DB
# connections; the default in-memory SQLite shares a single connection.
os.environ["TESTING_DATABASE_URL"] = "sqlite:////tmp/ctfd-proxmox-plugin-test.db"

from CTFd.models import db  # noqa: E402
from CTFd.plugins.atlas import service  # noqa: E402
from CTFd.plugins.atlas.client import ProxmoxError, get_client, reset_mock  # noqa: E402
from CTFd.plugins.atlas.models import ProxmoxChallenge, ProxmoxInstance, utcnow  # noqa: E402
from tests.helpers import (  # noqa: E402
    create_ctfd, destroy_ctfd, gen_flag, gen_team, login_as_user, register_user,
)


@pytest.fixture()
def app():
    reset_mock()
    app = create_ctfd(enable_plugins=True)
    yield app
    destroy_ctfd(app)
    reset_mock()


def make_challenge(name="Box", guest_type="qemu", vmid=9001, **kw):
    chal = ProxmoxChallenge(
        name=name, category="Labs", description="d", value=100, state="visible",
        type="atlas", guest_type=guest_type, template_node="pve1",
        template_vmid=vmid, template_name="tmpl", service_port=kw.pop("service_port", 22),
        service_label="SSH", ttl_minutes=kw.pop("ttl", 60),
        max_renewals=kw.pop("renewals", 2), **kw)
    db.session.add(chal)
    db.session.commit()
    return chal.id


def api(client, method, path, body=None):
    # The CTFd test client adds the CSRF header itself whenever json= is passed.
    fn = getattr(client, method)
    kwargs = {"json": body} if body is not None else {}
    return fn("/plugins/atlas/api/" + path, **kwargs)


def wait_for(client, cid, status, timeout=10):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = client.get("/plugins/atlas/api/status/%d" % cid).get_json()
        inst = last.get("instance")
        if (inst and inst["status"] == status) or (status is None and not inst):
            return last
        time.sleep(0.1)
    raise AssertionError("never reached %r, last=%r" % (status, last))


def test_challenge_type_registered_and_templates_listed(app):
    from CTFd.plugins.challenges import CHALLENGE_CLASSES
    assert "atlas" in CHALLENGE_CLASSES
    with app.app_context():
        admin = login_as_user(app, name="admin", password="password")
        data = admin.get("/plugins/atlas/admin/templates").get_json()
        assert data["success"]
        assert {(t["type"], t["vmid"]) for t in data["templates"]} == {("qemu", 9001), ("lxc", 9002)}
        # students must not see it
        register_user(app)
        student = login_as_user(app)
        assert student.get("/plugins/atlas/admin/templates").status_code in (302, 403)


def test_start_boots_a_clone_and_reports_ip(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        r = api(c, "post", "start", {"challenge_id": cid})
        assert r.status_code == 200 and r.get_json()["instance"]["status"] == "provisioning"
        inst = wait_for(c, cid, "running")["instance"]
        assert inst["ip"].startswith("10.99.0.") and inst["port"] == 22
        assert 0 < inst["seconds_left"] <= 3600
        assert "vmid" not in inst and "node" not in inst  # students never see internals

        row = ProxmoxInstance.query.one()
        guest = get_client().get_guest(row.vmid)
        assert guest["pool"] == "ctf-students" and guest["name"].startswith("ctfd-")
        assert guest["template"] == 0 and guest["status"] == "running"
        # the template itself is untouched
        assert get_client().get_guest(9001)["template"] == 1


def test_lxc_template_clones_as_lxc(app):
    with app.app_context():
        cid = make_challenge(guest_type="lxc", vmid=9002)
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        assert get_client().get_guest(ProxmoxInstance.query.one().vmid)["type"] == "lxc"


def test_start_is_idempotent(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        assert ProxmoxInstance.query.count() == 1
        assert len([g for g in get_client().list_guests() if g["name"].startswith("ctfd-")]) == 1


def test_per_account_quota(app):
    with app.app_context():
        ids = [make_challenge(name="B%d" % i) for i in range(3)]
        register_user(app)
        c = login_as_user(app)
        assert api(c, "post", "start", {"challenge_id": ids[0]}).status_code == 200
        assert api(c, "post", "start", {"challenge_id": ids[1]}).status_code == 200
        r = api(c, "post", "start", {"challenge_id": ids[2]})
        assert r.status_code == 429 and "at most 2" in r.get_json()["error"]


def test_stop_destroys_the_guest(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        vmid = ProxmoxInstance.query.one().vmid
        assert api(c, "post", "stop", {"challenge_id": cid}).status_code == 200
        wait_for(c, cid, None)
        row = ProxmoxInstance.query.one()
        assert row.status == "stopped" and row.active_key is None
        assert get_client().get_guest(vmid) is None
        # a new machine only after the waiting period (tested in detail below)
        assert api(c, "post", "start", {"challenge_id": cid}).status_code == 429


def test_other_students_cannot_see_or_stop_my_machine(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        alice = login_as_user(app, name="alice", password="pw123456")
        bob = login_as_user(app, name="bob", password="pw123456")
        api(alice, "post", "start", {"challenge_id": cid})
        wait_for(alice, cid, "running")
        assert bob.get("/plugins/atlas/api/status/%d" % cid).get_json()["instance"] is None
        assert api(bob, "post", "stop", {"challenge_id": cid}).status_code == 404
        assert api(bob, "post", "renew", {"challenge_id": cid}).status_code == 404
        assert ProxmoxInstance.query.one().status == "running"


def test_renew_is_capped(app):
    with app.app_context():
        cid = make_challenge(renewals=1)
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        before = wait_for(c, cid, "running")["instance"]["seconds_left"]
        r = api(c, "post", "renew", {"challenge_id": cid}).get_json()
        assert r["instance"]["seconds_left"] > before + 20 * 60 - 60   # default extension: 20 min
        assert r["instance"]["renewals_left"] == 0
        assert api(c, "post", "renew", {"challenge_id": cid}).status_code == 409


def test_expired_machines_are_reaped(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        row = ProxmoxInstance.query.one()
        vmid = row.vmid
        row.expires_at = utcnow() - timedelta(minutes=1)
        db.session.commit()
        assert service.reap_once()["expired"] == 1
        assert ProxmoxInstance.query.one().status == "expired"
        assert get_client().get_guest(vmid) is None
        assert service.reap_once()["expired"] == 0  # idempotent


def test_failed_clone_is_cleaned_up_and_hides_details(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        get_client().fail_on = {"clone"}
        api(c, "post", "start", {"challenge_id": cid})
        res = wait_for(c, cid, "failed")["instance"]
        assert "mock failure" not in str(res)            # no internals to students
        assert "could not be started" in res["error"]
        row = ProxmoxInstance.query.one()
        assert "mock failure" in row.error and row.active_key is None
        get_client().fail_on = set()
        api(c, "post", "start", {"challenge_id": cid})   # can retry right away
        wait_for(c, cid, "running")


def test_missing_ip_fails_and_destroys(app):
    with app.app_context():
        os.environ["PROXMOX_PROVISION_TIMEOUT"] = "30"
        try:
            cid = make_challenge()
            register_user(app)
            c = login_as_user(app)
            get_client().no_ip = True
            # shorten the IP wait so the test is quick
            from CTFd.plugins.atlas import config
            orig = config.Settings.provision_timeout
            config.Settings.provision_timeout = property(lambda self: 1)
            try:
                api(c, "post", "start", {"challenge_id": cid})
                wait_for(c, cid, "failed", timeout=15)
            finally:
                config.Settings.provision_timeout = orig
            vmid = ProxmoxInstance.query.one().vmid
            assert get_client().get_guest(vmid) is None
        finally:
            os.environ.pop("PROXMOX_PROVISION_TIMEOUT", None)


def _foreign(client, vmid, name, pool="ctf-students", desc="someone else's VM", status="running"):
    client._guests[vmid] = {"type": "qemu", "node": "pve1", "vmid": vmid, "name": name, "template": 0,
                            "status": status, "pool": pool, "description": desc}


def test_clone_carries_a_unique_instance_id(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        row = ProxmoxInstance.query.one()
        assert row.marker and len(row.marker) == 32
        desc = get_client()._guests[row.vmid]["description"]
        assert "ctfd-instance: %s" % row.marker in desc


def test_destroy_exact_refuses_anything_that_is_not_exactly_ours(app):
    with app.app_context():
        client = get_client()
        marker = "a" * 32
        good_desc = service.description_for(marker, 1, 1)
        _foreign(client, 700, "ctfd-c1-a1-good", desc=good_desc)
        cases = [
            (9001, "ubuntu-web-template", marker),        # template
            (100, "someone-elses-vm", marker),            # other pool
            (700, "ctfd-c1-a1-other", marker),            # wrong name
            (700, "ctfd-c1-a1-good", "b" * 32),           # wrong instance id
            (700, "ctfd-c1-a1-good", None),               # no instance id recorded
        ]
        for vmid, name, m in cases:
            with pytest.raises(service.SafetyRefusal):
                service.destroy_exact(client, vmid, name, m)
        with pytest.raises(service.SafetyRefusal):
            service.destroy_exact(client, 700, "ctfd-c1-a1-good", marker, node="pve2")   # wrong node
        assert {100, 700, 9001} <= set(client._guests)
        # the exact match is deleted
        assert service.destroy_exact(client, 700, "ctfd-c1-a1-good", marker, node="pve1")
        assert 700 not in client._guests


def test_shared_pool_lookalike_is_never_touched(app):
    """A VM in the same pool, named like ours but not created by CTFd, survives everything."""
    with app.app_context():
        client = get_client()
        _foreign(client, 800, "ctfd-c1-a2-zzzz")                       # no CTFd instance id
        _foreign(client, 801, "ctfd-lab-gateway", desc="ctfd-instance: not-a-real-id")
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        assert service.find_orphans() == []                               # not even listed
        api(c, "post", "stop", {"challenge_id": cid})
        wait_for(c, cid, None)
        service.reap_once()
        assert 800 in client._guests and 801 in client._guests


def test_reused_vm_id_is_not_deleted_and_flagged(app):
    """Our VM was removed by hand and someone reused its ID (even its name) in the pool."""
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        row = ProxmoxInstance.query.one()
        client = get_client()
        del client._guests[row.vmid]
        _foreign(client, row.vmid, row.name)                               # same id, same name, no marker
        api(c, "post", "stop", {"challenge_id": cid})
        end = time.time() + 10
        while time.time() < end:
            db.session.expire_all()
            if ProxmoxInstance.query.one().status == "attention":
                break
            time.sleep(0.1)
        row = ProxmoxInstance.query.one()
        assert row.status == "attention" and "instance ID" in row.error
        assert row.vmid in client._guests                                  # untouched
        service.reap_once()
        assert row.vmid in client._guests                                  # reaper never retries it
        # the student is not stuck: they can start a new machine
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")


def test_renamed_machine_is_not_deleted(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        row = ProxmoxInstance.query.one()
        get_client()._guests[row.vmid]["name"] = "renamed-by-a-human"
        row.expires_at = utcnow() - timedelta(minutes=1)
        db.session.commit()
        service.reap_once()
        db.session.expire_all()
        assert ProxmoxInstance.query.one().status == "attention"
        assert row.vmid in get_client()._guests


def test_orphans_only_lists_and_deletes_ctfd_machines(app):
    with app.app_context():
        client = get_client()
        m = "c" * 32
        _foreign(client, 600, "ctfd-c9-a9-left", desc=service.description_for(m, 9, 9), status="stopped")
        _foreign(client, 601, "ctfd-c9-a9-human")                          # lookalike, no id
        found = service.find_orphans()
        assert [(o["vmid"], o["marker"]) for o in found] == [(600, m)]
        # a tampered selection cannot delete something else
        res = service.delete_orphans([{"vmid": 601, "name": "ctfd-c9-a9-human", "node": "pve1", "marker": m}])
        assert res[0]["deleted"] is False and 601 in client._guests
        res = service.delete_orphans(found)
        assert res[0]["deleted"] is True and 600 not in client._guests
        assert {100, 601, 9001, 9002} <= set(client._guests)


def test_deleting_a_challenge_destroys_its_machines(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        vmid = ProxmoxInstance.query.one().vmid
        admin = login_as_user(app, name="admin", password="password")
        r = admin.delete("/api/v1/challenges/%d" % cid, json="")
        assert r.status_code == 200
        assert get_client().get_guest(vmid) is None


def test_hidden_challenge_and_logged_out_access(app):
    with app.app_context():
        cid = make_challenge()
        ProxmoxChallenge.query.get(cid).state = "hidden"
        db.session.commit()
        register_user(app)
        c = login_as_user(app)
        assert api(c, "post", "start", {"challenge_id": cid}).status_code == 404
        anon = app.test_client()
        assert anon.get("/plugins/atlas/api/status/%d" % cid).status_code in (302, 403)


def test_teams_mode_shares_one_machine_per_team_and_requires_a_team():
    reset_mock()
    app = create_ctfd(enable_plugins=True, user_mode="teams")
    try:
        with app.app_context():
            cid = make_challenge()
            register_user(app, name="loner", email="l@e.com", password="pw123456")
            loner = login_as_user(app, name="loner", password="pw123456")
            r = api(loner, "post", "start", {"challenge_id": cid})
            assert r.status_code == 403 and "team" in r.get_json()["error"].lower()

            team = gen_team(app.db, name="T", email="t@e.com", member_count=2)
            from CTFd.models import Users
            m1, m2 = [u for u in Users.query.filter_by(team_id=team.id).all()][:2]
            c1 = login_as_user(app, name=m1.name, password="password")
            c2 = login_as_user(app, name=m2.name, password="password")
            api(c1, "post", "start", {"challenge_id": cid})
            wait_for(c1, cid, "running")
            # teammate sees the same machine and does not get a second one
            assert wait_for(c2, cid, "running")["instance"]["ip"]
            api(c2, "post", "start", {"challenge_id": cid})
            assert ProxmoxInstance.query.count() == 1
    finally:
        destroy_ctfd(app)
        reset_mock()


# ---------------------------------------------------------------------------
# Admin settings panel
# ---------------------------------------------------------------------------
SECRET = "0c5a1f7e-2b9d-4c3e-9a61-7d2f3b8e9c11"


def admin_api(app, method, path, body=None):
    admin = login_as_user(app, name="admin", password="password")
    fn = getattr(admin, method)
    # JSON body (even empty) so the test client sends the CSRF header, like the admin page does
    return fn("/plugins/atlas/admin/" + path, **({"json": body if body is not None else {}} if method != "get" else {}))


@pytest.fixture()
def panel_env(monkeypatch):
    """Let the panel own pool and prefix (the module pins them via env for other tests)."""
    monkeypatch.delenv("PROXMOX_POOL", raising=False)
    monkeypatch.delenv("PROXMOX_NAME_PREFIX", raising=False)
    monkeypatch.delenv("PROXMOX_MAX_ACTIVE_PER_ACCOUNT", raising=False)


def test_settings_saved_and_secret_never_leaves_the_server(app, panel_env):
    from CTFd.utils import get_config
    from CTFd.plugins.atlas import config as cfg
    with app.app_context():
        r = admin_api(app, "post", "settings", {
            "url": "https://pve.lab.local:8006/", "token_id": "ctfd@pve!students",
            "token_secret": SECRET, "pool": "ctf-students", "verify_tls": "true",
            "max_active_per_account": "3", "ip_allowlist": "10.50.0.0/24, 10.51.0.0/24"})
        assert r.status_code == 200, r.get_json()
        assert SECRET not in r.get_data(as_text=True)
        got = admin_api(app, "get", "settings")
        body = got.get_data(as_text=True)
        assert SECRET not in body
        s = got.get_json()["settings"]
        assert s["token_secret"]["is_set"] is True and "value" not in s["token_secret"]
        assert s["url"]["value"] == "https://pve.lab.local:8006"      # trailing slash removed
        assert s["pool"]["value"] == "ctf-students" and s["pool"]["source"] == "panel"
        assert s["max_active_per_account"]["value"] == 3
        stored = get_config("proxmox_token_secret")
        assert stored.startswith("fernet:") and SECRET not in stored  # encrypted at rest
        assert cfg.get("token_secret") == SECRET
        from CTFd.plugins.atlas.config import settings
        assert settings.ip_allowlist == ["10.50.0.0/24", "10.51.0.0/24"]


def test_blank_secret_keeps_it_and_clear_removes_it(app, panel_env):
    from CTFd.plugins.atlas import config as cfg
    with app.app_context():
        admin_api(app, "post", "settings", {"token_secret": SECRET, "pool": "ctf-students"})
        admin_api(app, "post", "settings", {"token_secret": "", "url": "https://pve2.lab:8006"})
        assert cfg.get("token_secret") == SECRET
        admin_api(app, "post", "settings", {"clear_token_secret": True})
        assert cfg.get("token_secret") is None


def test_environment_pins_a_field(app, monkeypatch):
    with app.app_context():
        monkeypatch.setenv("PROXMOX_POOL", "pinned-pool")
        admin_api(app, "post", "settings", {"pool": "something-else"})
        s = admin_api(app, "get", "settings").get_json()["settings"]
        assert s["pool"]["source"] == "env" and s["pool"]["value"] == "pinned-pool"


def test_settings_validation(app, panel_env):
    with app.app_context():
        r = admin_api(app, "post", "settings", {
            "url": "ftp://nope", "token_id": "no-realm", "ip_allowlist": "10.0.0.0/33",
            "pool": "bad pool!", "name_prefix": "UPPER", "vmid_min": "9000", "vmid_max": "8000",
            "max_active_per_account": "0"})
        assert r.status_code == 400
        errors = r.get_json()["errors"]
        for field in ("url", "token_id", "ip_allowlist", "pool", "name_prefix", "vmid_max",
                      "max_active_per_account"):
            assert field in errors, field
        # nothing was saved
        s = admin_api(app, "get", "settings").get_json()["settings"]
        assert s["url"]["value"] == "" and s["pool"]["value"] == ""


def test_pool_and_prefix_locked_while_machines_run(app, panel_env):
    with app.app_context():
        admin_api(app, "post", "settings", {"pool": "ctf-students", "name_prefix": "ctfd"})
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        r = admin_api(app, "post", "settings", {"pool": "lab-teaching"})
        assert r.status_code == 400 and "running" in r.get_json()["errors"]["pool"]
        r = admin_api(app, "post", "settings", {"name_prefix": "other"})
        assert r.status_code == 400
        # other settings can still change
        assert admin_api(app, "post", "settings", {"renew_minutes": "30"}).status_code == 200


def test_test_connection_lists_pools(app, panel_env):
    with app.app_context():
        r = admin_api(app, "post", "test-connection", {})
        data = r.get_json()
        assert r.status_code == 200 and data["pools"] == ["ctf-students", "lab-teaching", "production"]
        assert data["version"]
        bad = admin_api(app, "post", "test-connection", {"url": "not a url"})
        assert bad.status_code == 400 and "url" in bad.get_json()["errors"]


def test_students_cannot_read_or_change_settings(app):
    with app.app_context():
        register_user(app)
        c = login_as_user(app)
        for method, path, body in (("get", "settings", None), ("post", "settings", {"pool": "x"}),
                                   ("post", "test-connection", {})):
            fn = getattr(c, method)
            r = fn("/plugins/atlas/admin/" + path, **({"json": body} if body is not None else {}))
            assert r.status_code in (302, 403), (path, r.status_code)


# ---------------------------------------------------------------------------
# Only the starter (or an admin) can stop
# ---------------------------------------------------------------------------
def test_only_the_starter_or_an_admin_can_stop_a_team_machine():
    reset_mock()
    app = create_ctfd(enable_plugins=True, user_mode="teams")
    try:
        with app.app_context():
            cid = make_challenge()
            team = gen_team(app.db, name="T", email="t@e.com", member_count=2)
            from CTFd.models import Users
            starter, mate = [(u.id, u.name) for u in Users.query.filter_by(team_id=team.id).all()][:2]
            c_starter = login_as_user(app, name=starter[1], password="password")
            c_mate = login_as_user(app, name=mate[1], password="password")
            api(c_starter, "post", "start", {"challenge_id": cid})
            mine = wait_for(c_starter, cid, "running")["instance"]
            theirs = wait_for(c_mate, cid, "running")["instance"]
            assert mine["can_stop"] is True and mine["started_by_me"] is True
            assert theirs["can_stop"] is False and theirs["started_by"] == starter[1]

            r = api(c_mate, "post", "stop", {"challenge_id": cid})
            assert r.status_code == 403
            assert ProxmoxInstance.query.one().status == "running"
            # the teammate can still extend it
            assert api(c_mate, "post", "renew", {"challenge_id": cid}).status_code == 200

            # an admin can stop it from the console
            inst_id = ProxmoxInstance.query.one().id
            assert admin_api(app, "post", "instances/%d/stop" % inst_id).status_code == 200
            wait_for(c_starter, cid, None)

            # and the starter can stop their own machine
            api(c_starter, "post", "start", {"challenge_id": cid})
            wait_for(c_starter, cid, "running")
            assert api(c_starter, "post", "stop", {"challenge_id": cid}).status_code == 200
            wait_for(c_starter, cid, None)
    finally:
        destroy_ctfd(app)
        reset_mock()


# ---------------------------------------------------------------------------
# Admin monitor: list, edit, delete, forget
# ---------------------------------------------------------------------------
def _start_running(app, name="user", email="user@examplectf.com"):
    cid = make_challenge(renewals=2)
    register_user(app, name=name, email=email, password="password")
    c = login_as_user(app, name=name, password="password")
    api(c, "post", "start", {"challenge_id": cid})
    wait_for(c, cid, "running")
    return c, cid


def test_admin_list_shows_who_started_it_and_live_state(app):
    with app.app_context():
        c, cid = _start_running(app, name="alice", email="alice@e.com")
        data = admin_api(app, "get", "instances?scope=active").get_json()
        row = data["instances"][0]
        assert row["started_by"] == "alice" and row["challenge_name"] == "Box"
        assert row["vmid"] and row["name"].startswith("ctfd-") and row["live"] == "running"
        assert data["counts"]["running"] == 1
        assert admin_api(app, "get", "instances?scope=active&q=nobody").get_json()["instances"] == []
        assert len(admin_api(app, "get", "instances?scope=active&q=ALICE").get_json()["instances"]) == 1
        # drift is visible
        get_client()._guests[row["vmid"]]["name"] = "changed"
        assert admin_api(app, "get", "instances").get_json()["instances"][0]["live"].startswith("MISMATCH")


def test_admin_edit_time_left_and_extensions(app):
    with app.app_context():
        c, cid = _start_running(app)
        api(c, "post", "renew", {"challenge_id": cid})
        iid = ProxmoxInstance.query.one().id
        r = admin_api(app, "post", "instances/%d/edit" % iid, {"minutes_left": 5, "reset_extensions": True})
        assert r.status_code == 200
        inst = r.get_json()["instance"]
        assert 240 <= inst["seconds_left"] <= 300 and inst["renewals"] == 0
        for bad in ({"minutes_left": 0}, {"minutes_left": 99999}, {"minutes_left": "x"}, {}):
            assert admin_api(app, "post", "instances/%d/edit" % iid, bad).status_code == 400, bad


def test_admin_bulk_delete_and_forget(app):
    with app.app_context():
        c1, cid = _start_running(app, name="u1", email="u1@e.com")
        register_user(app, name="u2", email="u2@e.com", password="password")
        c2 = login_as_user(app, name="u2", password="password")
        api(c2, "post", "start", {"challenge_id": cid})
        wait_for(c2, cid, "running")
        ids = [i.id for i in ProxmoxInstance.query.all()]
        vmids = [i.vmid for i in ProxmoxInstance.query.all()]
        assert admin_api(app, "post", "instances/%d/forget" % ids[0]).status_code == 409   # running: refuse
        assert admin_api(app, "post", "instances/bulk-stop", {"ids": ids}).status_code == 200
        wait_for(c1, cid, None)
        wait_for(c2, cid, None)
        assert all(v not in get_client()._guests for v in vmids)
        # forget: only drops the record, Proxmox untouched
        api(c1, "post", "start", {"challenge_id": cid})
        wait_for(c1, cid, "running")
        row = ProxmoxInstance.query.filter_by(status="running").one()
        get_client()._guests[row.vmid]["name"] = "renamed"
        admin_api(app, "post", "instances/%d/stop" % row.id)
        end = time.time() + 10
        while time.time() < end:
            db.session.expire_all()
            if ProxmoxInstance.query.get(row.id).status == "attention":
                break
            time.sleep(0.1)
        assert ProxmoxInstance.query.get(row.id).status == "attention"
        assert admin_api(app, "post", "instances/%d/forget" % row.id).status_code == 200
        db.session.expire_all()
        assert ProxmoxInstance.query.get(row.id).status == "forgotten"
        assert row.vmid in get_client()._guests


def test_admin_monitor_is_admin_only(app):
    with app.app_context():
        register_user(app)
        c = login_as_user(app)
        for method, path in (("get", "instances"), ("post", "instances/1/stop"), ("post", "instances/1/edit"),
                             ("post", "instances/1/forget"), ("post", "instances/bulk-stop"),
                             ("post", "orphans/scan"), ("post", "orphans/delete")):
            fn = getattr(c, method)
            r = fn("/plugins/atlas/admin/" + path, **({"json": {}} if method == "post" else {}))
            assert r.status_code in (302, 403), (path, r.status_code)


def test_old_table_gets_the_new_column(app):
    from sqlalchemy import inspect, text
    from CTFd.plugins.atlas import _add_missing_columns
    with app.app_context():
        with db.engine.begin() as conn:
            conn.execute(text("DROP INDEX IF EXISTS ix_atlas_instances_marker"))
            conn.execute(text("ALTER TABLE atlas_instances DROP COLUMN marker"))
        assert "marker" not in {c["name"] for c in inspect(db.engine).get_columns("atlas_instances")}
        _add_missing_columns()
        assert "marker" in {c["name"] for c in inspect(db.engine).get_columns("atlas_instances")}


# ---------------------------------------------------------------------------
# Event log
# ---------------------------------------------------------------------------
from CTFd.plugins.atlas.models import ProxmoxEvent  # noqa: E402
from CTFd.plugins.atlas import events as ev_mod  # noqa: E402


def _events(**kw):
    db.session.expire_all()
    return ProxmoxEvent.query.filter_by(**kw).order_by(ProxmoxEvent.id).all()


def test_lifecycle_events_are_tagged(app):
    with app.app_context():
        c, cid = _start_running(app, name="alice", email="alice@e.com")
        api(c, "post", "renew", {"challenge_id": cid})
        api(c, "post", "stop", {"challenge_id": cid})
        wait_for(c, cid, None)
        inst = ProxmoxInstance.query.one()
        end = time.time() + 10
        while time.time() < end and not _events(action="deleted"):
            time.sleep(0.1)   # the delete runs in a background thread
        acts = [e.action for e in _events(instance_id=inst.id)]
        for a in ("start_requested", "cloned", "running", "extended", "stop_requested", "deleted"):
            assert a in acts, (a, acts)
        for e in _events(instance_id=inst.id):
            assert e.user_name == "alice" and e.challenge_name == "Box" and e.challenge_id == cid
        start = _events(action="start_requested")[0]
        assert start.actor_kind == "user" and start.actor_name == "alice" and start.actor_ip
        assert _events(action="running")[0].actor_kind == "system" and _events(action="running")[0].vmid == inst.vmid


def test_failed_start_logs_an_error_with_details(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        get_client().fail_on = {"clone"}
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "failed")
        e = _events(action="start_failed")[0]
        assert e.level == "error" and e.user_name == "user" and e.challenge_name == "Box"
        assert "mock failure" in e.detail and "nothing was created" in e.detail


def test_refused_delete_and_denied_stop_are_logged(app):
    reset_mock()
    app2 = create_ctfd(enable_plugins=True, user_mode="teams")
    try:
        with app2.app_context():
            cid = make_challenge()
            team = gen_team(app2.db, name="Red", email="r@e.com", member_count=2)
            from CTFd.models import Users
            (sid, sname), (mid, mname) = [(u.id, u.name) for u in Users.query.filter_by(team_id=team.id).all()][:2]
            starter = login_as_user(app2, name=sname, password="password")
            mate = login_as_user(app2, name=mname, password="password")
            api(starter, "post", "start", {"challenge_id": cid})
            wait_for(starter, cid, "running")
            api(mate, "post", "stop", {"challenge_id": cid})
            denied = _events(action="stop_denied")[0]
            assert denied.level == "warning" and denied.actor_name == mname and denied.user_name == sname
            assert denied.team_name == "Red"
            row = ProxmoxInstance.query.one()
            get_client()._guests[row.vmid]["name"] = "renamed"
            api(starter, "post", "stop", {"challenge_id": cid})
            end = time.time() + 10
            while time.time() < end and not _events(action="delete_refused"):
                time.sleep(0.1)
            ref = _events(action="delete_refused")[0]
            assert ref.level == "error" and "renamed" in ref.detail and ref.vmid == row.vmid
    finally:
        destroy_ctfd(app2)
        reset_mock()


def test_admin_actions_and_settings_are_logged_without_the_secret(app, panel_env):
    with app.app_context():
        admin_api(app, "post", "settings", {"pool": "ctf-students"})
        c, cid = _start_running(app)
        iid = ProxmoxInstance.query.one().id
        admin_api(app, "post", "instances/%d/edit" % iid, {"minutes_left": 9})
        e = _events(action="admin_edit")[0]
        assert e.actor_kind == "admin" and e.actor_name == "admin" and "9 min" in e.message and e.user_name == "user"
        admin_api(app, "post", "settings", {"token_secret": SECRET, "pool": "ctf-students", "renew_minutes": "45"})
        s = _events(action="settings_changed")[-1]
        assert "renew_minutes" in s.message and SECRET not in (s.message + (s.detail or ""))
        assert "token_secret=(changed)" in s.detail
        # anything that would echo the secret is scrubbed
        ev_mod.record("test", "oops " + SECRET, detail="also " + SECRET)
        t = _events(action="test")[0]
        assert SECRET not in t.message and SECRET not in t.detail and "***" in t.message


def test_event_api_filters_csv_and_access(app):
    with app.app_context():
        c, cid = _start_running(app)
        get_client().fail_on = {"clone"}
        register_user(app, name="bob", email="bob@e.com", password="password")
        b = login_as_user(app, name="bob", password="password")
        api(b, "post", "start", {"challenge_id": cid})
        wait_for(b, cid, "failed")
        allr = admin_api(app, "get", "events").get_json()
        assert allr["total"] >= 5 and allr["counts"]["error"] >= 1 and "start_failed" in allr["actions"]
        errs = admin_api(app, "get", "events?level=error").get_json()["events"]
        assert errs and all(e["level"] == "error" for e in errs) and errs[0]["user_name"] == "bob"
        iid = ProxmoxInstance.query.filter_by(user_id=2).first().id
        mine = admin_api(app, "get", "events?instance_id=%d" % iid).get_json()["events"]
        assert mine and all(e["instance_id"] == iid for e in mine)
        assert all(e["user_name"] == "bob" for e in admin_api(app, "get", "events?q=bob").get_json()["events"])
        ev_mod.record("test", "=HYPERLINK(\"http://evil\")")
        csv_text = admin_api(app, "get", "events.csv").get_data(as_text=True)
        assert csv_text.splitlines()[0].startswith("id,time,level,action,message")
        assert "'=HYPERLINK" in csv_text
        register_user(app, name="eve", email="eve@e.com", password="password")
        eve = login_as_user(app, name="eve", password="password")
        for path in ("events", "events.csv"):
            assert eve.get("/plugins/atlas/admin/" + path).status_code in (302, 403)


def test_old_events_are_pruned(app):
    with app.app_context():
        ev_mod.record("test", "old one")
        ev_mod.record("test", "new one")
        old = _events(action="test")[0]
        old.created_at = utcnow() - timedelta(days=100)
        db.session.commit()
        assert ev_mod.prune(90) == 1
        assert [e.message for e in _events(action="test")] == ["new one"]


# ---------------------------------------------------------------------------
# Web address (scheme + path) shown to students
# ---------------------------------------------------------------------------
def _running_url(app, **chal_kw):
    cid = make_challenge(**chal_kw)
    register_user(app)
    c = login_as_user(app)
    api(c, "post", "start", {"challenge_id": cid})
    return wait_for(c, cid, "running")["instance"]


def test_link_uses_scheme_path_and_hides_default_port(app):
    with app.app_context():
        inst = _running_url(app, service_scheme="http", service_path="/DVWA",
                            connection_hint="Open {url} (host {ip}, path {path})")
        ip = inst["ip"]
        assert inst["url"] == "http://%s:22/DVWA" % ip        # non-default port is kept in the link
        assert inst["hint"] == "Open %s (host %s, path /DVWA)" % (inst["url"], ip)


def test_link_variants(app):
    from CTFd.plugins.atlas import service as svc
    from CTFd.plugins.atlas.models import ProxmoxInstance as PI
    with app.app_context():
        inst = PI(status="running", ip="10.0.10.161", renewals=0, expires_at=utcnow())
        def url(scheme, port, path):
            ch = ProxmoxChallenge(service_scheme=scheme, service_port=port, service_path=path, max_renewals=0, connection_hint="")
            return svc.serialize(inst, ch)["url"]
        assert url("http", 80, "/DVWA") == "http://10.0.10.161/DVWA"
        assert url("http", 8080, "/DVWA") == "http://10.0.10.161:8080/DVWA"
        assert url("https", 443, "") == "https://10.0.10.161/"
        assert url("https", 8443, "/app/login.php?x=1") == "https://10.0.10.161:8443/app/login.php?x=1"
        assert url("", 80, "/DVWA") is None                    # no link type: IP:port only
        inst.status = "provisioning"
        assert url("http", 80, "/DVWA") is None                # nothing until it is running


def test_path_is_checked_and_normalised(app):
    with app.app_context():
        base = {"name": "Web", "category": "Labs", "description": "d", "value": 100, "state": "visible",
                "type": "atlas", "guest_type": "lxc", "template_vmid": 9002, "template_node": "pve1",
                "template_name": "t", "service_port": 80, "ttl_minutes": 60, "max_renewals": 1,
                "service_scheme": "http"}
        for bad in ("//evil.example/x", "javascript:alert(1)", "/a b", "/x\\y", "http://evil/"):
            r = admin_api_raw(app, "post", "/api/v1/challenges", dict(base, service_path=bad))
            assert r.status_code >= 400, (bad, r.status_code)
        assert admin_api_raw(app, "post", "/api/v1/challenges", dict(base, service_scheme="ftp")).status_code >= 400
        r = admin_api_raw(app, "post", "/api/v1/challenges", dict(base, service_path="DVWA"))
        assert r.status_code == 200, r.get_json()
        assert ProxmoxChallenge.query.get(r.get_json()["data"]["id"]).service_path == "/DVWA"


def admin_api_raw(app, method, path, body):
    admin = login_as_user(app, name="admin", password="password")
    return getattr(admin, method)(path, json=body)


def test_old_challenge_table_gets_link_columns(app):
    from sqlalchemy import inspect, text
    from CTFd.plugins.atlas import _add_missing_columns
    with app.app_context():
        with db.engine.begin() as conn:
            for col in ("service_scheme", "service_path"):
                conn.execute(text("ALTER TABLE atlas_challenge DROP COLUMN %s" % col))
        _add_missing_columns()
        cols = {c["name"] for c in inspect(db.engine).get_columns("atlas_challenge")}
        assert {"service_scheme", "service_path"} <= cols


def test_event_log_page_sizes(app):
    with app.app_context():
        for i in range(30):
            ev_mod.record("test", "event %d" % i)
        d = admin_api(app, "get", "events?action=test").get_json()
        assert d["per_page"] == 25 and len(d["events"]) == 25 and d["pages"] == 2
        d = admin_api(app, "get", "events?action=test&per_page=50").get_json()
        assert d["per_page"] == 50 and len(d["events"]) == 30 and d["pages"] == 1
        assert admin_api(app, "get", "events?per_page=9999").get_json()["per_page"] == 25


@pytest.mark.parametrize("old,tables", [
    ("proxmox", ("challenge", "instances", "events")),                         # deployed name
    ("labforge", ("challenge", "instances", "events", "questions", "answers")),  # dev-only name
])
def test_migration_from_an_old_plugin_name(app, old, tables):
    """A database from before a rename keeps its challenges, machines and events."""
    from sqlalchemy import inspect, text
    from CTFd.plugins.atlas import _migrate_from_old_name, _schema_lock
    with app.app_context():
        cid = make_challenge(name="Old box")
        ev_mod.record("test", "old event")
        # turn this database into an old-style one
        with db.engine.begin() as conn:
            for t in tables:
                conn.execute(text("ALTER TABLE atlas_%s RENAME TO %s_%s" % (t, old, t)))
            conn.execute(text("UPDATE challenges SET type = '%s' WHERE id = %d" % (old, cid)))
        db.session.remove()
        with _schema_lock():
            _migrate_from_old_name()
            db.create_all()
        insp = inspect(db.engine)
        for t in tables:
            assert insp.has_table("atlas_" + t) and not insp.has_table("%s_%s" % (old, t)), t
        db.session.expire_all()
        chal = ProxmoxChallenge.query.get(cid)
        assert chal is not None and chal.type == "atlas" and chal.name == "Old box"
        assert ProxmoxEvent.query.filter_by(message="old event").count() == 1
        _migrate_from_old_name()   # second run changes nothing
        assert ProxmoxChallenge.query.get(cid).type == "atlas"


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------
from CTFd.models import Awards, Solves  # noqa: E402
from CTFd.plugins.atlas.models import AtlasAnswer, AtlasQuestion  # noqa: E402

Q_CHOICE = {"kind": "choice", "prompt": "Which port does SSH use?", "options": ["21", "22", "80", "443"], "correct": [1], "points": 10}
Q_TEXT = {"kind": "text", "prompt": "What is the admin password?", "accepted": ["Sup3rSecret"], "points": 20}
Q_MULTI = {"kind": "multi", "prompt": "Which are web servers?", "options": ["nginx", "Apache", "MariaDB", "Redis"], "correct": [0, 1], "points": 15}


def _setup_questions(app):
    cid = make_challenge(name="Box")
    gen_flag(app.db, challenge_id=cid, content="flag{final}")
    ids = []
    for q in (Q_CHOICE, Q_TEXT, Q_MULTI):
        r = admin_api(app, "post", "questions/%d" % cid, q)
        assert r.status_code == 200, r.get_json()
        ids.append(r.get_json()["question"]["id"])
    return cid, ids


def qapi(client, qid, answer):
    return client.post("/plugins/atlas/api/questions/%d/answer" % qid, json={"answer": answer})


def test_admin_question_validation(app):
    with app.app_context():
        cid = make_challenge()
        bad = [
            {"kind": "poll", "prompt": "x", "points": 1},
            {"kind": "choice", "prompt": "", "options": ["a", "b"], "correct": [0]},
            {"kind": "choice", "prompt": "x", "options": ["a"], "correct": [0]},
            {"kind": "choice", "prompt": "x", "options": ["a", "b"], "correct": [0, 1]},
            {"kind": "choice", "prompt": "x", "options": ["a", "b"], "correct": [5]},
            {"kind": "multi", "prompt": "x", "options": ["a", "A"], "correct": [0]},
            {"kind": "multi", "prompt": "x", "options": ["a", "b"], "correct": []},
            {"kind": "text", "prompt": "x", "accepted": ["  "]},
            {"kind": "text", "prompt": "x", "accepted": ["ok"], "points": -1},
        ]
        for b in bad:
            assert admin_api(app, "post", "questions/%d" % cid, b).status_code == 400, b
        assert AtlasQuestion.query.count() == 0


def test_students_never_see_answers(app):
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app)
        c = login_as_user(app)
        r = c.get("/plugins/atlas/api/questions/%d" % cid)
        body = r.get_data(as_text=True); data = r.get_json()
        assert [q["kind"] for q in data["questions"]] == ["choice", "text", "multi"]
        assert data["available"] == 45 and data["earned"] == 0
        assert "Sup3rSecret" not in body and '"correct"' not in body and '"accepted"' not in body
        assert data["questions"][0]["options"] == ["21", "22", "80", "443"]


def test_answering_gives_points_once_and_allows_unlimited_attempts(app):
    with app.app_context():
        cid, (qc, qt, qm) = _setup_questions(app)
        register_user(app)
        c = login_as_user(app)
        for _ in range(5):                                    # unlimited wrong attempts, no penalty
            assert qapi(c, qc, 0).get_json()["correct"] is False
        assert Awards.query.count() == 0
        r = qapi(c, qc, 1).get_json()
        assert r["correct"] and not r["already"] and r["points"] == 10
        assert qapi(c, qc, 1).get_json() == {"correct": True, "already": True, "points": 0, "success": True}
        award = Awards.query.one()
        assert award.value == 10 and award.category == "Labs" and award.name.startswith("Q1 · Box")
        assert AtlasAnswer.query.filter_by(question_id=qc).count() == 6   # 5 wrong + 1 right recorded
        # text: case-insensitive by default
        assert qapi(c, qt, "  sup3rsecret ").get_json()["correct"] is True
        # multi: exact set only
        assert qapi(c, qm, [0]).get_json()["correct"] is False
        assert qapi(c, qm, [0, 1, 2]).get_json()["correct"] is False
        assert qapi(c, qm, [1, 0]).get_json()["correct"] is True
        data = c.get("/plugins/atlas/api/questions/%d" % cid).get_json()
        assert data["earned"] == 45 and all(q["solved"] for q in data["questions"])
        # questions alone do not complete the challenge
        assert Solves.query.count() == 0
        r = c.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        assert (r.get_json() or {}).get("data", {}).get("status") == "correct", (r.status_code, r.get_data(as_text=True)[:300]) and Solves.query.count() == 1
        # score = question points + challenge value
        from CTFd.models import Users
        assert Users.query.filter_by(name="user").first().score == 45 + 100


def test_case_sensitive_text_and_bad_input(app):
    with app.app_context():
        cid = make_challenge()
        qid = admin_api(app, "post", "questions/%d" % cid, dict(Q_TEXT, case_sensitive=True)).get_json()["question"]["id"]
        qc = admin_api(app, "post", "questions/%d" % cid, Q_CHOICE).get_json()["question"]["id"]
        register_user(app)
        c = login_as_user(app)
        assert qapi(c, qid, "").status_code == 400                       # empty answer: rejected, not counted
        assert qapi(c, qid, "sup3rsecret").get_json()["correct"] is False
        assert qapi(c, qid, "Sup3rSecret").get_json()["correct"] is True
        assert qapi(c, qc, 9).status_code == 400 and qapi(c, qc, "x").status_code == 400


def test_teams_share_question_points():
    reset_mock()
    app2 = create_ctfd(enable_plugins=True, user_mode="teams")
    try:
        with app2.app_context():
            cid, (qc, qt, qm) = _setup_questions(app2)
            team = gen_team(app2.db, name="Blue", email="b@e.com", member_count=2)
            from CTFd.models import Users
            a, b = [u.name for u in Users.query.filter_by(team_id=team.id).all()][:2]
            ca = login_as_user(app2, name=a, password="password"); cb = login_as_user(app2, name=b, password="password")
            assert qapi(ca, qc, 1).get_json()["points"] == 10
            assert qapi(cb, qc, 1).get_json()["already"] is True            # teammate: no second award
            assert Awards.query.count() == 1 and Awards.query.one().team_id == team.id
            assert cb.get("/plugins/atlas/api/questions/%d" % cid).get_json()["questions"][0]["solved"]
    finally:
        destroy_ctfd(app2)
        reset_mock()


def test_deleting_question_or_challenge_removes_points(app):
    with app.app_context():
        cid, (qc, qt, qm) = _setup_questions(app)
        register_user(app)
        c = login_as_user(app)
        qapi(c, qc, 1); qapi(c, qt, "Sup3rSecret")
        assert Awards.query.count() == 2
        assert admin_api(app, "post", "questions/q/%d/delete" % qc).get_json()["removed_awards"] == 1
        assert Awards.query.count() == 1 and AtlasQuestion.query.count() == 2
        admin_api(app, "delete", None) if False else None
        admin = login_as_user(app, name="admin", password="password")
        assert admin.delete("/api/v1/challenges/%d" % cid, json="").status_code == 200
        assert Awards.query.count() == 0 and AtlasQuestion.query.count() == 0 and AtlasAnswer.query.count() == 0


def test_question_access_and_order(app):
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app)
        c = login_as_user(app)
        for path, method, body in (("/plugins/atlas/admin/questions/%d" % cid, "get", None),
                                   ("/plugins/atlas/admin/questions/%d" % cid, "post", Q_TEXT),
                                   ("/plugins/atlas/admin/questions/q/%d/delete" % ids[0], "post", {})):
            r = getattr(c, method)(path, **({"json": body} if method == "post" else {}))
            assert r.status_code in (302, 403), path
        ProxmoxChallenge.query.get(cid).state = "hidden"; db.session.commit()
        assert c.get("/plugins/atlas/api/questions/%d" % cid).status_code == 404
        assert qapi(c, ids[0], 1).status_code == 404
        ProxmoxChallenge.query.get(cid).state = "visible"; db.session.commit()
        assert admin_api(app, "post", "questions/%d/order" % cid, {"ids": [ids[2], ids[0], ids[1]]}).status_code == 200
        assert [q["id"] for q in c.get("/plugins/atlas/api/questions/%d" % cid).get_json()["questions"]] == [ids[2], ids[0], ids[1]]
        assert admin_api(app, "post", "questions/%d/order" % cid, {"ids": [ids[0]]}).status_code == 400


def test_hint_unlocks_are_logged(app):
    from CTFd.models import Hints, Users
    with app.app_context():
        cid = make_challenge(name="Box")
        h = Hints(challenge_id=cid, content="look at port 22", cost=5); db.session.add(h); db.session.commit()
        hid = h.id
        register_user(app)
        uid = Users.query.filter_by(name="user").first().id
        db.session.add(Awards(user_id=uid, name="seed", value=50)); db.session.commit()
        c = login_as_user(app)
        r = c.post("/api/v1/unlocks", json={"target": hid, "type": "hints"})
        assert r.status_code == 200, r.get_data(as_text=True)
        e = _events(action="hint_unlocked")[0]
        assert e.challenge_name == "Box" and e.user_name == "user" and "-5 points" in e.message
        assert Awards.query.filter(Awards.value == -5).count() == 1     # CTFd's own deduction
        hint_award = Awards.query.filter(Awards.value == -5).first()
        assert hint_award.name == "Hint 1 · Box"
        assert hint_award.category == ProxmoxChallenge.query.get(cid).category


# ---------------------------------------------------------------------------
# Defaults and the waiting period after a machine ends
# ---------------------------------------------------------------------------
def test_defaults_are_20_minute_extensions_twice_and_30_minute_wait(app):
    from CTFd.plugins.atlas.config import settings
    with app.app_context():
        assert settings.renew_minutes == 20 and settings.cooldown_minutes == 30
        chal = ProxmoxChallenge(name="D", category="c", description="d", value=1, type="atlas",
                                guest_type="lxc", template_vmid=9002)
        db.session.add(chal); db.session.commit()
        assert chal.max_renewals == 2


def _run_and_stop(c, cid):
    api(c, "post", "start", {"challenge_id": cid})
    wait_for(c, cid, "running")
    assert api(c, "post", "stop", {"challenge_id": cid}).status_code == 200
    wait_for(c, cid, None)


def test_student_stop_starts_the_waiting_period_and_admin_can_lift_it(app):
    with app.app_context():
        cid = make_challenge()
        other = make_challenge(name="Other")
        register_user(app)
        c = login_as_user(app)
        _run_and_stop(c, cid)
        st = c.get("/plugins/atlas/api/status/%d" % cid).get_json()
        assert 29 * 60 < st["cooldown_seconds"] <= 30 * 60 and st["instance"] is None
        r = api(c, "post", "start", {"challenge_id": cid})
        assert r.status_code == 429 and r.get_json()["cooldown_seconds"] > 0
        assert "30 minutes" in r.get_json()["error"]
        assert _events(action="start_refused")[0].message.startswith("Start refused: waiting period")
        # only this challenge waits
        assert api(c, "post", "start", {"challenge_id": other}).status_code == 200
        # admin override
        inst_id = ProxmoxInstance.query.filter_by(challenge_id=cid).one().id
        rows = admin_api(app, "get", "instances").get_json()
        assert rows["counts"]["cooldown"] == 1
        assert any(i["id"] == inst_id and i["cooldown_seconds"] > 0 for i in rows["instances"])
        assert admin_api(app, "post", "instances/%d/clear-cooldown" % inst_id).status_code == 200
        assert _events(action="cooldown_cleared")
        assert c.get("/plugins/atlas/api/status/%d" % cid).get_json()["cooldown_seconds"] == 0
        assert api(c, "post", "start", {"challenge_id": cid}).status_code == 200


def test_expiry_starts_the_waiting_period(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        row = ProxmoxInstance.query.one()
        row.expires_at = utcnow() - timedelta(minutes=1); db.session.commit()
        service.reap_once()
        assert api(c, "post", "start", {"challenge_id": cid}).status_code == 429
        # once the time has passed, starting works again
        ProxmoxInstance.query.update({"cooldown_until": utcnow() - timedelta(seconds=1)}); db.session.commit()
        assert api(c, "post", "start", {"challenge_id": cid}).status_code == 200


def test_no_wait_after_admin_delete_failure_or_when_turned_off(app):
    from CTFd.utils import set_config
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        inst_id = ProxmoxInstance.query.one().id
        admin_api(app, "post", "instances/%d/stop" % inst_id)
        wait_for(c, cid, None)
        assert c.get("/plugins/atlas/api/status/%d" % cid).get_json()["cooldown_seconds"] == 0
        set_config("proxmox_cooldown_minutes", "0")
        _run_and_stop(c, cid)
        assert api(c, "post", "start", {"challenge_id": cid}).status_code == 200


def test_admins_never_wait(app):
    with app.app_context():
        cid = make_challenge()
        admin = login_as_user(app, name="admin", password="password")
        _run_and_stop(admin, cid)
        assert admin.get("/plugins/atlas/api/status/%d" % cid).get_json()["cooldown_seconds"] == 0
        assert api(admin, "post", "start", {"challenge_id": cid}).status_code == 200


def test_boot_seconds_reported_while_starting(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        from CTFd.models import Users
        uid = Users.query.filter_by(name="user").first().id
        inst = ProxmoxInstance(account_id=uid, user_id=uid, challenge_id=cid, guest_type="qemu",
                               status="provisioning", created_at=utcnow() - timedelta(seconds=42))
        db.session.add(inst); db.session.commit()
        data = service.serialize(inst, ProxmoxChallenge.query.get(cid))
        assert 41 <= data["boot_seconds"] <= 45


def test_players_see_flag_plus_question_points_but_scoring_is_unchanged(app):
    with app.app_context():
        from CTFd.utils import set_config
        set_config("ctf_theme", "sambisa")
        cid, _ids = _setup_questions(app)
        plain = make_challenge(name="No questions")
        total_q = sum(q.points for q in AtlasQuestion.query.filter_by(challenge_id=cid))
        assert total_q > 0
        register_user(app)
        c = login_as_user(app)
        listing = {x["id"]: x["value"] for x in c.get("/api/v1/challenges").get_json()["data"]}
        assert listing[cid] == 100 + total_q and listing[plain] == 100
        one = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]
        assert one["value"] == 100 + total_q
        assert ">%d<" % (100 + total_q) in one["view"]          # header badge in the challenge view
        # stored value and admin views are untouched
        assert ProxmoxChallenge.query.get(cid).value == 100
        admin = login_as_user(app, name="admin", password="password")
        assert {x["id"]: x["value"] for x in admin.get("/api/v1/challenges?view=admin").get_json()["data"]}[cid] == 100
        r = admin.get("/api/v1/challenges/%d" % cid, headers={"Referer": "http://localhost/admin/challenges/%d" % cid})
        assert r.get_json()["data"]["value"] == 100


def test_question_progress_is_tracked_per_player(app):
    from CTFd.models import Users
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        alice = login_as_user(app, name="alice", password="pw123456")
        bob = login_as_user(app, name="bob", password="pw123456")
        pts = {q.id: q.points for q in AtlasQuestion.query.all()}
        right = {ids[0]: 1, ids[1]: "Sup3rSecret"}
        for qid, ans in right.items():
            assert qapi(alice, qid, ans).get_json()["correct"]
        assert qapi(bob, ids[1], "Sup3rSecret").get_json()["correct"]
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        r = bob.get("/plugins/atlas/api/progress/%d" % cid).get_json()
        by = {x["name"]: x for x in r["rows"]}
        total = 100 + sum(pts.values())
        assert r["total"] == total and r["questions"] == 3
        assert by["alice"]["answered"] == 2 and by["alice"]["flag"] and by["alice"]["earned"] == 100 + pts[ids[0]] + pts[ids[1]]
        assert by["bob"]["answered"] == 1 and not by["bob"]["flag"] and r["me"]["name"] == "bob" and by["bob"]["me"]
        # the challenge list carries each player's own progress
        item = [x for x in bob.get("/api/v1/challenges").get_json()["data"] if x["id"] == cid][0]
        assert item["atlas_progress"]["answered"] == 1 and item["atlas_progress"]["earned"] == pts[ids[1]]
        assert item["atlas_progress"]["total"] == total and item["atlas_progress"]["flag"] is False
        # admin table and CSV
        rows = admin_api(app, "get", "progress?challenge_id=%d" % cid).get_json()["rows"]
        assert {x["name"] for x in rows} == {"alice", "bob"}
        csv = login_as_user(app, name="admin", password="password").get("/plugins/atlas/admin/progress.csv").get_data(as_text=True)
        assert "alice" in csv and "bob" in csv
        # hidden accounts are left out for players
        Users.query.filter_by(name="alice").first().hidden = True; db.session.commit()
        assert {x["name"] for x in bob.get("/plugins/atlas/api/progress/%d" % cid).get_json()["rows"]} == {"bob"}


def test_hints_can_belong_to_a_question(app):
    from CTFd.models import Hints
    from CTFd.utils import set_config
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        cid, ids = _setup_questions(app)
        h1 = Hints(challenge_id=cid, content="general", cost=0); h2 = Hints(challenge_id=cid, content="look at /var/www", cost=5)
        db.session.add_all([h1, h2]); db.session.commit()
        h1id, h2id = h1.id, h2.id
        other = make_challenge(name="Other")
        h3 = Hints(challenge_id=other, content="x", cost=1); db.session.add(h3); db.session.commit(); h3id = h3.id
        adm = login_as_user(app, name="admin", password="password")

        def admin_api(_app, method, path, body=None):
            fn = getattr(adm, method)
            return fn("/plugins/atlas/admin/" + path, **({"json": body if body is not None else {}} if method != "get" else {}))
        # a hint from another challenge is refused, and nothing is changed
        assert admin_api(app, "post", "questions/q/%d" % ids[1], dict(Q_TEXT, hint_ids=[h3id])).status_code == 400
        assert admin_api(app, "post", "questions/q/%d" % ids[1], dict(Q_TEXT, hint_ids=[h2id])).status_code == 200
        data = admin_api(app, "get", "questions/%d" % cid).get_json()
        assert [h["number"] for h in data["hints"]] == [1, 2]
        assert data["questions"][1]["hint_ids"] == [h2id] and data["questions"][0]["hint_ids"] == []
        register_user(app)
        c = login_as_user(app)
        qs = c.get("/plugins/atlas/api/questions/%d" % cid).get_json()["questions"]
        assert qs[1]["hints"] == [{"id": h2id, "number": 2, "cost": 5, "available": False}] and qs[0]["hints"] == []
        view = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]
        assert "showHint(%d" % h1id in view and "showHint(%d," % h2id not in view.split('class="lf-desc"')[0]
        from CTFd.models import Users
        db.session.add(Awards(user_id=Users.query.filter_by(name="user").first().id, name="seed", value=50)); db.session.commit()
        assert c.post("/api/v1/unlocks", json={"target": h2id, "type": "hints"}).status_code == 200
        qs = c.get("/plugins/atlas/api/questions/%d" % cid).get_json()["questions"]
        assert qs[1]["hints"][0]["available"] is True
        # moving the hint to another question, then deleting that question, frees it again
        assert admin_api(app, "post", "questions/q/%d" % ids[0], dict(Q_CHOICE, hint_ids=[h2id])).status_code == 200
        data = admin_api(app, "get", "questions/%d" % cid).get_json()["questions"]
        assert data[0]["hint_ids"] == [h2id] and data[1]["hint_ids"] == []
        admin_api(app, "post", "questions/q/%d/delete" % ids[0])
        assert all(q["hint_ids"] == [] for q in admin_api(app, "get", "questions/%d" % cid).get_json()["questions"])


def test_private_scores_and_no_hypervisor_details_for_players(app):
    from CTFd.utils import set_config
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        set_config("score_visibility", "private"); set_config("account_visibility", "private")
        cid = make_challenge(name="Box")
        register_user(app)
        anon = app.test_client()
        for path in ("/scoreboard", "/users/2", "/api/v1/scoreboard", "/api/v1/scoreboard/top/10"):
            assert anon.get(path).status_code in (302, 403), path
        c = login_as_user(app)
        assert c.get("/scoreboard").status_code == 200
        assert c.get("/api/v1/scoreboard/top/10").status_code == 200
        # nothing a player receives names the hypervisor, its templates or nodes
        chal = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]
        for key in ("template_vmid", "template_node", "template_name", "guest_type"):
            assert key not in chal, key
        api(c, "post", "start", {"challenge_id": cid})
        inst = wait_for(c, cid, "running")["instance"]
        assert "guest_type" not in inst and "vmid" not in inst and "node" not in inst
        blobs = [chal["view"].lower(), str(inst).lower(),
                 c.get("/plugins/atlas/assets/instance.js").get_data(as_text=True).lower(),
                 c.get("/challenges").get_data(as_text=True).lower()]
        for b in blobs:
            assert "proxmox" not in b and "pve" not in b and "qemu" not in b


def test_hypervisor_env_names_and_admin_brand(app, monkeypatch):
    from CTFd.plugins.atlas import config as cfg
    from CTFd.utils import set_config
    with app.app_context():
        monkeypatch.setenv("HYPERVISOR_NAME_PREFIX", "lab")
        assert cfg.settings.name_prefix == "lab" and cfg.source("name_prefix") == "env"
        monkeypatch.delenv("HYPERVISOR_NAME_PREFIX")
        monkeypatch.setenv("PROXMOX_NAME_PREFIX", "old")          # older name still works
        assert cfg.settings.name_prefix == "old"
        assert cfg.env_name("pool") == "HYPERVISOR_POOL"
        set_config("ctf_name", "Shef Labs CTF")
        admin = login_as_user(app, name="admin", password="password")
        js = admin.get("/plugins/atlas/admin/brand.js").get_data(as_text=True)
        assert '"Shef Labs CTF Admin"' in js
        assert "/plugins/atlas/admin/brand.js" in admin.get("/admin/statistics").get_data(as_text=True)
        register_user(app)
        assert login_as_user(app).get("/plugins/atlas/admin/brand.js").status_code in (302, 403)


def _visible(html):
    import re
    html = re.sub(r"<(script|style|textarea|pre|code)\b[\s\S]*?</\1\s*>", " ", html, flags=re.I)
    attrs = " ".join(re.findall(r'(?:title|placeholder|alt|aria-label)="([^"]*)"', html))
    return re.sub(r"<[^>]+>", " ", html) + " " + attrs


def test_pages_never_name_the_platform(app):
    import re
    from CTFd.plugins.atlas.branding import rebrand
    from CTFd.utils import set_config
    assert rebrand('<p>Powered by CTFd</p><!-- CTFd --><script>window.CTFd.x()</script>'
                   '<textarea>CTFd</textarea><a href="https://ctfd.io">x</a>') == \
        '<p>Powered by ShefLabs CTF</p><script>window.CTFd.x()</script><textarea>CTFd</textarea><a href="/">x</a>'
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        set_config("ctf_name", "Shef Labs CTF")
        register_user(app)
        anon = app.test_client()
        user = login_as_user(app)
        admin = login_as_user(app, name="admin", password="password")
        pages = [(anon, "/"), (anon, "/login"), (anon, "/register"), (user, "/challenges"), (user, "/scoreboard"),
                 (user, "/user"), (admin, "/admin/statistics"), (admin, "/admin/config"), (admin, "/admin/challenges"),
                 (admin, "/plugins/atlas/admin")]
        for client, path in pages:
            html = client.get(path, follow_redirects=True).get_data(as_text=True)
            text = _visible(html)
            assert "CTFd" not in text, (path, text[text.find("CTFd") - 80:text.find("CTFd") + 40])
            assert "ctfd.io" not in text.lower() and not re.search(r'href="https?://[^"]*ctfd\.io', html), path
            assert "Version 3." not in text, path
        footer = admin.get("/admin/statistics").get_data(as_text=True)
        assert "Powered by ShefLabs CTF" in footer
        # an admin's saved text is never rewritten inside form fields
        set_config("ctf_description", "Built on CTFd")
        assert "Built on CTFd" in admin.get("/admin/config").get_data(as_text=True)


def test_connection_panel_vpn_file_and_identity(app):
    import io
    from CTFd.utils import set_config
    from CTFd.models import Tags
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        set_config("theme_settings", '{"tag_difficulty_1": "EASY", "tag_difficulty_3": "HARD"}')
        cid = make_challenge(name="Web Box", os_label="Ubuntu Linux 22.04")
        db.session.add(Tags(challenge_id=cid, value="EASY")); db.session.commit()
        register_user(app)
        c = login_as_user(app)
        adm = login_as_user(app, name="admin", password="password")
        with adm.session_transaction() as sess:
            N = sess["nonce"]
        assert c.get("/plugins/atlas/api/vpn").status_code == 404
        # players cannot upload; bad files are refused
        with c.session_transaction() as sess:
            PN = sess["nonce"]
        assert c.post("/plugins/atlas/admin/vpn", data={"file": (io.BytesIO(b"x"), "a.ovpn"), "nonce": PN},
                      content_type="multipart/form-data").status_code in (302, 403)
        r = adm.post("/plugins/atlas/admin/vpn", data={"file": (io.BytesIO(b"x"), "evil.exe"), "nonce": N}, content_type="multipart/form-data")
        assert r.status_code == 400
        r = adm.post("/plugins/atlas/admin/vpn", data={"file": (io.BytesIO(b"x" * (300 * 1024)), "big.ovpn"), "nonce": N}, content_type="multipart/form-data")
        assert r.status_code == 400
        body = b"client\nremote vpn.lab.example 1194\n"
        r = adm.post("/plugins/atlas/admin/vpn", data={"file": (io.BytesIO(body), "../../lab vpn.ovpn"), "nonce": N}, content_type="multipart/form-data")
        assert r.status_code == 200 and r.get_json()["vpn"]["name"] == "lab vpn.ovpn"
        d = c.get("/plugins/atlas/api/vpn")
        assert d.status_code == 200 and d.data == body and "lab vpn.ovpn" in d.headers["Content-Disposition"]
        assert app.test_client().get("/plugins/atlas/api/vpn").status_code in (302, 403)
        assert _events(action="vpn_downloaded")
        view = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]
        for text in ("Target IP Address", "How to connect", "VPN config", "SLCA Connect", "practice.sheflabs.com",
                     "> Ubuntu Linux 22.04</span>", "lab-level-1", "Web Box", "lab-art-default"):
            assert text in view, text
        for text in ("container", "virtual machine", "lab-ident-label"):
            assert text not in view, text
        # the admin can hide the attack box and remove the file
        set_config("proxmox_connect_box_url", "none")
        assert adm.post("/plugins/atlas/admin/vpn/delete", json={}).status_code == 200
        view = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]
        assert "How to connect" not in view and c.get("/plugins/atlas/api/vpn").status_code == 404


def test_platform_release_date_and_identity_line(app):
    from CTFd.utils import set_config
    from CTFd.models import Tags
    from CTFd.plugins.atlas.models import ProxmoxChallenge
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        set_config("theme_settings", '{"tag_difficulty_1": "EASY"}')
        register_user(app)
        c = login_as_user(app)
        adm = login_as_user(app, name="admin", password="password")
        base = {"name": "SOC Box", "category": "Blue Team", "description": "d", "value": 100, "state": "visible",
                "type": "atlas", "guest_type": "qemu", "template_node": "pve1", "template_vmid": 9100,
                "service_port": 443, "service_label": "HTTPS", "ttl_minutes": 60, "max_renewals": 1}
        # a bad date or a platform with markup is refused
        assert adm.post("/api/v1/challenges", json=dict(base, release_date="05/12/2026")).status_code >= 400
        assert adm.post("/api/v1/challenges", json=dict(base, platform='Splunk <b>')).status_code >= 400
        r = adm.post("/api/v1/challenges", json=dict(base, platform=" Splunk SIEM 9.2 , Suricata IDS,, Ubuntu 22.04 ",
                                                     release_date="2026-12-05"))
        assert r.status_code == 200, r.get_data(as_text=True)[:300]
        cid = r.get_json()["data"]["id"]
        chal = ProxmoxChallenge.query.filter_by(id=cid).first()
        assert chal.platform == "Splunk SIEM 9.2, Suricata IDS, Ubuntu 22.04"
        assert chal.os_label == "Splunk SIEM 9.2" and chal.release_date == "2026-12-05"
        for t in ("EASY", "forensics", "log-analysis"):
            db.session.add(Tags(challenge_id=cid, value=t))
        db.session.commit()
        view = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]
        for text in ("> Splunk SIEM 9.2</span>", "> Suricata IDS</span>", "> Ubuntu 22.04</span>",
                     "Blue Team", "#forensics", "#log-analysis", 'datetime="2026-12-05"', "5 Dec 2026", "lab-level-1"):
            assert text in view, text
        assert "#EASY" not in view and "lab-ident-label" not in view and ">Challenge<" not in view
        # header tags move beside the system type, so the theme hides its own copy for lab challenges
        assert adm.patch("/api/v1/challenges/%d" % cid, json={"platform": "", "release_date": ""}).status_code == 200
        chal = ProxmoxChallenge.query.filter_by(id=cid).first()
        assert chal.platform == "" and chal.release_date == ""
        view = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]
        assert "Released" not in view


def test_final_flag_works_before_any_question(app):
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app)
        c = login_as_user(app)
        r = c.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        assert (r.get_json() or {}).get("data", {}).get("status") == "correct", (r.status_code, r.get_data(as_text=True)[:300])
        # and the questions can still be answered afterwards, in any order
        assert qapi(c, ids[2], [0, 1]).get_json()["correct"]
        assert qapi(c, ids[0], 1).get_json()["correct"]


def test_challenge_art_and_tabbed_editor(app):
    import io
    from CTFd.utils import set_config
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        cid = make_challenge(name="Win Box", os_label="Windows Server 2019")
        register_user(app)
        c = login_as_user(app)
        adm = login_as_user(app, name="admin", password="password")
        with adm.session_transaction() as sess:
            N = sess["nonce"]
        assert c.get("/plugins/atlas/api/art/%d" % cid).status_code == 404
        bad = adm.post("/plugins/atlas/admin/art/%d" % cid, data={"file": (io.BytesIO(b"<svg onload=alert(1)>"), "x.svg"), "nonce": N},
                       content_type="multipart/form-data")
        assert bad.status_code == 400
        ok = adm.post("/plugins/atlas/admin/art/%d" % cid, data={"file": (io.BytesIO(png), "a.png"), "nonce": N},
                      content_type="multipart/form-data")
        assert ok.status_code == 200
        r = c.get("/plugins/atlas/api/art/%d" % cid)
        assert r.status_code == 200 and r.mimetype == "image/png" and r.data == png
        assert app.test_client().get("/plugins/atlas/api/art/%d" % cid).status_code in (302, 403)
        view = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]
        assert "/plugins/atlas/api/art/%d?v=" % cid in view and "> Windows Server 2019</span>" in view
        page = adm.get("/admin/challenges/%d" % cid).get_data(as_text=True)
        for pane in ("basics", "description", "machine", "access", "questions", "art"):
            assert 'data-lab-pane="%s"' % pane in page, pane
        assert page.count("<form") >= 1 and 'name="platform"' in page and 'value="Windows Server 2019"' in page and 'name="release_date"' in page
        assert adm.post("/plugins/atlas/admin/art/%d/delete" % cid, json={}).status_code == 200
        assert c.get("/plugins/atlas/api/art/%d" % cid).status_code == 404


def test_rankings_views_and_insights(app):
    from CTFd.models import Users, Fails
    from CTFd.utils import set_config
    with app.app_context():
        cid, ids = _setup_questions(app)
        from tests.helpers import gen_challenge
        gen_challenge(app.db, name="Crypto 1", category="Crypto", value=50)
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        a = Users.query.filter_by(name="alice").first(); a.country = "NG"; a.affiliation = "Uni Lagos"
        b = Users.query.filter_by(name="bob").first(); b.country = "GB"; b.affiliation = "uni lagos "
        db.session.commit()
        alice_id = a.id
        alice = login_as_user(app, name="alice", password="pw123456")
        bob = login_as_user(app, name="bob", password="pw123456")
        alice.get("/api/v1/challenges/%d" % cid)                        # opening is tracked
        qapi(alice, ids[0], 0)                                           # one wrong answer
        qapi(alice, ids[0], 1); qapi(alice, ids[1], "Sup3rSecret")
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "nope"})
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        qapi(bob, ids[1], "Sup3rSecret")
        r = bob.get("/plugins/atlas/api/rankings?view=global").get_json()
        top = r["rows"][0]
        assert top["name"] == "alice" and top["rank"] == 1 and top["solved"] == 1 and top["questions"] == 2
        assert top["country"] == {"code": "NG", "name": "Nigeria"} and top["institution"] == "Uni Lagos"
        inst = bob.get("/plugins/atlas/api/rankings?view=institutions").get_json()["rows"]
        assert len(inst) == 1 and inst[0]["players"] == 2 and inst[0]["best"] == "alice"
        countries = {c["code"]: c for c in bob.get("/plugins/atlas/api/rankings?view=countries").get_json()["rows"]}
        assert set(countries) == {"NG", "GB"} and countries["NG"]["rank"] == 1
        assert bob.get("/plugins/atlas/api/rankings?view=nope").status_code == 400
        set_config("score_visibility", "private")
        assert app.test_client().get("/plugins/atlas/api/rankings").status_code == 403
        d = bob.get("/plugins/atlas/api/insights/user/%d" % alice_id).get_json()
        row = [x for x in d["challenges"] if x["id"] == cid][0]
        assert row["status"] == "solved" and row["wrong_flags"] == 1 and row["wrong_answers"] == 1 and row["answered"] == 2
        assert row["time_to_solve"] is not None and row["percent"] == round(100 * (100 + 30) / (100 + 45))
        assert d["kpis"]["solved"] == 1 and d["kpis"]["wrong"] == 2 and d["kpis"]["rank"] == 1
        cats = {c["name"]: c for c in d["categories"]}
        assert cats["Crypto"]["percent"] == 0 and cats["Labs"]["percent"] > 0      # every category is listed
        me = bob.get("/plugins/atlas/api/insights/me").get_json()
        assert me["name"] == "bob" and me["kpis"]["questions"] == 1 and me["kpis"]["solved"] == 0


def test_rankings_in_team_mode():
    from CTFd.models import Teams, Users
    from tests.helpers import gen_challenge, gen_solve, gen_team
    app = create_ctfd(user_mode="teams", enable_plugins=True)
    try:
        with app.app_context():
            chal = gen_challenge(app.db, name="C1", value=100)
            chal_id = chal.id
            team = gen_team(app.db, name="Red", email="red@e.com", member_count=2)
            team.country = "NG"; team.affiliation = "SLCA"
            member = Users.query.filter_by(team_id=team.id).first()
            team_id, member_id = team.id, member.id
            db.session.commit()
            gen_solve(app.db, user_id=member_id, team_id=team_id, challenge_id=chal_id)
            admin = login_as_user(app, name="admin", password="password")
            g = admin.get("/plugins/atlas/api/rankings?view=global").get_json()
            assert g["teams_mode"] and g["rows"][0]["kind"] == "team" and g["rows"][0]["name"] == "Red"
            assert g["rows"][0]["points"] == 100 and g["rows"][0]["solved"] == 1 and g["rows"][0]["members"] == 2
            p = admin.get("/plugins/atlas/api/rankings?view=players").get_json()["rows"]
            assert p[0]["id"] == member_id and p[0]["team"] == "Red" and p[0]["institution"] == "SLCA"
            assert p[0]["country"]["code"] == "NG"                     # falls back to the team's country
            t = admin.get("/plugins/atlas/api/insights/team/%d" % team_id).get_json()
            assert t["kpis"]["solved"] == 1 and t["kpis"]["rank"] == 1
    finally:
        destroy_ctfd(app)


def test_machine_time_is_running_time_only(app):
    with app.app_context():
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        api(c, "post", "start", {"challenge_id": cid})
        wait_for(c, cid, "running")
        inst = ProxmoxInstance.query.one()
        assert inst.running_at is not None and inst.ended_at is None
        inst.running_at = utcnow() - timedelta(minutes=10); db.session.commit()
        live = c.get("/plugins/atlas/api/insights/me").get_json()
        row = [r for r in live["challenges"] if r["id"] == cid][0]
        assert row["running_now"] and 9 <= row["machine_minutes"] <= 11 and live["kpis"]["running_now"] == 1
        api(c, "post", "stop", {"challenge_id": cid})
        wait_for(c, cid, None)
        db.session.expire_all()
        inst = ProxmoxInstance.query.one()
        assert inst.ended_at is not None
        done = c.get("/plugins/atlas/api/insights/me").get_json()
        row = [r for r in done["challenges"] if r["id"] == cid][0]
        assert not row["running_now"] and 9 <= row["machine_minutes"] <= 11 and done["kpis"]["running_now"] == 0
        # later changes to the record (e.g. an admin lifting the wait) do not add time
        service.clear_cooldown(inst.account_id, cid)
        ProxmoxInstance.query.update({"updated_at": utcnow() + timedelta(hours=5)}); db.session.commit()
        again = c.get("/plugins/atlas/api/insights/me").get_json()
        assert [r for r in again["challenges"] if r["id"] == cid][0]["machine_minutes"] == row["machine_minutes"]


def test_machine_time_counts_challenges_not_starts_and_other_types_have_none(app):
    from tests.helpers import gen_challenge
    with app.app_context():
        cid = make_challenge()
        other = gen_challenge(app.db, name="Crypto 1", category="Crypto", value=50).id
        register_user(app)
        c = login_as_user(app)
        c.get("/api/v1/challenges/%d" % other)
        for _ in range(3):                      # three starts of the same challenge's machine
            api(c, "post", "start", {"challenge_id": cid}); wait_for(c, cid, "running")
            api(c, "post", "stop", {"challenge_id": cid}); wait_for(c, cid, None)
            service.clear_cooldown(ProxmoxInstance.query.first().account_id, cid)
        d = c.get("/plugins/atlas/api/insights/me").get_json()
        k = d["kpis"]
        assert k["machines"] == 3 and k["machine_challenges"] == 1 and k["lab_challenges"] == 1
        rows = {r["id"]: r for r in d["challenges"]}
        assert rows[cid]["has_machine"] and rows[cid]["machines"] == 3
        assert rows[other]["has_machine"] is False and rows[other]["machines"] == 0


def test_profile_pages_use_tabs(app):
    from CTFd.utils import set_config
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        register_user(app)
        c = login_as_user(app)
        html = c.get("/user").get_data(as_text=True)
        assert 'id="tabbedView"' in html and 'data-target="tabSolves"' in html and 'data-target="tabTimeline"' in html
        assert 'class="tabPane hidden" id="tabBreakdown"' in html and 'class="tabPane" id="tabSolves"' in html
        assert "Insights &amp; activity" in html or "Insights & activity" in html
        from CTFd.models import Users
        uid = Users.query.filter_by(name="user").first().id
        embed = c.get("/users/%d?embed=1" % uid).get_data(as_text=True)
        assert 'id="tabbedView"' not in embed and "tabPane hidden" not in embed   # scoreboard panel shows all


def test_share_page_is_public_and_leaks_nothing(app):
    from CTFd.models import Challenges, Flags
    from CTFd.utils import set_config
    with app.app_context():
        set_config("ctf_theme", "sambisa"); set_config("ctf_name", "Shef Labs CTF")
        cid, ids = _setup_questions(app)
        chal = Challenges.query.get(cid)
        chal.description = "Break into the <b>web</b> server & read the logs."
        db.session.commit()
        anon = app.test_client()
        r = anon.get("/plugins/atlas/share/%d" % cid)
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert 'property="og:title"' in html and 'property="og:image"' in html and "twitter:card" in html
        assert "Break into the web server &amp; read the logs." in html          # plain-text excerpt
        assert "flag{final}" not in html and "Sup3rSecret" not in html and "10.99." not in html
        assert "/register?next=" in html and "/login?next=" in html
        assert "CTFd" not in html
        img = anon.get("/plugins/atlas/share/%d/image" % cid)
        assert img.status_code == 200 and img.mimetype == "image/png" and img.data[:4] == b"\x89PNG"
        # the player view has the button
        register_user(app)
        c = login_as_user(app)
        view = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]
        assert "atlasShareBtn" in view and "/plugins/atlas/share/%d" % cid in view
        # hidden challenges, prerequisites with hidden names, and the switch
        def setc(**kw):
            c_ = Challenges.query.get(cid)
            for k, v in kw.items():
                setattr(c_, k, v)
            db.session.commit()
        setc(state="hidden")
        assert anon.get("/plugins/atlas/share/%d" % cid).status_code == 404
        setc(state="visible", requirements={"prerequisites": [999], "anonymize": True})
        assert anon.get("/plugins/atlas/share/%d" % cid).status_code == 404
        setc(requirements={"prerequisites": [999]})
        locked = anon.get("/plugins/atlas/share/%d" % cid).get_data(as_text=True)
        assert "Unlocks after earlier challenges" in locked and "read the logs" not in locked
        setc(requirements=None)
        admin = login_as_user(app, name="admin", password="password")
        assert admin.post("/plugins/atlas/admin/settings", json={"share_enabled": "false"}).get_json()["success"]
        assert anon.get("/plugins/atlas/share/%d" % cid).status_code == 404
        assert "atlasShareBtn" not in c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]


HOOK = "https://discord.com/api/webhooks/123456789012345678/abcdefghijklmnopqrstuvwxyzABCDEF_-123"


class _FakePost:
    def __init__(self):
        self.calls = []

    def __call__(self, url, json=None, timeout=None):
        self.calls.append((url, json))

        class R:
            status_code = 204

            def json(self):
                return {}
        return R()

    def texts(self, url=None):
        out = []
        for u, payload in self.calls:
            if url is None or u == url:
                e = payload["embeds"][0]
                out.append(e.get("title", "") + " | " + e.get("description", "") + " | " +
                           " ".join("%s=%s" % (f["name"], f["value"]) for f in e.get("fields", [])))
        return out


def test_discord_webhooks_are_validated_and_secret(app):
    with app.app_context():
        admin = login_as_user(app, name="admin", password="password")
        bad = admin.post("/plugins/atlas/admin/settings", json={"discord_activity_url": "https://evil.example/api/webhooks/1/x"})
        assert bad.status_code == 400 and "discord_activity_url" in bad.get_json()["errors"]
        ok = admin.post("/plugins/atlas/admin/settings", json={"discord_activity_url": HOOK}).get_json()
        entry = ok["settings"]["discord_activity_url"]
        assert ok["success"] and entry["is_set"] and "value" not in entry
        page = admin.get("/plugins/atlas/admin/settings").get_data(as_text=True)
        assert HOOK not in page and "abcdefghijklmnop" not in page
        from CTFd.utils import get_config
        assert HOOK not in str(get_config("proxmox_discord_activity_url"))          # stored encrypted
        assert admin.post("/plugins/atlas/admin/settings", json={"clear_discord_activity_url": True}).get_json()["success"]
        assert not admin.get("/plugins/atlas/admin/settings").get_json()["settings"]["discord_activity_url"]["is_set"]


def test_discord_activity_security_and_leaderboard(app, monkeypatch):
    import requests
    from CTFd.plugins.atlas import notify
    fake = _FakePost()
    monkeypatch.setattr(requests, "post", fake)
    act = HOOK.replace("1234567890", "2234567890")
    sec = HOOK.replace("1234567890", "3234567890")
    lb = HOOK.replace("1234567890", "4234567890")
    with app.app_context():
        cid, ids = _setup_questions(app)
        admin = login_as_user(app, name="admin", password="password")
        assert admin.post("/plugins/atlas/admin/settings", json={
            "discord_activity_url": act, "discord_security_url": sec, "discord_leaderboard_url": lb,
            "discord_leaderboard_minutes": "30", "discord_leaderboard_size": "5"}).get_json()["success"]
        notify.flush()
        assert any("ATLAS settings changed" in t for t in fake.texts(sec))
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        notify.flush()
        assert any("New registration" in t and "alice" in t and "IP address=" in t for t in fake.texts(sec))
        c = app.test_client()
        with c.session_transaction() as s:
            s["nonce"] = "n"
        c.post("/login", data={"name": "alice", "password": "wrong", "nonce": "n"})
        c.post("/login", data={"name": "alice", "password": "pw123456", "nonce": "n"})
        notify.flush()
        sec_texts = fake.texts(sec)
        assert any(t.startswith("Failed login") and "alice" in t and "IP address=127.0.0.1" in t for t in sec_texts)
        assert any(t.startswith("Login |") and "alice" in t and "IP address=127.0.0.1" in t for t in sec_texts)
        alice = login_as_user(app, name="alice", password="pw123456")
        qapi(alice, ids[0], 1)
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "nope"})
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        notify.flush()
        a_texts = fake.texts(act)
        assert any(t.startswith("Question answered") and "question 1" in t for t in a_texts)
        assert any(t.startswith("First blood! Challenge solved") and "alice" in t for t in a_texts)
        assert len([t for t in a_texts if "solved" in t]) == 1                      # the wrong flag is not posted
        n_before = len(fake.texts(act))
        admin.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        notify.flush()
        assert len(fake.texts(act)) == n_before                                     # admins are not announced
        # leaderboard: post now, then once per slot across workers, and only when it changed
        r = admin.post("/plugins/atlas/admin/discord/leaderboard", json={}).get_json()
        assert r["success"]
        board = fake.texts(lb)
        assert len(board) == 1 and "alice" in board[0] and "110 P" in board[0]
        t0 = 1_000_000 * 1800
        assert notify.leaderboard_tick(now=t0) is False                            # unchanged since Post now
        assert notify.leaderboard_tick(now=t0 + 5) is False                        # slot already claimed
        qapi(alice, ids[1], "Sup3rSecret")
        assert notify.leaderboard_tick(now=t0 + 1800) is True                      # next slot, board changed
        assert notify.leaderboard_tick(now=t0 + 1801) is False
        assert len(fake.texts(lb)) == 2
        # test button
        assert admin.post("/plugins/atlas/admin/discord/test", json={"channel": "security"}).get_json()["success"]
        assert admin.post("/plugins/atlas/admin/discord/test", json={"channel": "nope"}).status_code == 400
        # nothing in the messages can ping people
        assert all(p["allowed_mentions"] == {"parse": []} for _, p in fake.calls)


def test_discord_text_is_escaped():
    from CTFd.plugins.atlas.notify import md
    assert md("@everyone **bold** [x](http://e)") == "\\@everyone \\*\\*bold\\*\\* \\[x\\]\\(http\\://e\\)"
    assert len(md("a" * 500, 50)) == 50


LAGOS = "102.89.0.1"     # geolocates to Lagos, Nigeria in the bundled city database
MTV = "8.8.8.8"          # Mountain View, US


def _client_from(app, ip):
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = ip
    return c


def _login(c, name, password):
    c.get("/login")
    with c.session_transaction() as s:
        nonce = s.get("nonce")
    return c.post("/login", data={"name": name, "password": password, "nonce": nonce})


def test_admin_sees_question_answers_with_submissions(app):
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        alice = login_as_user(app, name="alice", password="pw123456")
        qapi(alice, ids[0], 0); qapi(alice, ids[0], 1); qapi(alice, ids[1], "Sup3rSecret")
        admin = login_as_user(app, name="admin", password="password")
        d = admin.get("/plugins/atlas/admin/question-submissions").get_json()
        assert d["total"] == 3 and d["counts"] == {"all": 3, "correct": 2, "incorrect": 1}
        top = d["rows"][0]
        assert top["user"] == "alice" and top["challenge"] == "Box" and top["number"] == 2 and top["correct"] and top["points"] == 20
        wrong = admin.get("/plugins/atlas/admin/question-submissions?type=incorrect").get_json()["rows"]
        assert len(wrong) == 1 and wrong[0]["number"] == 1 and wrong[0]["points"] == 0
        assert admin.get("/plugins/atlas/admin/question-submissions?q=Sup3r").get_json()["total"] == 1
        csv = admin.get("/plugins/atlas/admin/question-submissions.csv").get_data(as_text=True)
        assert csv.splitlines()[0].startswith("id,date_utc,user") and csv.count("alice") == 3
        assert alice.get("/plugins/atlas/admin/question-submissions").status_code in (302, 403)
        page = admin.get("/admin/submissions").get_data(as_text=True)
        assert "/plugins/atlas/assets/admin-extra.js?v=" in page and "/plugins/atlas/assets/heatmap.js?v=" in page


def test_logins_ips_geolocation_and_statistics(app):
    from tests.helpers import gen_challenge
    from CTFd.models import Users
    with app.app_context():
        cid, ids = _setup_questions(app)
        crypto = gen_challenge(app.db, name="Crypto 1", category="Crypto", value=50).id
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        u = Users.query.filter_by(name="bob").first(); u.country = "GB"; db.session.commit()
        a = _client_from(app, LAGOS)
        _login(a, "alice", "wrong")
        _login(a, "alice", "pw123456")
        a.get("/api/v1/challenges/%d" % cid)
        r = a.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        assert (r.get_json() or {}).get("data", {}).get("status") == "correct", (r.status_code, r.get_data(as_text=True)[:300])
        b = _client_from(app, LAGOS)            # same address as alice: a shared IP
        _login(b, "bob", "pw123456")
        _login(_client_from(app, MTV), "nobody", "x")
        admin = login_as_user(app, name="admin", password="password")
        lg = admin.get("/plugins/atlas/admin/stats/logins").get_json()
        from CTFd.plugins.atlas.models import AtlasLogin
        n_logins = AtlasLogin.query.filter_by(kind="login").count()          # includes the test helpers' admin logins
        n_regs = AtlasLogin.query.filter_by(kind="register").count()
        assert n_regs == 2 and lg["totals"]["logins_24h"] == n_logins and lg["totals"]["failed_24h"] == 2
        n_visits = AtlasLogin.query.filter_by(kind="visit").count()
        assert sum(d["n"] for d in lg["calendar"]) == n_logins + n_regs + n_visits and len(lg["calendar"]) == 371, \
            [(r.kind, r.name) for r in AtlasLogin.query.all()]
        kinds = [(r["kind"], r["name"], r["country"]) for r in lg["recent"]]
        assert ("failed", "alice", "NG") in kinds and ("login", "bob", "NG") in kinds and ("failed", "nobody", "US") in kinds
        assert any(r["name"] == "alice" for r in lg["failed_names"])
        one = admin.get("/plugins/atlas/admin/stats/logins?user_id=%d" % Users.query.filter_by(name="bob").first().id).get_json()
        assert one["user"]["name"] == "bob" and one["totals"]["logins_24h"] == 1
        ips = admin.get("/plugins/atlas/admin/stats/ips").get_json()
        lagos = [r for r in ips["rows"] if r["ip"] == LAGOS][0]
        assert lagos["country"] == "NG" and {x["name"] for x in lagos["accounts"]} == {"alice", "bob"} and ips["shared"] >= 1
        assert admin.get("/plugins/atlas/admin/stats/ips?shared=1&q=102.89").get_json()["rows"][0]["ip"] == LAGOS
        g = admin.get("/plugins/atlas/admin/stats/geo").get_json()
        ng = [c for c in g["countries"] if c["code"] == "NG"][0]
        assert ng["ip_players"] == 2 and ng["failed"] >= 1
        assert any(c["city"] and c["country"] == "NG" and c["lat"] for c in g["cities"])
        assert [m["name"] for m in g["mismatch"]] == ["bob"]                 # profile GB, connects from NG
        p = admin.get("/plugins/atlas/admin/stats/players").get_json()
        assert p["totals"]["players"] == 2 and p["totals"]["with_solves"] == 1
        s = admin.get("/plugins/atlas/admin/stats/solves").get_json()
        box = [c for c in s["challenges"] if c["id"] == cid][0]
        assert box["solves"] == 1 and box["first_blood"]["user"] == "alice" and box["opened"] == 1 and box["solve_rate"] == 100
        assert box["avg_seconds"] is not None and [c for c in s["challenges"] if c["id"] == crypto][0]["solve_rate"] is None
        assert sum(s["by_hour"]) == 1 and s["recent"][0]["user"] == "alice"
        assert admin.get("/plugins/atlas/admin/stats/nope").status_code == 404
        assert a.get("/plugins/atlas/admin/stats/logins").status_code in (302, 403)


def test_login_calendar_on_profile_is_private(app):
    from CTFd.models import Users
    from CTFd.utils import set_config
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        alice_id = Users.query.filter_by(name="alice").first().id
        a = _client_from(app, LAGOS)
        _login(a, "alice", "pw123456")
        mine = a.get("/plugins/atlas/api/logins/%d" % alice_id).get_json()
        assert sum(d["n"] for d in mine["logins"]) == 2 and len(mine["activity"]) == 371     # registration + login
        page = a.get("/user").get_data(as_text=True)
        assert 'tabLogins' not in page or 'data-target="tabLogins"' not in page               # calendars live under Timeline
        tl = page[page.index('id="tabTimeline"'):]
        assert 'class="frameContentWrapper labLoginCal"' in tl and 'data-logins="1"' in tl
        bob = login_as_user(app, name="bob", password="pw123456")
        assert bob.get("/plugins/atlas/api/logins/%d" % alice_id).status_code == 403
        assert bob.get("/plugins/atlas/api/activity/%d" % alice_id).get_json()["success"]   # activity is public like solves
        other = bob.get("/users/%d" % alice_id).get_data(as_text=True)
        assert 'data-logins="0"' in other and 'data-logins="1"' not in other
        admin = login_as_user(app, name="admin", password="password")
        assert admin.get("/plugins/atlas/api/logins/%d" % alice_id).get_json()["success"]
        assert 'data-logins="1"' in admin.get("/users/%d" % alice_id).get_data(as_text=True)
        assert 'labLoginCal' not in admin.get("/users/%d?embed=1" % alice_id).get_data(as_text=True)
        set_config("account_visibility", "admins")
        assert bob.get("/plugins/atlas/api/activity/%d" % alice_id).status_code == 403


def test_visits_and_days_filled_in_from_activity(app, monkeypatch):
    from datetime import timedelta
    from CTFd.models import Solves, Users
    from CTFd.plugins.atlas import stats
    from CTFd.plugins.atlas.models import AtlasLogin
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        uid = Users.query.filter_by(name="alice").first().id
        a = _client_from(app, LAGOS)
        _login(a, "alice", "pw123456")
        a.get("/challenges"); a.get("/api/v1/challenges")
        assert AtlasLogin.query.filter_by(user_id=uid, kind="visit").count() == 0       # logged in today already
        tomorrow = utcnow() + timedelta(days=1)
        monkeypatch.setattr(stats, "utcnow", lambda: tomorrow)                         # still logged in next day
        a.get("/challenges"); a.get("/api/v1/challenges"); a.get("/user")
        assert AtlasLogin.query.filter_by(user_id=uid, kind="visit").count() == 1       # once per day, not per request
        monkeypatch.undo()
        # a solve 10 days ago with no login recorded that day shows as a (dotted) day
        db.session.add(Solves(user_id=uid, challenge_id=cid, ip=LAGOS, provided="flag{final}", date=utcnow() - timedelta(days=10)))
        db.session.commit()
        cal = stats.calendar(uid)
        ten = (utcnow() - timedelta(days=10)).date().isoformat()
        day = [d for d in cal if d["day"] == ten][0]
        assert day["n"] == 1 and day.get("inferred")
        today = [d for d in cal if d["day"] == utcnow().date().isoformat()][0]
        assert not today.get("inferred") and today["n"] >= 2                             # registration + login


def test_player_lookup_and_solves_calendar(app):
    from CTFd.models import Users
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        alice_id = Users.query.filter_by(name="alice").first().id
        a = _client_from(app, LAGOS)
        _login(a, "alice", "wrong"); _login(a, "alice", "pw123456")
        a.get("/api/v1/challenges/%d" % cid)
        qapi(a, ids[0], 1)
        a.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "nope"})
        a.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        b = _client_from(app, LAGOS); _login(b, "bob", "pw123456")
        admin = login_as_user(app, name="admin", password="password")
        by_name = admin.get("/plugins/atlas/admin/stats/lookup?q=ali").get_json()
        assert not by_name["by_ip"] and [u["name"] for u in by_name["users"]] == ["alice"]
        by_ip = admin.get("/plugins/atlas/admin/stats/lookup?q=102.89.").get_json()
        assert by_ip["by_ip"] and {u["name"] for u in by_ip["users"]} == {"alice", "bob"}
        d = admin.get("/plugins/atlas/admin/stats/player/%d" % alice_id).get_json()
        assert d["user"]["name"] == "alice" and d["user"]["score"] == 110
        kinds = d["counts"]
        assert kinds["final flag"] == 1 and kinds["wrong flag"] == 1 and kinds["answer"] == 1 and kinds["failed login"] == 1
        assert kinds["login"] == 1 and kinds["registered"] == 1 and kinds["opened"] >= 1
        lagos = [x for x in d["addresses"] if x["ip"] == LAGOS][0]
        assert lagos["country"] == "NG" and [o["name"] for o in lagos["others"]] == ["bob"] and "bob" in d["shared_with"]
        flag_row = [f for f in d["feed"] if f["kind"] == "final flag"][0]
        assert flag_row["ip"] == LAGOS and "Nigeria" in flag_row["where"] and flag_row["text"] == "Solved Box"
        assert [f for f in d["feed"] if f["kind"] == "wrong flag"][0]["extra"] == "nope"
        assert admin.get("/plugins/atlas/admin/stats/player/99999").status_code == 404
        ips = admin.get("/plugins/atlas/admin/stats/ips").get_json()
        pa = [p for p in ips["players"] if p["name"] == "alice"][0]
        assert LAGOS in pa["ips"] and "NG" in pa["countries"] and "bob" in [x["name"] for x in pa["shared_with"]]
        s = admin.get("/plugins/atlas/admin/stats/solves").get_json()
        assert sum(x["n"] for x in s["calendar_flags"]) == 1 and sum(x["n"] for x in s["calendar_answers"]) == 1
        assert a.get("/plugins/atlas/admin/stats/player/%d" % alice_id).status_code in (302, 403)


def _seed_activity(app):
    cid, ids = _setup_questions(app)
    register_user(app, name="alice", email="a@e.com", password="pw123456")
    a = _client_from(app, LAGOS)
    _login(a, "alice", "pw123456")
    a.get("/api/v1/challenges/%d" % cid)
    qapi(a, ids[0], 1)
    a.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "nope"})
    a.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
    return cid, ids, a


def test_statistics_overview_data(app):
    with app.app_context():
        cid, ids, a = _seed_activity(app)
        admin = login_as_user(app, name="admin", password="password")
        d = admin.get("/plugins/atlas/admin/stats/overview").get_json()
        t = d["totals"]
        assert t["users"] == 1 and t["solves"] == 1 and t["wrong"] == 1 and t["accuracy"] == 50.0 and t["answers"] == 1
        box = d["challenges"][0]
        assert box["name"] == "Box" and box["solves"] == 1 and box["value"] == 145 and box["solve_pct"] == 100.0
        assert d["categories"][0]["name"] == "Labs" and sum(b["n"] for b in d["score_bins"]) == 1
        assert d["top"][0]["name"] == "alice"


def test_reports_pdf_csv_download_schedule_and_delivery(app, monkeypatch):
    import io
    import json as _json
    import zipfile
    import requests
    from datetime import timedelta
    from CTFd.plugins.atlas import reports
    from CTFd.plugins.atlas.models import AtlasReport, AtlasReportRun
    with app.app_context():
        _seed_activity(app)
        admin = login_as_user(app, name="admin", password="password")
        meta = admin.get("/plugins/atlas/admin/reports").get_json()
        keys = [s["key"] for s in meta["sections"]]
        assert "rankings" in keys and "answers" in keys and "logins" in keys
        # one-off export of every section as PDF, and as CSV (a zip of tables)
        pdf = admin.get("/plugins/atlas/admin/reports/download?sections=%s&format=pdf" % ",".join(keys))
        assert pdf.status_code == 200 and pdf.mimetype == "application/pdf" and pdf.data[:5] == b"%PDF-"
        try:
            import subprocess
            out = subprocess.run(["/tmp/pdfcheck/bin/python", "-c",
                                  "import sys,pypdf;r=pypdf.PdfReader(sys.stdin.buffer);print(len(r.pages));print(r.pages[0].extract_text()[:3000])"],
                                 input=pdf.data, capture_output=True, timeout=60)
            if out.returncode == 0:
                text = out.stdout.decode()
                assert int(text.split("\n")[0]) >= 2 and "Rankings" in text and "alice" in text
        except FileNotFoundError:
            pass
        z = admin.get("/plugins/atlas/admin/reports/download?sections=rankings,answers&format=csv")
        assert z.mimetype == "application/zip"
        names = zipfile.ZipFile(io.BytesIO(z.data)).namelist()
        assert any("rankings" in n for n in names) and any("question-answers" in n for n in names)
        one = admin.get("/plugins/atlas/admin/reports/download?sections=answers&format=csv")
        assert one.mimetype == "text/csv" and b"Sup3rSecret" not in one.data and b"alice" in one.data
        assert admin.get("/plugins/atlas/admin/reports/download?sections=nope").status_code == 400
        # saved report, validated
        bad = admin.post("/plugins/atlas/admin/reports", json={"name": "", "sections": [], "formats": [], "emails": "x"})
        assert bad.status_code == 400 and set(bad.get_json()["errors"]) >= {"name", "sections", "formats", "emails"}
        hook = HOOK.replace("1234567890", "5234567890")
        assert admin.post("/plugins/atlas/admin/settings", json={"discord_leaderboard_url": hook}).get_json()["success"]
        posted = []

        class R:
            status_code = 204
        monkeypatch.setattr(requests, "post", lambda url, **kw: posted.append((url, kw)) or R())
        r = admin.post("/plugins/atlas/admin/reports", json={"name": "Weekly", "sections": ["summary", "rankings"],
                                                              "formats": ["pdf", "csv"], "period": "7d", "schedule": "daily",
                                                              "hour": 6, "discord_channel": "leaderboard"}).get_json()
        assert r["success"] and r["report"]["next_run_at"]
        rid = r["report"]["id"]
        run = admin.post("/plugins/atlas/admin/reports/%d/run" % rid, json={}).get_json()
        assert run["success"] and "sent to Discord" in run["run"]["status"] and run["run"]["filename"].endswith(".zip")
        url, kw = posted[-1]
        assert url == hook and "files[0]" in kw["files"] and _json.loads(kw["data"]["payload_json"])["allowed_mentions"] == {"parse": []}
        f = admin.get("/plugins/atlas/admin/reports/runs/%d/file" % run["run"]["id"])
        assert f.status_code == 200 and f.mimetype == "application/zip"
        # schedule: due once per occurrence, not again until the next one
        rep = AtlasReport.query.get(rid)
        rep.created_at = utcnow() - timedelta(days=3); rep.last_run_at = utcnow() - timedelta(days=2); db.session.commit()
        now = utcnow().replace(hour=7, minute=0, second=0, microsecond=0)
        assert reports.tick(now) == [rid]
        assert reports.tick(now + timedelta(minutes=30)) == []
        assert reports.tick(now + timedelta(days=1)) == [rid]
        assert AtlasReportRun.query.filter_by(report_id=rid).count() == 3
        # email: not set up -> a clear message, no crash
        admin.post("/plugins/atlas/admin/reports/%d" % rid, json={"name": "Weekly", "sections": ["summary"], "formats": ["pdf"],
                                                                  "emails": "boss@example.com", "discord_channel": ""})
        run2 = admin.post("/plugins/atlas/admin/reports/%d/run" % rid, json={}).get_json()
        assert "email is not set up" in run2["run"]["status"]
        assert admin.post("/plugins/atlas/admin/reports/%d/delete" % rid, json={}).get_json()["success"]
        assert AtlasReportRun.query.filter_by(report_id=rid).count() == 0
        user = login_as_user(app, name="alice", password="pw123456")
        assert user.get("/plugins/atlas/admin/reports").status_code in (302, 403)


def test_schedule_times():
    from datetime import datetime
    from CTFd.plugins.atlas import reports
    from CTFd.plugins.atlas.models import AtlasReport
    now = datetime(2026, 3, 18, 10, 30)                         # a Wednesday
    d = AtlasReport(schedule="daily", hour=8)
    assert reports.last_due(d, now) == datetime(2026, 3, 18, 8) and reports.next_due(d, now) == datetime(2026, 3, 19, 8)
    w = AtlasReport(schedule="weekly", hour=12, weekday=0)       # Mondays 12:00
    assert reports.last_due(w, now) == datetime(2026, 3, 16, 12)
    m = AtlasReport(schedule="monthly", hour=9, monthday=25)
    assert reports.last_due(m, now) == datetime(2026, 2, 25, 9) and reports.next_due(m, now) == datetime(2026, 3, 25, 9)
    assert reports.last_due(AtlasReport(schedule="manual"), now) is None


def test_challenge_tabs_heart_and_favorites(app):
    from tests.helpers import gen_challenge
    from CTFd.utils import set_config
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        cid, ids = _setup_questions(app)
        std = gen_challenge(app.db, name="Crypto 1", category="Crypto", value=50).id
        register_user(app)
        c = login_as_user(app)
        for chal in (cid, std):
            view = c.get("/api/v1/challenges/%d" % chal).get_json()["data"]["view"]
            assert view.count('class="lf-tabbar"') == 1, chal                  # one tab bar, never nested
            assert "atlasReviews(%d)" % chal in view and "atlasWriteups(%d)" % chal in view and "atlasActivity(%d)" % chal in view
            assert 'atlasFavorite(%d)' % chal in view
        assert c.post("/plugins/atlas/api/favorites/%d" % cid, json={}).get_json()["favorite"] is True
        assert c.post("/plugins/atlas/api/favorites/%d" % std, json={}).get_json()["favorite"] is True
        favs = c.get("/plugins/atlas/api/favorites").get_json()["favorites"]
        assert [f["name"] for f in favs] == ["Crypto 1", "Box"] and favs[0]["solved"] is False
        assert c.post("/plugins/atlas/api/favorites/%d" % std, json={}).get_json()["favorite"] is False
        assert [f["id"] for f in c.get("/plugins/atlas/api/favorites").get_json()["favorites"]] == [cid]
        assert 'data-target="tabFavorites"' in c.get("/user").get_data(as_text=True)
        assert c.post("/plugins/atlas/api/favorites/99999", json={}).status_code == 404
        set_config("challenge_ratings", "disabled")
        view = c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]
        assert "atlasReviews(" not in view and "atlasWriteups(" in view


def test_reviews_after_solving(app):
    from CTFd.utils import set_config
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        alice = login_as_user(app, name="alice", password="pw123456")
        bob = login_as_user(app, name="bob", password="pw123456")
        d = alice.get("/plugins/atlas/api/challenge/%d/reviews" % cid).get_json()
        assert d["mode"] == "public" and d["can_rate"] is False and d["summary"]["count"] == 0
        assert alice.put("/api/v1/challenges/%d/ratings" % cid, json={"value": 1, "review": "x"}).status_code == 403
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        assert alice.put("/api/v1/challenges/%d/ratings" % cid, json={"value": 1, "review": "Great lab, learned a lot"}).get_json()["success"]
        d = bob.get("/plugins/atlas/api/challenge/%d/reviews" % cid).get_json()
        assert d["summary"] == {"up": 1, "down": 0, "count": 1, "liked": 100} and d["reviews"][0]["review"] == "Great lab, learned a lot"
        assert d["reviews"][0]["name"] == "alice" and not d["reviews"][0]["mine"]
        set_config("challenge_ratings", "private")
        d = bob.get("/plugins/atlas/api/challenge/%d/reviews" % cid).get_json()
        assert d["summary"] is None and d["reviews"] == []
        assert alice.get("/plugins/atlas/api/challenge/%d/reviews" % cid).get_json()["reviews"][0]["mine"]


def test_writeups_need_a_solve_and_approval(app):
    with app.app_context():
        cid, ids = _setup_questions(app)
        for n in ("alice", "bob", "carol"):
            register_user(app, name=n, email=n + "@e.com", password="pw123456")
        alice = login_as_user(app, name="alice", password="pw123456")
        bob = login_as_user(app, name="bob", password="pw123456")
        carol = login_as_user(app, name="carol", password="pw123456")
        admin = login_as_user(app, name="admin", password="password")
        body = {"title": "How I did it", "body": "First scan the ports with nmap, then log in with the found password."}
        assert alice.post("/plugins/atlas/api/challenge/%d/writeups" % cid, json=body).status_code == 403   # not solved
        for u in (alice, bob):
            u.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        bad = alice.post("/plugins/atlas/api/challenge/%d/writeups" % cid, json={"title": "x", "body": "short"})
        assert bad.status_code == 400
        w = alice.post("/plugins/atlas/api/challenge/%d/writeups" % cid, json=body).get_json()["writeup"]
        assert w["status"] == "pending" and w["mine"]
        assert bob.get("/plugins/atlas/api/challenge/%d/writeups" % cid).get_json()["writeups"] == []     # not approved yet
        mine = alice.get("/plugins/atlas/api/challenge/%d/writeups" % cid).get_json()["writeups"]
        assert len(mine) == 1 and mine[0]["status"] == "pending"
        pend = admin.get("/plugins/atlas/admin/writeups").get_json()["writeups"]
        assert pend[0]["title"] == "How I did it" and pend[0]["challenge"] == "Box"
        assert admin.post("/plugins/atlas/admin/writeups/%d/status" % w["id"], json={"status": "approved"}).get_json()["success"]
        seen = bob.get("/plugins/atlas/api/challenge/%d/writeups" % cid).get_json()
        assert seen["can_read"] and seen["writeups"][0]["author"] == "alice" and "<p>" in seen["writeups"][0]["html"]
        assert seen["writeups"][0]["body"] is None                                   # raw text only for author/admin
        off = admin.post("/plugins/atlas/api/challenge/%d/writeups" % cid,
                         json={"title": "Official solution", "body": "The intended path: <script>alert(1)</script> **nmap** then ssh.", "official": True}).get_json()["writeup"]
        assert off["official"] and off["status"] == "approved" and "<script>" not in off["html"] and "<strong>nmap</strong>" in off["html"]
        locked = carol.get("/plugins/atlas/api/challenge/%d/writeups" % cid).get_json()
        assert locked["can_read"] is False and locked["writeups"] == [] and locked["count"] == 2 and locked["official_count"] == 1
        admin.post("/plugins/atlas/admin/settings", json={"writeups_visibility": "everyone"})
        assert len(carol.get("/plugins/atlas/api/challenge/%d/writeups" % cid).get_json()["writeups"]) == 2
        bobs = bob.post("/plugins/atlas/api/challenge/%d/writeups" % cid, json=dict(body, title="Bob's way")).get_json()["writeup"]
        admin.post("/plugins/atlas/admin/writeups/%d/status" % bobs["id"], json={"status": "rejected", "note": "Too short, add the steps"})
        bw = [x for x in bob.get("/plugins/atlas/api/challenge/%d/writeups" % cid).get_json()["writeups"] if x["id"] == bobs["id"]][0]
        assert bw["status"] == "rejected" and bw["note"] == "Too short, add the steps"
        assert alice.post("/plugins/atlas/api/writeups/%d/delete" % bobs["id"], json={}).status_code == 404   # not hers
        assert bob.post("/plugins/atlas/api/writeups/%d/delete" % bobs["id"], json={}).get_json()["success"]
        assert alice.post("/plugins/atlas/api/challenge/%d/writeups/%d" % (cid, off["id"]), json=body).status_code == 403


def test_challenge_activity_tab(app):
    from CTFd.models import Users
    with app.app_context():
        cid, ids = _setup_questions(app)
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        alice = login_as_user(app, name="alice", password="pw123456")
        bob = login_as_user(app, name="bob", password="pw123456")
        alice.get("/api/v1/challenges/%d" % cid)
        qapi(alice, ids[1], "wrongpass"); qapi(alice, ids[1], "Sup3rSecret")
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{guess}"})
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        mine = alice.get("/plugins/atlas/api/challenge/%d/activity" % cid).get_json()
        kinds = [e["kind"] for e in mine["mine"]]
        assert {"opened", "wrong answer", "answer", "wrong flag", "final flag"} <= set(kinds)
        assert [e for e in mine["mine"] if e["kind"] == "wrong flag"][0]["extra"] == "flag{guess}"
        other = bob.get("/plugins/atlas/api/challenge/%d/activity" % cid).get_json()
        assert other["mine"] == [] and other["everyone"][0]["who"] == "alice"
        assert {e["kind"] for e in other["everyone"]} == {"first blood", "answer"}
        assert "Sup3rSecret" not in str(other) and "flag{final}" not in str(other) and "wrongpass" not in str(other)
        u = Users.query.filter_by(name="alice").first(); u.hidden = True; db.session.commit()
        assert bob.get("/plugins/atlas/api/challenge/%d/activity" % cid).get_json()["everyone"] == []


def test_admin_filters_by_date_user_ip_and_challenge(app):
    from datetime import timedelta
    from CTFd.plugins.atlas.models import ProxmoxEvent
    with app.app_context():
        cid, ids, a = _seed_activity(app)
        register_user(app, name="bob", email="b@e.com", password="pw123456")
        b = _client_from(app, MTV); _login(b, "bob", "pw123456"); qapi(b, ids[0], 0)
        old = ProxmoxEvent.query.order_by(ProxmoxEvent.id).first()
        old.created_at = utcnow() - timedelta(days=40); db.session.commit()
        admin = login_as_user(app, name="admin", password="password")
        today = utcnow().date().isoformat()
        ev = admin.get("/plugins/atlas/admin/events?from=%s&to=%s" % (today, today)).get_json()
        assert ev["total"] >= 1 and all(e["time"][:10] == today for e in ev["events"])
        assert admin.get("/plugins/atlas/admin/events?user=alice").get_json()["total"] >= 1
        assert admin.get("/plugins/atlas/admin/events?user=nobody-here").get_json()["total"] == 0
        assert admin.get("/plugins/atlas/admin/events?ip=102.89").get_json()["total"] >= 1
        q = admin.get("/plugins/atlas/admin/question-submissions?user=bob").get_json()
        assert q["total"] == 1 and q["rows"][0]["user"] == "bob"
        assert admin.get("/plugins/atlas/admin/question-submissions?ip=102.89").get_json()["total"] == 1
        assert admin.get("/plugins/atlas/admin/question-submissions?challenge=Box&from=%s" % today).get_json()["total"] == 2
        assert admin.get("/plugins/atlas/admin/question-submissions?to=2000-01-01").get_json()["total"] == 0
        lg = admin.get("/plugins/atlas/admin/stats/logins?kind=login&ip=8.8.8.8").get_json()
        assert [r["name"] for r in lg["recent"]] == ["bob"]
        assert admin.get("/plugins/atlas/admin/stats/solves?to=2000-01-01").get_json()["total"] == 0
        assert admin.get("/plugins/atlas/admin/stats/solves?from=%s" % today).get_json()["total"] == 1
        assert [c["name"] for c in admin.get("/plugins/atlas/admin/stats/solves?challenge=box").get_json()["challenges"]] == ["Box"]
        pdf = admin.get("/plugins/atlas/admin/reports/download?sections=answers&format=csv&from=%s&to=%s&user=x" % (today, today))
        assert pdf.status_code == 200 and pdf.data.count(b"\n") == 3                 # header + 2 answers today
        none = admin.get("/plugins/atlas/admin/reports/download?sections=answers&format=csv&to=2000-01-01")
        assert none.data.count(b"\n") == 1
        mach = admin.get("/plugins/atlas/admin/instances?scope=all&to=2000-01-01").get_json()
        assert mach["success"] and mach["instances"] == []


def test_report_preview_tables_and_inline_pdf(app):
    from CTFd.plugins.atlas.models import ProxmoxEvent
    with app.app_context():
        _seed_activity(app)
        admin = login_as_user(app, name="admin", password="password")
        d = admin.get("/plugins/atlas/admin/reports/preview?sections=summary,rankings,answers&period=all&rows=1").get_json()
        titles = [t["title"] for t in d["tables"]]
        assert d["success"] and titles[:2] == ["Summary", "Rankings"] and "Question answers" in titles
        summ = d["tables"][0]
        assert len(summ["rows"]) == 1 and summ["total"] > 1 and summ["headers"] == ["Measure", "Value"]
        assert d["period"] == "all time" and d["total_rows"] >= summ["total"]
        dated = admin.get("/plugins/atlas/admin/reports/preview?sections=answers&to=2000-01-01").get_json()
        assert dated["tables"][0]["total"] == 0 and dated["period"] == "the start to 2000-01-01"
        assert admin.get("/plugins/atlas/admin/reports/preview?sections=").status_code == 400
        before = ProxmoxEvent.query.filter_by(action="report_download").count()
        pdf = admin.get("/plugins/atlas/admin/reports/download?sections=summary&format=pdf&inline=1")
        assert pdf.headers["Content-Disposition"].startswith("inline;") and pdf.data[:5] == b"%PDF-"
        assert ProxmoxEvent.query.filter_by(action="report_download").count() == before      # a preview is not logged as an export
        csv = admin.get("/plugins/atlas/admin/reports/download?sections=summary&format=csv&inline=1")
        assert csv.headers["Content-Disposition"].startswith("attachment;")                   # only PDFs open inline
        user = login_as_user(app, name="alice", password="pw123456")
        assert user.get("/plugins/atlas/admin/reports/preview?sections=summary").status_code in (302, 403)


def test_activity_privacy_in_team_mode():
    from CTFd.models import Users
    from tests.helpers import gen_team
    reset_mock()
    app = create_ctfd(user_mode="teams", enable_plugins=True)
    try:
        with app.app_context():
            cid = make_challenge()
            gen_flag(app.db, challenge_id=cid, content="flag{final}")
            team = gen_team(app.db, name="Red", email="red@e.com", member_count=2)
            a, b = Users.query.filter_by(team_id=team.id).order_by(Users.id).all()[:2]
            an, bn = a.name, b.name
            ca = login_as_user(app, name=an, password="password")
            cb = login_as_user(app, name=bn, password="password")
            api(ca, "post", "start", {"challenge_id": cid}); wait_for(ca, cid, "running")
            ca.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{secret-guess}"})
            ca.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
            own = ca.get("/plugins/atlas/api/challenge/%d/activity" % cid).get_json()
            assert any(e["kind"] == "machine" for e in own["mine"])
            assert [e for e in own["mine"] if e["kind"] == "wrong flag"][0]["extra"] == "flag{secret-guess}"
            mate = cb.get("/plugins/atlas/api/challenge/%d/activity" % cid).get_json()
            kinds = {e["kind"] for e in mate["mine"]}
            assert "final flag" in kinds and "machine" not in kinds                  # teammate: progress, not the machine
            assert "flag{secret-guess}" not in str(mate)                              # nor what was typed
            assert [e for e in mate["mine"] if e["kind"] == "final flag"][0]["who"] == an
            assert {e["kind"] for e in mate["everyone"]} <= {"first blood", "final flag", "answer"}
            api(ca, "post", "stop", {"challenge_id": cid}); wait_for(ca, cid, None)
    finally:
        destroy_ctfd(app)
        reset_mock()


def test_time_zone_setting(app):
    from CTFd.utils import set_config
    with app.app_context():
        set_config("ctf_theme", "sambisa")
        admin = login_as_user(app, name="admin", password="password")
        bad = admin.post("/plugins/atlas/admin/settings", json={"display_timezone": "Mars/Olympus"})
        assert bad.status_code == 400 and "display_timezone" in bad.get_json()["errors"]
        assert admin.post("/plugins/atlas/admin/settings", json={"display_timezone": "Africa/Lagos"}).get_json()["success"]
        assert 'window.ATLAS_TZ="Africa/Lagos"' in admin.get("/plugins/atlas/admin/brand.js").get_data(as_text=True)
        cid = make_challenge()
        register_user(app)
        c = login_as_user(app)
        assert 'data-atlas-tz="Africa/Lagos"' in c.get("/api/v1/challenges/%d" % cid).get_json()["data"]["view"]


def test_filtered_lists_for_platform_pages(app):
    from CTFd.models import Users
    from tests.helpers import gen_challenge
    with app.app_context():
        cid, ids, a = _seed_activity(app)
        register_user(app, name="bob", email="bob@uni.edu", password="pw123456")
        u = Users.query.filter_by(name="bob").first(); u.country = "GB"; u.affiliation = "Sheffield Hallam"; db.session.commit()
        b = _client_from(app, MTV); _login(b, "bob", "pw123456")
        b.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{bobs-try}"})
        admin = login_as_user(app, name="admin", password="password")
        today = utcnow().date().isoformat()
        fs = admin.get("/plugins/atlas/admin/flag-submissions?user=bob").get_json()
        assert fs["total"] == 1 and fs["rows"][0]["provided"] == "flag{bobs-try}" and fs["rows"][0]["ip"] == MTV
        assert admin.get("/plugins/atlas/admin/flag-submissions?type=correct").get_json()["total"] == 1
        assert admin.get("/plugins/atlas/admin/flag-submissions?ip=102.89&from=%s&to=%s" % (today, today)).get_json()["total"] == 2
        assert admin.get("/plugins/atlas/admin/flag-submissions?q=bobs").get_json()["total"] == 1
        assert admin.get("/plugins/atlas/admin/flag-submissions?to=2000-01-01").get_json()["total"] == 0
        assert b"flag{bobs-try}" in admin.get("/plugins/atlas/admin/flag-submissions.csv?user=bob").data
        ul = admin.get("/plugins/atlas/admin/user-list?country=GB").get_json()
        assert [r["name"] for r in ul["rows"]] == ["bob"] and "GB" in ul["countries"]
        assert [r["name"] for r in admin.get("/plugins/atlas/admin/user-list?institution=hallam").get_json()["rows"]] == ["bob"]
        assert {r["name"] for r in admin.get("/plugins/atlas/admin/user-list?kind=admin").get_json()["rows"]} == {"admin"}
        assert admin.get("/plugins/atlas/admin/user-list?from=2000-01-01&to=2000-01-02").get_json()["total"] == 0
        assert b"bob@uni.edu" in admin.get("/plugins/atlas/admin/user-list.csv?user=bob").data
        p = admin.get("/plugins/atlas/admin/stats/players?country=GB").get_json()
        assert p["filtered"] and [r["name"] for r in p["recent"]] == ["bob"] and p["totals"]["players"] == 1
        assert p["totals"]["all_players"] == 2 and [c["code"] for c in p["countries"]] == ["GB"]
        assert admin.get("/plugins/atlas/admin/stats/overview?to=2000-01-01").get_json()["totals"]["solves"] == 0
        assert admin.get("/plugins/atlas/admin/stats/overview?from=%s" % today).get_json()["totals"]["solves"] == 1
        assert admin.get("/plugins/atlas/admin/stats/geo?to=2000-01-01").get_json()["countries"] == [] or \
            all(c["ip_players"] == 0 for c in admin.get("/plugins/atlas/admin/stats/geo?to=2000-01-01").get_json()["countries"])
        assert alice_cannot(app, "/plugins/atlas/admin/flag-submissions")


def alice_cannot(app, url):
    c = login_as_user(app, name="alice", password="pw123456")
    return c.get(url).status_code in (302, 403)


def test_log_stream(app):
    from CTFd.models import Notifications
    with app.app_context():
        cid, ids, a = _seed_activity(app)          # alice: login from Lagos, opened, Q1 right, wrong flag, right flag
        _login(_client_from(app, MTV), "alice", "wrong-password")
        db.session.add(Notifications(title="Welcome", content="Hello all")); db.session.commit()
        admin = login_as_user(app, name="admin", password="password")
        page = admin.get("/plugins/atlas/admin/logs").get_data(as_text=True)
        assert "Log stream" in page and 'value="flag"' in page
        d = admin.get("/plugins/atlas/admin/logs/data").get_json()
        srcs = {e["src"] for e in d["entries"]}
        assert {"login", "account", "flag", "answer", "opened", "notification", "system"} <= srcs
        times = [e["t"] for e in d["entries"]]
        assert times == sorted(times, reverse=True)                                  # newest first
        wrong = [e for e in d["entries"] if e["kind"] == "wrong flag"][0]
        assert wrong["user"] == "alice" and wrong["detail"] == "nope" and wrong["ip"] == LAGOS and wrong["country"] == "NG"
        failed = [e for e in d["entries"] if e["kind"] == "failed login"][0]
        assert failed["ip"] == MTV and failed["level"] == "warning"
        only = admin.get("/plugins/atlas/admin/logs/data?sources=flag,answer").get_json()["entries"]
        assert {e["src"] for e in only} == {"flag", "answer"}
        assert admin.get("/plugins/atlas/admin/logs/data?sources=none").get_json()["entries"] == []
        assert all(e["ip"] == MTV for e in admin.get("/plugins/atlas/admin/logs/data?ip=8.8.8").get_json()["entries"])
        mine = admin.get("/plugins/atlas/admin/logs/data?user=alice").get_json()["entries"]
        assert mine and all(e["user"] == "alice" for e in mine)
        assert all(e["challenge"] == "Box" for e in admin.get("/plugins/atlas/admin/logs/data?challenge=box").get_json()["entries"])
        assert [e["kind"] for e in admin.get("/plugins/atlas/admin/logs/data?q=nope").get_json()["entries"]] == ["wrong flag"]
        assert admin.get("/plugins/atlas/admin/logs/data?to=2000-01-01").get_json()["entries"] == []
        warn = admin.get("/plugins/atlas/admin/logs/data?level=warning").get_json()["entries"]
        assert warn and all(e["level"] in ("warning", "error") for e in warn)
        p1 = admin.get("/plugins/atlas/admin/logs/data?limit=10").get_json()
        assert len(p1["entries"]) == 10 and p1["more"]
        p2 = admin.get("/plugins/atlas/admin/logs/data?limit=10&before=" + p1["entries"][-1]["t"]).get_json()["entries"]
        assert p2 and p2[0]["t"] < p1["entries"][-1]["t"]
        newest = d["entries"][0]["t"]
        assert admin.get("/plugins/atlas/admin/logs/data?after=" + newest).get_json()["entries"] == []
        qapi(a, ids[1], "Sup3rSecret")
        live = admin.get("/plugins/atlas/admin/logs/data?sources=answer&after=" + newest).get_json()["entries"]
        assert [e["kind"] for e in live] == ["right answer"]
        csv = admin.get("/plugins/atlas/admin/logs.csv?user=alice").data
        assert csv.startswith(b"\xef\xbb\xbftime_utc,source") and b"nope" in csv
        assert alice_cannot(app, "/plugins/atlas/admin/logs/data")
        assert "/plugins/atlas/admin/logs" in admin.get("/admin/statistics").get_data(as_text=True)   # in the admin menu


def test_charts_follow_the_date_range(app):
    """Every chart and count on the statistics tabs covers the From / To range when one is set."""
    from datetime import datetime
    from CTFd.models import Solves, Fails, Users
    from CTFd.plugins.atlas.models import AtlasLogin
    from CTFd.plugins.atlas import reports
    with app.app_context():
        cid = make_challenge(name="Range Box")
        register_user(app, name="early", email="e@e.com", password="pw123456")
        register_user(app, name="late", email="l@e.com", password="pw123456")
        early = Users.query.filter_by(name="early").first(); late = Users.query.filter_by(name="late").first()
        early.created = datetime(2026, 3, 2, 9); late.created = datetime(2026, 6, 10, 9)
        D1, D2 = datetime(2026, 3, 5, 10), datetime(2026, 6, 12, 15)
        db.session.add(Solves(user_id=early.id, challenge_id=cid, ip=LAGOS, provided="x", date=D1))
        db.session.add(Fails(user_id=late.id, challenge_id=cid, ip=MTV, provided="y", date=D2))
        for kind, u, d, ip in (("login", early, D1, LAGOS), ("failed", None, D1, "1.2.3.4"), ("login", late, D2, MTV),
                               ("failed", None, D2, "5.6.7.8"), ("visit", late, D2, MTV)):
            db.session.add(AtlasLogin(kind=kind, user_id=u.id if u else None, name=u.name if u else "ghost", ip=ip, date=d))
        db.session.commit()
        adm = login_as_user(app, name="admin", password="password")
        R = "from=2026-03-01&to=2026-03-31"
        sv = adm.get("/plugins/atlas/admin/stats/solves?" + R).get_json()
        assert sv["window"] == {"from": "2026-03-01", "to": "2026-03-31", "days": 31}
        assert len(sv["by_day"]) == 31 and sv["by_day"][4] == {"day": "2026-03-05", "n": 1}
        assert sv["calendar_flags"][0]["day"] == "2026-03-01" and sv["calendar_flags"][-1]["day"] == "2026-03-31"
        assert sum(d["n"] for d in sv["calendar_flags"]) == 1 and sum(sv["by_hour"]) == 1 and sv["by_hour"][10] == 1
        row = [c for c in sv["challenges"] if c["id"] == cid][0]
        assert row["solves"] == 1 and row["wrong_flags"] == 0          # the June wrong flag is outside the range
        june = adm.get("/plugins/atlas/admin/stats/solves?from=2026-06-01&to=2026-06-30").get_json()
        assert [c for c in june["challenges"] if c["id"] == cid][0]["wrong_flags"] == 1 and june["total"] == 0
        # without a range the charts keep their usual spans
        plain = adm.get("/plugins/atlas/admin/stats/solves").get_json()
        assert len(plain["by_day"]) == 30 and len(plain["calendar_flags"]) == 371
        pl = adm.get("/plugins/atlas/admin/stats/players?" + R).get_json()
        assert len(pl["registrations"]) == 31 and sum(r["n"] for r in pl["registrations"]) == 1
        assert pl["totals"]["players"] == 1 and [u["name"] for u in pl["recent"]] == ["early"]
        lg = adm.get("/plugins/atlas/admin/stats/logins?" + R).get_json()
        assert lg["range_totals"]["login"] == 1 and lg["range_totals"]["failed"] == 1 and lg["range_totals"]["visit"] == 0
        assert lg["range_totals"]["users"] == 1
        assert lg["calendar"][0]["day"] == "2026-03-01" and len(lg["calendar"]) == 31
        assert sum(sum(r) for r in lg["week_hours"]) == 1 and [r["ip"] for r in lg["failed_ips"]] == ["1.2.3.4"]
        assert adm.get("/plugins/atlas/admin/stats/logins").get_json()["range_totals"] is None
        ov = adm.get("/plugins/atlas/admin/stats/overview?" + R).get_json()
        assert ov["window"]["from"] == "2026-03-01" and [r["name"] for r in ov["top"]] == ["early"] and ov["top"][0]["points"] == 100
        assert adm.get("/plugins/atlas/admin/stats/overview?from=2026-06-01&to=2026-06-30").get_json()["top"] == []
        # exported reports use the same period
        since, until = datetime(2026, 6, 1), datetime(2026, 7, 1)
        ch = reports.s_challenges(since, until)[0]
        summary = dict((r[0], r[1]) for r in reports.s_summary(since, until)[0]["rows"])
        assert summary["Final flags (right)"] == 0 and summary["Wrong flags"] == 1 and summary["Logins"] == 1 and summary["Visits"] == 1
        assert ch["rows"]


def test_full_ranking_lookup_range_and_long_preview(app):
    from datetime import datetime
    from CTFd.models import Solves, Fails, Users
    from CTFd.plugins.atlas.models import AtlasLogin
    with app.app_context():
        cid = make_challenge(name="Rank Box")
        from tests.helpers import gen_user
        for i in range(30):
            gen_user(app.db, name="u%02d" % i, email="u%02d@e.com" % i)
        u0id = Users.query.filter_by(name="u00").first().id
        db.session.add(Solves(user_id=u0id, challenge_id=cid, ip=LAGOS, provided="x", date=datetime(2026, 3, 5, 10)))
        db.session.add(Fails(user_id=u0id, challenge_id=cid, ip=MTV, provided="y", date=datetime(2026, 6, 1, 10)))
        db.session.add(AtlasLogin(kind="login", user_id=u0id, name="u00", ip=LAGOS, date=datetime(2026, 3, 5, 9)))
        db.session.add(AtlasLogin(kind="login", user_id=u0id, name="u00", ip=MTV, date=datetime(2026, 6, 1, 9)))
        db.session.commit()
        adm = login_as_user(app, name="admin", password="password")
        ov = adm.get("/plugins/atlas/admin/stats/overview").get_json()
        rk = ov["ranking"]
        assert len(rk) == 30 and rk[0]["name"] == "u00" and rk[0]["points"] == 100 and rk[0]["rank"] == 1
        assert rk[0]["wrong"] == 1 and rk[0]["accuracy"] == 50.0 and rk[0]["last_solve"].startswith("2026-03-05")
        assert all(r["points"] == 0 for r in rk[1:]) and [r["rank"] for r in rk] == list(range(1, 31))
        assert "admin" not in [r["name"] for r in rk] and len(ov["top"]) <= 20
        june = adm.get("/plugins/atlas/admin/stats/overview?from=2026-06-01&to=2026-06-30").get_json()["ranking"]
        assert len(june) == 30 and june[0]["points"] == 0 and [r for r in june if r["name"] == "u00"][0]["wrong"] == 1
        # User lookup: one range for the whole profile
        full = adm.get("/plugins/atlas/admin/stats/player/%d" % u0id).get_json()
        assert full["window"] is None and full["counts"]["final flag"] == 1 and full["counts"]["wrong flag"] == 1
        mar = adm.get("/plugins/atlas/admin/stats/player/%d?from=2026-03-01&to=2026-03-31" % u0id).get_json()
        assert mar["window"]["from"] == "2026-03-01" and mar["counts"].get("wrong flag") is None and mar["counts"]["final flag"] == 1
        assert [a["ip"] for a in mar["addresses"]] == [LAGOS] and mar["user"]["score_in_range"] == 100 and mar["user"]["score"] == 100
        assert len(mar["calendar"]) == 31 and len(mar["activity"]) == 31 and sum(d["n"] for d in mar["activity"]) == 1
        assert all(f["date"].startswith("2026-03") for f in mar["feed"])
        jun = adm.get("/plugins/atlas/admin/stats/player/%d?from=2026-06-01&to=2026-06-30" % u0id).get_json()
        assert jun["user"]["score_in_range"] == 0 and [a["ip"] for a in jun["addresses"]] == [MTV]
        # the report preview can hold every row, for the page to split into pages
        pv = adm.get("/plugins/atlas/admin/reports/preview?sections=users&period=all&rows=10000").get_json()
        t = pv["tables"][0]
        assert t["total"] == 30 and len(t["rows"]) == 30
        assert len(adm.get("/plugins/atlas/admin/reports/preview?sections=users&period=all&rows=5").get_json()["tables"][0]["rows"]) == 5


def test_compare_top_users(app):
    from datetime import datetime
    from CTFd.models import Solves, Fails, Users, Tracking
    from tests.helpers import gen_user, gen_challenge
    with app.app_context():
        web = make_challenge(name="Web A"); web2 = make_challenge(name="Web B", vmid=9010)
        cr = gen_challenge(app.db, name="Crypto A", category="Crypto", value=50).id
        fo = gen_challenge(app.db, name="Forensics A", category="Forensics", value=50).id
        for n in ("ada", "bo", "cy", "di"):
            gen_user(app.db, name=n, email=n + "@e.com")
        u = {n: Users.query.filter_by(name=n).first().id for n in ("ada", "bo", "cy", "di")}
        D = datetime(2026, 11, 3, 10)
        db.session.add(Tracking(user_id=u["ada"], target=web, type="challenges.open", ip=LAGOS, date=datetime(2026, 11, 3, 9)))
        for who, cid, h in (("ada", web, 10), ("ada", web2, 11), ("ada", cr, 12), ("bo", web, 13), ("bo", fo, 14), ("cy", cr, 15)):
            db.session.add(Solves(user_id=u[who], challenge_id=cid, ip=LAGOS, provided="x", date=D.replace(hour=h)))
        db.session.add(Fails(user_id=u["bo"], challenge_id=cr, ip=LAGOS, provided="y", date=D))
        db.session.commit()
        adm = login_as_user(app, name="admin", password="password")
        d = adm.get("/plugins/atlas/admin/stats/compare?top=3").get_json()
        assert [x["name"] for x in d["users"]] == ["ada", "bo", "cy"]
        assert {c["name"] for c in d["categories"]} == {"Labs", "Crypto", "Forensics"}
        ada, bo = d["users"][0], d["users"][1]
        assert ada["points"] == 250 and ada["categories"]["Labs"]["pct"] == 100.0 and ada["categories"]["Forensics"]["pct"] == 0
        assert ada["first_bloods"] == 3 and bo["first_bloods"] == 1 and ada["median_seconds"] == 3600
        assert [p["points"] for p in ada["line"]] == [100, 200, 250] and ada["active_days"] == 1 and ada["strongest"] == "Labs"
        assert bo["wrong"] == 1 and bo["accuracy"] == round(100 * 2 / 3, 1)
        assert len(adm.get("/plugins/atlas/admin/stats/compare?top=99").get_json()["users"]) == 4     # at most 20, only 4 exist
        assert [x["name"] for x in adm.get("/plugins/atlas/admin/stats/compare?ids=%d,%d" % (u["cy"], u["di"])).get_json()["users"]] == ["cy", "di"]
        none = adm.get("/plugins/atlas/admin/stats/compare?top=3&from=2026-01-01&to=2026-01-31").get_json()
        assert none["window"]["from"] == "2026-01-01" and all(x["points"] == 0 and x["line"] == [] for x in none["users"])
        assert login_as_user(app, name="ada", password="password").get("/plugins/atlas/admin/stats/compare").status_code in (302, 403)


def test_writeups_cost_points_to_read_before_solving(app):
    from CTFd.models import Users, Awards
    from CTFd.plugins.atlas.models import AtlasWriteupUnlock
    with app.app_context():
        cid, ids = _setup_questions(app)
        for n in ("alice", "bob", "carol"):
            register_user(app, name=n, email=n + "@e.com", password="pw123456")
        alice = login_as_user(app, name="alice", password="pw123456")
        bob = login_as_user(app, name="bob", password="pw123456")
        carol = login_as_user(app, name="carol", password="pw123456")
        admin = login_as_user(app, name="admin", password="password")
        alice.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        body = {"title": "Ports first", "body": "First scan the ports with nmap, then log in with the found password."}
        w1 = alice.post("/plugins/atlas/api/challenge/%d/writeups" % cid, json=body).get_json()["writeup"]
        w2 = admin.post("/plugins/atlas/api/challenge/%d/writeups" % cid, json={"title": "Official", "body": "The intended path is nmap and then ssh in.", "official": True}).get_json()["writeup"]
        admin.post("/plugins/atlas/admin/writeups/%d/status" % w1["id"], json={"status": "approved"})
        url = "/plugins/atlas/api/challenge/%d/writeups" % cid
        # only solvers can read: no paying
        assert bob.post(url + "/%d/unlock" % w1["id"], json={}).status_code == 403
        r = admin.post("/plugins/atlas/admin/settings", json={"writeups_visibility": "everyone", "writeups_default_cost": 30})
        assert r.get_json()["success"], r.get_json()
        assert admin.post("/plugins/atlas/admin/settings", json={"writeups_default_cost": -5}).get_json()["success"] is False
        seen = {w["id"]: w for w in bob.get(url).get_json()["writeups"]}
        assert seen[w1["id"]]["locked"] and seen[w1["id"]]["html"] is None and seen[w1["id"]]["cost"] == 30
        # each writeup and each challenge can cost something else
        assert admin.post("/plugins/atlas/admin/writeups/%d/cost" % w2["id"], json={"cost": 50}).get_json()["cost"] == 50
        assert admin.post("/plugins/atlas/admin/writeups/%d/cost" % w2["id"], json={"cost": "abc"}).status_code == 400
        assert admin.post("/plugins/atlas/admin/challenge/%d/writeup-cost" % cid, json={"cost": 10}).get_json()["cost"] == 10
        seen = {w["id"]: w for w in bob.get(url).get_json()["writeups"]}
        assert seen[w1["id"]]["cost"] == 10 and seen[w2["id"]]["cost"] == 50
        pend = {w["id"]: w for w in admin.get("/plugins/atlas/admin/writeups").get_json()["writeups"]}
        assert pend[w1["id"]]["cost"] == 10 and pend[w1["id"]]["own_cost"] is None and pend[w2["id"]]["own_cost"] == 50
        # bob has 0 points and may go below 0
        bob_id = Users.query.filter_by(name="bob").first().id
        r = bob.post(url + "/%d/unlock" % w2["id"], json={}).get_json()
        assert r["paid"] == 50 and r["writeup"]["html"] and r["writeup"]["unlocked"]
        assert bob.post(url + "/%d/unlock" % w2["id"], json={}).get_json()["paid"] == 0          # pays once
        assert Users.query.get(bob_id).get_score(admin=True) == -50
        assert Awards.query.filter_by(user_id=bob_id).one().value == -50
        assert AtlasWriteupUnlock.query.filter_by(user_id=bob_id).count() == 1
        seen = {w["id"]: w for w in bob.get(url).get_json()["writeups"]}
        assert not seen[w2["id"]]["locked"] and seen[w2["id"]]["unlocked"] and seen[w1["id"]]["locked"]
        # solvers, authors and admins read for free
        assert alice.post(url + "/%d/unlock" % w1["id"], json={}).get_json()["paid"] == 0
        assert alice.post(url + "/%d/unlock" % w2["id"], json={}).get_json()["paid"] == 0
        assert not any(w["locked"] for w in alice.get(url).get_json()["writeups"])
        assert Users.query.filter_by(name="alice").first().get_score(admin=True) >= 0
        # solving brings bob back up, and then every writeup is free
        bob.post("/api/v1/challenges/attempt", json={"challenge_id": cid, "submission": "flag{final}"})
        assert not any(w["locked"] for w in bob.get(url).get_json()["writeups"])
        assert Users.query.get(bob_id).get_score(admin=True) > -50
        # cost 0 = free, and empty = back to the default
        assert admin.post("/plugins/atlas/admin/challenge/%d/writeup-cost" % cid, json={"cost": 0}).get_json()["cost"] == 0
        assert not [w for w in carol.get(url).get_json()["writeups"] if w["id"] == w1["id"]][0]["locked"]
        assert admin.post("/plugins/atlas/admin/challenge/%d/writeup-cost" % cid, json={"cost": ""}).get_json()["cost"] is None
        assert [w for w in carol.get(url).get_json()["writeups"] if w["id"] == w1["id"]][0]["cost"] == 30
        # deleting a writeup keeps the points spent
        assert admin.post("/plugins/atlas/api/writeups/%d/delete" % w2["id"], json={}).get_json()["success"]
        assert AtlasWriteupUnlock.query.count() == 0 and Awards.query.filter_by(user_id=bob_id, value=-50).count() == 1


def test_updates_panel_and_requests(app, tmp_path, monkeypatch):
    import json as _json
    import os as _os
    from CTFd.plugins.atlas import updates
    from CTFd.cache import cache
    monkeypatch.setattr(updates, "EXCHANGE", str(tmp_path))
    (tmp_path / "in").mkdir(); (tmp_path / "out").mkdir()
    fake = {"core": [{"version": v, "name": v, "date": "2026-12-01T00:00:00Z", "url": "https://example.test/" + v, "notes": "<b>notes</b>"}
                     for v in ("3.9.1", "3.9.0", "3.8.9", "3.8.8")],
            "core_error": None, "atlas": {"version": "9.9.9", "tested_core": ["3.8.9", "3.9.0"], "changelog": "https://example.test/c"},
            "atlas_error": None, "checked_at": "2026-12-05T10:00:00Z"}
    calls = []
    monkeypatch.setattr(updates, "_fetch", lambda: calls.append(1) or _json.loads(_json.dumps(fake)))
    with app.app_context():
        cache.delete("atlas_updates")
        register_user(app, name="alice", email="a@e.com", password="pw123456")
        alice = login_as_user(app, name="alice", password="pw123456")
        adm = login_as_user(app, name="admin", password="password")
        assert alice.get("/plugins/atlas/admin/updates").status_code in (302, 403)
        assert alice.post("/plugins/atlas/admin/updates/request", json={"target": "custom"}).status_code in (302, 403)
        d = adm.get("/plugins/atlas/admin/updates").get_json()
        assert d["installed"]["core"] == "3.8.9" and d["core_update"]["version"] == "3.9.1" and d["core_newer_count"] == 2
        assert {r["version"]: r["tested"] for r in d["core_releases"]}["3.9.0"] is True     # tested by the newest ATLAS
        assert {r["version"]: r["tested"] for r in d["core_releases"]}["3.9.1"] is False
        assert d["atlas_update"] is True and d["updater"] is None and d["busy"] is False
        adm.get("/plugins/atlas/admin/updates"); assert len(calls) == 1                     # cached
        adm.post("/plugins/atlas/admin/updates/check", json={}); assert len(calls) == 2     # Check now
        # without the updater on the server nothing can be asked
        r = adm.post("/plugins/atlas/admin/updates/request", json={"target": "custom"}).get_json()
        assert not r["success"] and "not installed" in r["error"]
        (tmp_path / "out" / "agent.json").write_text(_json.dumps({"updater": 1, "custom_repo": "https://github.com/x/y.git"}))
        def bad(body):        # the route allows 3 requests a minute, so the checks are called directly
            try:
                updates.request(body.get("target"), body.get("version"), "admin", bool(body.get("confirm_untested")))
            except ValueError as exc:
                return {"error": str(exc)}
            return {"error": ""}
        assert "not a release" in bad({"target": "core", "version": "9.0.0"})["error"]
        assert "not newer" in bad({"target": "core", "version": "3.8.8"})["error"]
        assert "not been tested" in bad({"target": "core", "version": "3.9.1"})["error"]
        assert "Choose" in bad({"target": "rm -rf /"})["error"]
        assert not (tmp_path / "in" / "request.json").exists()
        ok = adm.post("/plugins/atlas/admin/updates/request", json={"target": "core", "version": "3.9.1", "confirm_untested": True}).get_json()
        assert ok["success"]
        req = _json.loads((tmp_path / "in" / "request.json").read_text())
        assert req == {"target": "core", "version": "3.9.1", "id": ok["request"], "by": "admin"}
        assert [f for f in _os.listdir(tmp_path / "in") if f.startswith(".")] == []          # written in one go
        d = adm.get("/plugins/atlas/admin/updates").get_json()
        assert d["status"]["state"] == "queued" and d["busy"]
        assert "already running" in bad({"target": "custom"})["error"]
        # the updater picks it up and reports back
        (tmp_path / "in" / "request.json").unlink()
        (tmp_path / "out" / "status.json").write_text(_json.dumps({"state": "running", "message": "Backing up"}))
        (tmp_path / "out" / "log.txt").write_text("line 1\nline 2\n")
        d = adm.get("/plugins/atlas/admin/updates?log=1").get_json()
        assert d["status"]["state"] == "running" and d["log"].endswith("line 2\n") and "already running" in bad({"target": "custom"})["error"]
        (tmp_path / "out" / "status.json").write_text(_json.dumps({"state": "done", "message": "Updated"}))
        assert adm.post("/plugins/atlas/admin/updates/request", json={"target": "custom"}).get_json()["success"]
        assert _json.loads((tmp_path / "in" / "request.json").read_text())["target"] == "custom"
        # a status file that is a link is ignored
        (tmp_path / "out" / "status.json").unlink()
        secret = tmp_path / "secret.json"; secret.write_text(_json.dumps({"state": "done", "message": "leak"}))
        _os.symlink(secret, tmp_path / "out" / "status.json")
        assert updates._read_json("status.json") is None
