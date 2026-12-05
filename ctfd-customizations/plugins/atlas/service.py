"""
Instance lifecycle: start (clone + boot + find IP), stop (stop + destroy),
renew, admin edits, expiry reaper and orphan cleanup.

DELETION SAFETY. The pool may hold machines CTF did not create, so a guest is only
ever stopped/deleted through destroy_exact(), which re-reads it from the hypervisor and
refuses unless ALL of these match what CTF recorded when it created the clone:
  * the VM ID
  * the exact name
  * the node
  * the configured pool
  * it is not a template
  * its description contains "ctfd-instance: <marker>", a random ID generated for
    that one clone and stored in CTF's database
If anything differs, nothing is touched and the record is flagged "attention" for an admin.
"""
import logging
import random
import re
import threading
import time
import uuid
from datetime import timedelta

from flask import current_app
from sqlalchemy.exc import IntegrityError

from CTFd.models import db

from . import events
from .client import ProxmoxError, get_client, pick_ipv4, random_suffix
from .config import settings
from .models import ACTIVE_STATUSES, ProxmoxChallenge, ProxmoxInstance, utcnow

log = logging.getLogger("CTFd.plugins.atlas")

GENERIC_FAILURE = (
    "The machine could not be started. Try again in a minute, and tell an "
    "organiser if it keeps happening."
)
MARKER_RE = re.compile(r"ctfd-instance:\s*([0-9a-f]{32})")


class QuotaError(Exception):
    pass


class InstanceStateError(Exception):
    pass


class CooldownError(QuotaError):
    def __init__(self, seconds):
        self.seconds = int(seconds)
        mins = max(1, (self.seconds + 59) // 60)
        super().__init__("You can start a new machine for this challenge in %d minute%s." % (
            mins, "" if mins == 1 else "s"))


def cooldown_left(account_id, challenge_id):
    """Seconds this account still has to wait before starting this challenge's machine (0 = none)."""
    now = utcnow()
    row = (ProxmoxInstance.query
           .filter(ProxmoxInstance.account_id == account_id,
                   ProxmoxInstance.challenge_id == challenge_id,
                   ProxmoxInstance.cooldown_until.isnot(None),
                   ProxmoxInstance.cooldown_until > now)
           .order_by(ProxmoxInstance.cooldown_until.desc()).first())
    return int((row.cooldown_until - now).total_seconds()) if row else 0


def set_cooldown(instance_id):
    """Start the wait after a machine ends by the student's Stop or by expiry."""
    minutes = settings.cooldown_minutes
    if minutes <= 0:
        return
    ProxmoxInstance.query.filter_by(id=instance_id).update(
        {"cooldown_until": utcnow() + timedelta(minutes=minutes)}, synchronize_session=False)
    db.session.commit()


def clear_cooldown_of(instance_id):
    ProxmoxInstance.query.filter_by(id=instance_id).update({"cooldown_until": None}, synchronize_session=False)
    db.session.commit()


def clear_cooldown(account_id, challenge_id):
    n = ProxmoxInstance.query.filter(
        ProxmoxInstance.account_id == account_id, ProxmoxInstance.challenge_id == challenge_id,
        ProxmoxInstance.cooldown_until.isnot(None)).update(
        {"cooldown_until": None}, synchronize_session=False)
    db.session.commit()
    return n


class SafetyRefusal(ProxmoxError):
    """The guest in the hypervisor is not provably the one CTF created. Nothing was touched."""


def make_key(account_id, challenge_id):
    return "%s:%s" % (account_id, challenge_id)


def get_active(account_id, challenge_id):
    return ProxmoxInstance.query.filter_by(
        active_key=make_key(account_id, challenge_id)).first()


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def description_for(marker, account_id, challenge_id):
    return ("Managed by CTFd. Do not edit or remove the next line.\n"
            "ctfd-instance: %s\naccount=%s challenge=%s" % (marker, account_id, challenge_id))


def serialize(inst, challenge, admin=False):
    if inst is None:
        return None
    running = inst.status == "running"
    left = 0
    if running and inst.expires_at:
        left = max(0, int((inst.expires_at - utcnow()).total_seconds()))
    port = challenge.service_port
    hint = challenge.connection_hint or ""
    url = None
    scheme = (challenge.service_scheme or "").lower()
    path = challenge.service_path or ""
    if running and inst.ip and scheme in ("http", "https"):
        default_port = {"http": 80, "https": 443}[scheme]
        host = inst.ip if (not port or int(port) == default_port) else "%s:%s" % (inst.ip, port)
        url = "%s://%s%s" % (scheme, host, path or "/")
    if running:
        hint = (hint.replace("{ip}", inst.ip or "").replace("{port}", str(port or ""))
                    .replace("{path}", path).replace("{url}", url or ""))
    data = {
        "status": inst.status,
        "ip": inst.ip if running else None,
        "port": port,
        "label": challenge.service_label,
        "hint": hint if running else "",
        "url": url,
        "expires_at": _iso(inst.expires_at) if running else None,
        "seconds_left": left,
        "renewals_left": max(0, (challenge.max_renewals or 0) - (inst.renewals or 0)),
        "renew_minutes": settings.renew_minutes,
        "boot_seconds": (max(0, int((utcnow() - inst.created_at).total_seconds()))
                         if inst.status == "provisioning" and inst.created_at else 0),
        "error": GENERIC_FAILURE if inst.status == "failed" else None,
    }
    if admin:
        data.update({
            "id": inst.id, "account_id": inst.account_id, "user_id": inst.user_id, "guest_type": inst.guest_type,
            "challenge_id": inst.challenge_id, "node": inst.node, "vmid": inst.vmid,
            "name": inst.name, "detail": inst.error, "ip": inst.ip,
            "renewals": inst.renewals or 0, "max_renewals": challenge.max_renewals or 0,
            "created_at": _iso(inst.created_at), "expires_at": _iso(inst.expires_at),
            "has_marker": bool(inst.marker),
            "cooldown_until": _iso(inst.cooldown_until),
            "cooldown_seconds": (max(0, int((inst.cooldown_until - utcnow()).total_seconds()))
                                 if inst.cooldown_until else 0),
        })
    return data


# --------------------------------------------------------------------------
# The ONLY code path that stops or deletes a guest
# --------------------------------------------------------------------------
def verify_exact(client, vmid, name, marker, node=None):
    """
    Return the guest dict if the hypervisor VM `vmid` is provably the clone CTF made,
    None if no guest with that ID exists, or raise SafetyRefusal explaining the mismatch.
    """
    if not vmid or not name or not marker:
        raise SafetyRefusal("CTF has no complete record of this machine (VM ID, name and "
                            "instance ID are all required), so it will not delete anything.")
    guest = client.get_guest(vmid)
    if guest is None:
        return None
    why = []
    if guest.get("template"):
        why.append("it is a template")
    if not settings.pool or guest.get("pool") != settings.pool:
        why.append("it is in pool %r, not %r" % (guest.get("pool"), settings.pool))
    if guest.get("name") != name:
        why.append("its name is %r, CTF created %r" % (guest.get("name"), name))
    if node and guest.get("node") != node:
        why.append("it is on node %r, CTF created it on %r" % (guest.get("node"), node))
    if not why:
        desc = (client.get_guest_config(guest["type"], guest["node"], vmid) or {}).get("description") or ""
        found = MARKER_RE.findall(desc)
        if marker not in found:
            why.append("its description does not carry this machine's CTF instance ID")
    if why:
        raise SafetyRefusal("Refusing to touch VM %s: %s." % (vmid, "; ".join(why)))
    return guest


def destroy_exact(client, vmid, name, marker, node=None):
    """Stop and delete VM `vmid` only if verify_exact() passes. Returns True when it is gone."""
    guest = verify_exact(client, vmid, name, marker, node)
    if guest is None:
        return True  # already gone
    gtype, gnode = guest["type"], guest["node"]
    if guest.get("status") != "stopped":
        client.wait_task(gnode, client.stop(gtype, gnode, vmid), timeout=120)
    # Re-check right before the delete: nothing may have changed in between.
    if verify_exact(client, vmid, name, marker, node) is None:
        return True
    client.wait_task(gnode, client.delete(gtype, gnode, vmid), timeout=180)
    return True


# --------------------------------------------------------------------------
# Start
# --------------------------------------------------------------------------
def start_instance(user, account_id, challenge, ignore_cooldown=False):
    existing = get_active(account_id, challenge.id)
    if existing:
        return existing, False
    if not ignore_cooldown:
        wait = cooldown_left(account_id, challenge.id)
        if wait > 0:
            raise CooldownError(wait)

    active = ProxmoxInstance.query.filter(
        ProxmoxInstance.status.in_(ACTIVE_STATUSES))
    if active.count() >= settings.max_active_total:
        raise QuotaError("The lab is full right now. Please try again shortly.")
    if active.filter_by(account_id=account_id).count() >= settings.max_active_per_account:
        raise QuotaError(
            "You can run at most %d machines at once. Stop one first."
            % settings.max_active_per_account)

    inst = ProxmoxInstance(
        account_id=account_id, user_id=user.id, challenge_id=challenge.id,
        guest_type=challenge.guest_type, node=challenge.template_node,
        status="provisioning", active_key=make_key(account_id, challenge.id),
        marker=uuid.uuid4().hex)
    db.session.add(inst)
    try:
        db.session.commit()
    except IntegrityError:
        # Lost a race with another request for the same account + challenge.
        db.session.rollback()
        return get_active(account_id, challenge.id), False

    events.record("start_requested", "Start requested (%s template %s '%s')" % (
        challenge.guest_type, challenge.template_vmid, challenge.template_name or ""),
        inst=inst, challenge=challenge, user=user)
    app = current_app._get_current_object()
    threading.Thread(target=_provision, args=(app, inst.id), daemon=True).start()
    return inst, True


def _pick_vmid(client, attempt):
    lo, hi = settings.vmid_min, settings.vmid_max
    if lo and hi:
        used = {g["vmid"] for g in client.list_guests()}
        used |= {i.vmid for i in ProxmoxInstance.query.filter(
            ProxmoxInstance.vmid.isnot(None)).all()}
        free = [v for v in range(lo, hi + 1) if v not in used]
        if not free:
            raise ProxmoxError("No free VM IDs left in %d-%d" % (lo, hi))
        return random.choice(free)
    return client.next_id() + attempt


def _fail(inst, message):
    inst.status = "failed"
    inst.ended_at = inst.ended_at or utcnow()
    inst.error = (message or "")[:900]
    inst.active_key = None
    db.session.commit()


def _provision(app, instance_id):
    with app.app_context():
        inst = ProxmoxInstance.query.get(instance_id)
        client = None
        cloned = False
        try:
            chal = ProxmoxChallenge.query.get(inst.challenge_id)
            if chal is None or not chal.template_vmid:
                raise ProxmoxError("Challenge has no template configured")
            client = get_client()

            tmpl = client.get_guest(chal.template_vmid)
            if not tmpl or not tmpl["template"] or tmpl["type"] != chal.guest_type:
                raise ProxmoxError(
                    "Configured template %s is missing or is not a template"
                    % chal.template_vmid)
            node = tmpl["node"]
            inst.node = node

            name = "%s-c%s-a%s-%s" % (
                settings.name_prefix, chal.id, inst.account_id, random_suffix())
            inst.name = name
            upid = None
            for attempt in range(5):
                candidate = _pick_vmid(client, attempt)
                try:
                    upid = client.clone(
                        chal.guest_type, node, chal.template_vmid, candidate, name,
                        settings.pool, full=settings.full_clone, storage=settings.storage,
                        description=description_for(inst.marker, inst.account_id, chal.id))
                    inst.vmid = candidate   # only recorded once Hypervisor accepted the clone
                    db.session.commit()
                    cloned = True
                    events.record("cloned", "Cloning template %s to VM %s '%s' on %s" % (
                        chal.template_vmid, candidate, name, node), inst=inst, challenge=chal)
                    break
                except ProxmoxError as exc:
                    if "already exist" in str(exc).lower() and attempt < 4:
                        events.record("vmid_taken", "VM ID %s was taken in the hypervisor, trying another" % candidate,
                                      level="warning", inst=inst, challenge=chal, vmid=candidate, detail=str(exc))
                        time.sleep(random.uniform(0.2, 1.0))
                        continue
                    raise
            client.wait_task(node, upid, timeout=settings.provision_timeout)
            client.wait_task(
                node, client.start(chal.guest_type, node, inst.vmid),
                timeout=settings.provision_timeout)

            deadline = time.time() + settings.provision_timeout
            ip = None
            while time.time() < deadline:
                db.session.refresh(inst)
                if inst.status != "provisioning":
                    raise InstanceStateError("cancelled while provisioning")
                ip = pick_ipv4(
                    client.get_ips(chal.guest_type, node, inst.vmid),
                    settings.ip_allowlist)
                if ip:
                    break
                time.sleep(3)
            if not ip:
                raise ProxmoxError(
                    "Started but never reported an IPv4 address (QEMU guest agent "
                    "missing, or no DHCP lease?)")

            inst.ip = ip
            inst.status = "running"
            inst.running_at = utcnow()
            inst.expires_at = utcnow() + timedelta(minutes=chal.ttl_minutes or 120)
            db.session.commit()
            events.record("running", "Running at %s:%s, expires in %s min" % (
                ip, chal.service_port, chal.ttl_minutes or 120), inst=inst, challenge=chal)
        except Exception as exc:  # noqa: BLE001 - must always clean up
            db.session.rollback()
            log.error("provisioning instance %s failed: %s", instance_id, exc)
            inst = ProxmoxInstance.query.get(instance_id)
            if inst is not None:
                detail = str(exc)
                cleanup = "nothing was created in the hypervisor"
                if cloned and inst.vmid:
                    try:
                        destroy_exact(client or get_client(), inst.vmid, inst.name,
                                      inst.marker, inst.node)
                        cleanup = "the partly created VM %s was deleted" % inst.vmid
                    except Exception as cleanup_exc:  # noqa: BLE001
                        detail += " | cleanup did not delete anything: %s" % cleanup_exc
                        cleanup = "cleanup did NOT delete VM %s: %s" % (inst.vmid, cleanup_exc)
                _fail(inst, detail)
                events.record("start_failed", "Start failed: %s" % str(exc)[:200], level="error",
                              inst=inst, detail="Error: %s\nCleanup: %s\nException type: %s" % (
                                  exc, cleanup, type(exc).__name__))
        finally:
            db.session.remove()


# --------------------------------------------------------------------------
# Stop / renew / admin edits / reap
# --------------------------------------------------------------------------
def _claim(instance_id, from_status, to_status="stopping"):
    n = ProxmoxInstance.query.filter_by(id=instance_id, status=from_status).update(
        {"status": to_status, "updated_at": utcnow()}, synchronize_session=False)
    db.session.commit()
    return n == 1


def stop_instance(inst):
    """Begin stopping a running instance. Returns False if it is not running."""
    if inst.status == "provisioning":
        raise InstanceStateError("The machine is still starting. Wait a moment.")
    if not _claim(inst.id, "running"):
        return False
    app = current_app._get_current_object()
    threading.Thread(
        target=_destroy_in_context, args=(app, inst.id, "stopped"), daemon=True
    ).start()
    return True


def _destroy_in_context(app, instance_id, final_status):
    with app.app_context():
        try:
            destroy_instance(instance_id, final_status)
        finally:
            db.session.remove()


def destroy_instance(instance_id, final_status="stopped"):
    inst = ProxmoxInstance.query.get(instance_id)
    if inst is None:
        return
    try:
        if inst.vmid:
            destroy_exact(get_client(), inst.vmid, inst.name, inst.marker, inst.node)
        inst.status = final_status
        inst.active_key = None
        inst.ended_at = inst.ended_at or utcnow()
        if final_status == "stopped":
            inst.error = None
        db.session.commit()
        what = {"stopped": "Stopped and deleted", "expired": "Expired: stopped and deleted",
                "failed": "Cleaned up after a failed start"}.get(final_status, final_status)
        events.record("deleted" if final_status != "expired" else "expired",
                      "%s VM %s '%s'" % (what, inst.vmid, inst.name) if inst.vmid else what + " (no VM was created)",
                      inst=inst)
    except SafetyRefusal as exc:
        # Hypervisor no longer matches what we created. Never retry automatically.
        db.session.rollback()
        inst = ProxmoxInstance.query.get(instance_id)
        inst.status = "attention"
        inst.active_key = None
        inst.ended_at = inst.ended_at or utcnow()
        inst.cooldown_until = None   # not the student's doing: they may start a new machine now
        inst.error = str(exc)[:900]
        db.session.commit()
        events.record("delete_refused", "Did not delete VM %s: the hypervisor no longer matches what CTF created" % inst.vmid,
                      level="error", inst=inst, detail=str(exc))
    except Exception as exc:  # noqa: BLE001 - e.g. Hypervisor unreachable; reaper retries
        db.session.rollback()
        inst = ProxmoxInstance.query.get(instance_id)
        inst.status = "stopping"
        inst.error = "delete failed (will retry): %s" % exc
        db.session.commit()
        events.record("delete_retry", "Delete of VM %s failed, will retry: %s" % (inst.vmid, str(exc)[:150]),
                      level="warning", inst=inst, detail="%s: %s" % (type(exc).__name__, exc))


def renew_instance(inst, challenge):
    if inst.status != "running":
        raise InstanceStateError("Only a running machine can be extended.")
    if (inst.renewals or 0) >= (challenge.max_renewals or 0):
        raise InstanceStateError("You have used all extensions for this machine.")
    n = ProxmoxInstance.query.filter_by(
        id=inst.id, status="running", renewals=inst.renewals or 0
    ).update({
        "renewals": (inst.renewals or 0) + 1,
        "expires_at": inst.expires_at + timedelta(minutes=settings.renew_minutes),
        "updated_at": utcnow(),
    }, synchronize_session=False)
    db.session.commit()
    if n != 1:
        raise InstanceStateError("The machine changed state. Reload and try again.")
    db.session.refresh(inst)
    return inst


def admin_edit(inst, minutes_left=None, reset_extensions=False):
    """Admin: set the time left on a running machine and/or give back its extensions."""
    if inst.status != "running":
        raise InstanceStateError("Only a running machine can be edited.")
    changes = {"updated_at": utcnow()}
    if minutes_left is not None:
        changes["expires_at"] = utcnow() + timedelta(minutes=int(minutes_left))
    if reset_extensions:
        changes["renewals"] = 0
    n = ProxmoxInstance.query.filter_by(id=inst.id, status="running").update(
        changes, synchronize_session=False)
    db.session.commit()
    if n != 1:
        raise InstanceStateError("The machine changed state. Reload and try again.")
    db.session.refresh(inst)
    parts = []
    if minutes_left is not None:
        parts.append("time left set to %s min" % minutes_left)
    if reset_extensions:
        parts.append("extensions reset")
    events.record("admin_edit", "Admin edit: " + ", ".join(parts), inst=inst)
    return inst


def forget_instance(inst):
    """Admin: drop CTF's record only. The hypervisor is not touched."""
    if inst.status in ("provisioning",):
        raise InstanceStateError("Wait until the machine has finished starting.")
    inst.status = "forgotten"
    inst.active_key = None
    inst.ended_at = inst.ended_at or utcnow()
    inst.error = ((inst.error or "") + " | removed from CTF by an admin; hypervisor untouched").strip(" |")[:900]
    db.session.commit()
    events.record("forgotten", "Record removed from CTF by an admin; VM %s in the hypervisor was not touched" % inst.vmid,
                  level="warning", inst=inst)


def reap_once():
    """One pass of expiry/cleanup work. Safe to run in several workers at once."""
    now = utcnow()
    done = {"expired": 0, "stuck_provisioning": 0, "retried": 0}

    for inst in ProxmoxInstance.query.filter(
            ProxmoxInstance.status == "running",
            ProxmoxInstance.expires_at < now).all():
        if _claim(inst.id, "running"):
            set_cooldown(inst.id)
            destroy_instance(inst.id, "expired")
            done["expired"] += 1

    stale = now - timedelta(seconds=settings.provision_timeout * 2 + 60)
    for inst in ProxmoxInstance.query.filter(
            ProxmoxInstance.status == "provisioning",
            ProxmoxInstance.created_at < stale).all():
        if _claim(inst.id, "provisioning"):
            inst = ProxmoxInstance.query.get(inst.id)
            inst.error = "provisioning timed out"
            db.session.commit()
            events.record("start_timeout", "Start did not finish within %s s; cleaning up" % (
                settings.provision_timeout * 2 + 60), level="error", inst=inst)
            destroy_instance(inst.id, "failed")
            done["stuck_provisioning"] += 1

    retry_before = now - timedelta(seconds=90)
    for inst in ProxmoxInstance.query.filter(
            ProxmoxInstance.status == "stopping",
            ProxmoxInstance.updated_at < retry_before).all():
        # Claim the retry by bumping updated_at, so with several workers only one retries it.
        n = ProxmoxInstance.query.filter(
            ProxmoxInstance.id == inst.id, ProxmoxInstance.status == "stopping",
            ProxmoxInstance.updated_at < retry_before,
        ).update({"updated_at": now}, synchronize_session=False)
        db.session.commit()
        if n != 1:
            continue
        destroy_instance(inst.id, "stopped")
        done["retried"] += 1

    global _last_prune
    if time.time() - _last_prune > 3600:
        _last_prune = time.time()
        done["events_pruned"] = events.prune(settings.log_retention_days)
    return done


_last_prune = 0.0


# --------------------------------------------------------------------------
# Live view and orphans
# --------------------------------------------------------------------------
def live_state(instances):
    """Compare CTF's records with the hypervisor in one listing call. vmid -> short status text."""
    try:
        guests = {g["vmid"]: g for g in get_client().list_guests()}
    except Exception as exc:  # noqa: BLE001
        return {"_error": "Could not reach the hypervisor: %s" % exc}
    out = {}
    for inst in instances:
        if not inst.vmid:
            continue
        g = guests.get(inst.vmid)
        if g is None:
            out[inst.vmid] = "not in the hypervisor"
        elif g.get("name") != inst.name or g.get("pool") != settings.pool:
            out[inst.vmid] = "MISMATCH: VM %s is now %r in pool %r" % (inst.vmid, g.get("name"), g.get("pool"))
        else:
            out[inst.vmid] = g.get("status") or "unknown"
    return out


def find_orphans():
    """
    Guests in the pool that carry a CTF instance ID which CTF no longer tracks as live.
    Guests without a CTF instance ID (everything else in the pool) are never listed.
    """
    if not settings.pool:
        raise ProxmoxError("Pick a pool first")
    client = get_client()
    live = {i.marker for i in ProxmoxInstance.query.filter(
        ProxmoxInstance.status.in_(ACTIVE_STATUSES + ("attention",)),
        ProxmoxInstance.marker.isnot(None)).all()}
    prefix = settings.name_prefix + "-"
    out = []
    for g in client.list_guests():
        if g.get("pool") != settings.pool or g.get("template") or not g["name"].startswith(prefix):
            continue
        desc = (client.get_guest_config(g["type"], g["node"], g["vmid"]) or {}).get("description") or ""
        markers = MARKER_RE.findall(desc)
        if len(markers) != 1 or markers[0] in live:
            continue
        out.append({"vmid": g["vmid"], "name": g["name"], "node": g["node"],
                    "status": g.get("status"), "marker": markers[0]})
    return out


def delete_orphans(selected):
    """Delete exactly the orphans an admin picked from a scan, re-verifying each one."""
    live = {i.marker for i in ProxmoxInstance.query.filter(
        ProxmoxInstance.status.in_(ACTIVE_STATUSES + ("attention",)),
        ProxmoxInstance.marker.isnot(None)).all()}
    client = get_client()
    results = []
    for item in selected:
        entry = {"vmid": item.get("vmid"), "name": item.get("name"), "deleted": False, "error": None}
        try:
            vmid, name, marker, node = int(item["vmid"]), str(item["name"]), str(item["marker"]), str(item["node"])
            if marker in live:
                raise SafetyRefusal("VM %s belongs to a machine CTF is still tracking" % vmid)
            destroy_exact(client, vmid, name, marker, node)
            entry["deleted"] = True
            events.record("orphan_deleted", "Deleted leftover VM %s '%s' on %s" % (vmid, name, node),
                          vmid=vmid, node=node)
        except (KeyError, TypeError, ValueError):
            entry["error"] = "incomplete entry; scan again"
        except Exception as exc:  # noqa: BLE001
            entry["error"] = str(exc)
            events.record("orphan_refused", "Did not delete leftover VM %s" % item.get("vmid"),
                          level="error", detail=str(exc), vmid=item.get("vmid") if isinstance(item.get("vmid"), int) else None)
        results.append(entry)
    return results


def destroy_for_challenge(challenge_id):
    """Best-effort teardown when an admin deletes a challenge."""
    for inst in ProxmoxInstance.query.filter(
            ProxmoxInstance.challenge_id == challenge_id,
            ProxmoxInstance.status.in_(ACTIVE_STATUSES + ("attention",)),
            ProxmoxInstance.vmid.isnot(None)).all():
        try:
            destroy_exact(get_client(), inst.vmid, inst.name, inst.marker, inst.node)
            events.record("deleted", "Challenge deleted: removed VM %s '%s'" % (inst.vmid, inst.name), inst=inst)
        except Exception as exc:  # noqa: BLE001
            events.record("delete_refused", "Challenge deleted but VM %s was not removed" % inst.vmid,
                          level="error", inst=inst, detail=str(exc))


_reaper_started = False


def start_reaper(app):
    global _reaper_started
    if _reaper_started or not settings.reaper_enabled:
        return
    _reaper_started = True

    def loop():
        while True:
            time.sleep(settings.reaper_interval)
            try:
                with app.app_context():
                    reap_once()
                    db.session.remove()
            except Exception as exc:  # noqa: BLE001
                log.error("reaper pass failed: %s", exc)

    threading.Thread(target=loop, name="proxmox-reaper", daemon=True).start()
