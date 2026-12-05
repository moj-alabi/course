from flask import Blueprint, jsonify, render_template, request, session

from CTFd.models import db
from CTFd.utils.challenges import get_solve_ids_for_user_id
from CTFd.utils.config import is_teams_mode
from CTFd.utils.decorators import (
    admins_only,
    authed_only,
    during_ctf_time_only,
    ratelimit,
    require_verified_emails,
)
from CTFd.utils.user import get_current_user, is_admin

from CTFd.models import Users
from CTFd.utils import set_config

from . import config as cfg
from . import events
from . import service
from .client import ProxmoxError, client_from, get_client
from .config import settings
from .models import ACTIVE_STATUSES, ProxmoxChallenge, ProxmoxEvent, ProxmoxInstance

bp = Blueprint(
    "atlas", __name__,
    url_prefix="/plugins/atlas", template_folder="templates")


def _error(message, code=400, **extra):
    return jsonify(dict(extra, success=False, error=message)), code


def _ok(**payload):
    payload["success"] = True
    return jsonify(payload)


def _challenge_for(user, challenge_id):
    """Load a challenge this user is allowed to see, or return (None, error)."""
    chal = ProxmoxChallenge.query.filter_by(id=challenge_id).first()
    if chal is None or (chal.state != "visible" and not is_admin()):
        return None, _error("Challenge not found", 404)
    prereqs = (chal.requirements or {}).get("prerequisites", [])
    if prereqs and not is_admin() and not set(prereqs) <= get_solve_ids_for_user_id(user.id):
        return None, _error("Challenge not found", 404)
    if is_teams_mode() and user.team_id is None:
        return None, _error("Join or create a team first.", 403)
    return chal, None


def _can_stop(inst, user):
    """Only the user who started a machine, or an admin, may stop it."""
    return inst is not None and (is_admin() or inst.user_id == user.id)


def _with_owner(data, inst, user):
    if data is None or inst is None:
        return data
    starter = Users.query.filter_by(id=inst.user_id).first()
    data["started_by"] = starter.name if starter else None
    data["started_by_me"] = inst.user_id == user.id
    data["can_stop"] = _can_stop(inst, user)
    return data


def _challenge_id():
    data = request.get_json(silent=True) or {}
    try:
        return int(data.get("challenge_id"))
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------------
# User API
# ----------------------------------------------------------------------------
@bp.route("/api/status/<int:challenge_id>", methods=["GET"])
@authed_only
def status(challenge_id):
    user = get_current_user()
    chal, err = _challenge_for(user, challenge_id)
    if err:
        return err
    inst = service.get_active(user.account_id, chal.id)
    if inst is None:  # show the most recent failure so the user sees why
        inst = (ProxmoxInstance.query
                .filter_by(account_id=user.account_id, challenge_id=chal.id,
                           status="failed")
                .order_by(ProxmoxInstance.id.desc()).first())
        if inst is not None and (service.utcnow() - inst.updated_at).total_seconds() > 600:
            inst = None
    cooldown = 0 if (inst is not None and inst.is_active) or is_admin() else \
        service.cooldown_left(user.account_id, chal.id)
    return _ok(instance=_with_owner(service.serialize(inst, chal), inst, user),
               cooldown_seconds=cooldown, limits={
        "max_active": settings.max_active_per_account, "cooldown_minutes": settings.cooldown_minutes,
        "ttl_minutes": chal.ttl_minutes, "max_renewals": chal.max_renewals,
        "renew_minutes": settings.renew_minutes})


@bp.route("/api/start", methods=["POST"])
@authed_only
@during_ctf_time_only
@require_verified_emails
@ratelimit(method="POST", limit=10, interval=60)
def start():
    user = get_current_user()
    chal, err = _challenge_for(user, _challenge_id())
    if err:
        return err
    if settings.problems():
        events.record("start_refused", "Start refused: plugin not configured", level="error", challenge=chal,
                      user=user, detail="; ".join(settings.problems()))
        return _error("Machines are not available right now. Tell an organiser.", 503)
    try:
        inst, created = service.start_instance(user, user.account_id, chal, ignore_cooldown=is_admin())
    except service.CooldownError as exc:
        events.record("start_refused", "Start refused: waiting period, %d s left" % exc.seconds,
                      challenge=chal, user=user)
        return _error(str(exc), 429, cooldown_seconds=exc.seconds)
    except service.QuotaError as exc:
        events.record("start_refused", "Start refused: %s" % exc, level="warning", challenge=chal, user=user)
        return _error(str(exc), 429)
    return _ok(created=created, instance=_with_owner(service.serialize(inst, chal), inst, user))


@bp.route("/api/stop", methods=["POST"])
@authed_only
@ratelimit(method="POST", limit=20, interval=60)
def stop():
    user = get_current_user()
    chal, err = _challenge_for(user, _challenge_id())
    if err:
        return err
    inst = service.get_active(user.account_id, chal.id)
    if inst is None:
        return _error("You have no running machine for this challenge.", 404)
    if not _can_stop(inst, user):
        events.record("stop_denied", "%s tried to stop a machine started by a teammate" % user.name,
                      level="warning", inst=inst)
        return _error("Only the teammate who started this machine, or an organiser, can stop it.", 403)
    # Waiting period starts now (set before the delete runs, so a refused delete can clear it).
    cooling = inst.status == "running" and not is_admin()
    if cooling:
        service.set_cooldown(inst.id)
    try:
        events.record("stop_requested", "Stop requested", inst=inst)
        stopped = service.stop_instance(inst)
    except service.InstanceStateError as exc:
        stopped, error = False, str(exc)
    else:
        error = "The machine is already stopping."
    if not stopped:
        if cooling:
            service.clear_cooldown_of(inst.id)
        return _error(error, 409)
    db.session.refresh(inst)
    return _ok(instance=_with_owner(service.serialize(inst, chal), inst, user))


@bp.route("/api/renew", methods=["POST"])
@authed_only
@during_ctf_time_only
@ratelimit(method="POST", limit=20, interval=60)
def renew():
    user = get_current_user()
    chal, err = _challenge_for(user, _challenge_id())
    if err:
        return err
    inst = service.get_active(user.account_id, chal.id)
    if inst is None:
        return _error("You have no running machine for this challenge.", 404)
    try:
        inst = service.renew_instance(inst, chal)
    except service.InstanceStateError as exc:
        return _error(str(exc), 409)
    events.record("extended", "Extended by %s min (%s of %s extensions used)" % (
        settings.renew_minutes, inst.renewals, chal.max_renewals), inst=inst)
    return _ok(instance=_with_owner(service.serialize(inst, chal), inst, user))


# ----------------------------------------------------------------------------
# Admin
# ----------------------------------------------------------------------------
def _version():
    from . import __version__
    return __version__


@bp.route("/admin", methods=["GET"])
@admins_only
def admin_console():
    return render_template(
        "plugins/atlas/templates/atlas_admin.html", nonce=session.get("nonce"), version=_version(),
        problems=settings.problems(), provider=settings.provider,
        pool=settings.pool, prefix=settings.name_prefix,
        max_per_account=settings.max_active_per_account,
        max_total=settings.max_active_total)


@bp.route("/v/<version>/<any(create, update, view):name>.js", methods=["GET"])
def versioned_asset(version, name):
    """Challenge editor and view scripts under a path that changes with their content."""
    import os
    from flask import send_from_directory
    resp = send_from_directory(os.path.join(os.path.dirname(__file__), "assets"), name + ".js",
                               mimetype="application/javascript", max_age=86400 * 30)
    return resp


@bp.route("/admin/brand.js", methods=["GET"])
@admins_only
def admin_brand_js():
    """Replaces the hard-coded "CTF" in the admin top bar with "<event name> Admin"."""
    import json
    from flask import Response
    from CTFd.utils import get_config
    name = (get_config("ctf_name") or "").strip()
    label = "%s Admin" % name if name and name.lower() != "ctfd" else "CTF Admin"
    js = ("window.ATLAS_TZ=%s;" % json.dumps(cfg.get("display_timezone") or "UTC")) + ("(function(){function go(){var b=document.querySelector('nav .navbar-brand');"
          "if(b){b.textContent=%s;b.title=%s;b.classList.add('lab-brand');}}"
          "if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',go);else go();})();"
          % (json.dumps(label), json.dumps("Back to the site")))
    return Response(js, mimetype="application/javascript", headers={"Cache-Control": "private, max-age=300"})


# ----------------------------------------------------------------------------
# Rankings and player insights
# ----------------------------------------------------------------------------
RANKING_VIEWS = ("global", "players", "teams", "institutions", "countries")


def _scores_allowed():
    from CTFd.utils.config.visibility import accounts_visible, scores_visible
    return is_admin() or (scores_visible() and accounts_visible())


@bp.route("/api/rankings", methods=["GET"])
def api_rankings():
    from . import insights
    if not _scores_allowed():
        return _error("Rankings are not available.", 403)
    view = request.args.get("view", "global")
    if view not in RANKING_VIEWS:
        return _error("Unknown view.")
    return _ok(view=view, teams_mode=insights.teams_mode(), rows=insights.rankings(view, admin=is_admin()))


@bp.route("/api/insights/<kind>/<int:account_id>", methods=["GET"])
@bp.route("/api/insights/me", methods=["GET"], defaults={"kind": "me", "account_id": 0})
def api_insights(kind, account_id):
    from . import insights
    user = get_current_user()
    if kind == "me":
        if user is None:
            return _error("Log in first.", 403)
        if insights.teams_mode() and user.team_id:
            kind, account_id = "team", user.team_id
        else:
            kind, account_id = "user", user.id
    if kind not in ("user", "team"):
        return _error("Unknown account type.", 404)
    from CTFd.models import Teams
    acct = (Teams if kind == "team" else Users).query.get(account_id)
    own = user is not None and ((kind == "user" and user.id == account_id) or (kind == "team" and user.team_id == account_id))
    if acct is None or ((acct.hidden or acct.banned) and not (is_admin() or own)):
        return _error("Not found.", 404)
    if not (own or _scores_allowed()):
        return _error("Profiles are not available.", 403)
    data = insights.account_insights(kind, account_id, admin=is_admin())
    return _ok(kind=kind, id=account_id, name=acct.name, **data)


# ----------------------------------------------------------------------------
# Challenge art (small picture next to the challenge name)
# ----------------------------------------------------------------------------
ART_MAX_BYTES = 512 * 1024


def _art_mime(data):
    """Only real raster images are accepted (no SVG: it can carry scripts)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def art_version(challenge_id):
    from .models import AtlasArt
    a = AtlasArt.query.get(challenge_id)
    return int(a.updated_at.timestamp()) if a and a.updated_at else (1 if a else 0)


@bp.route("/api/art/<int:challenge_id>", methods=["GET"])
@authed_only
def challenge_art(challenge_id):
    from flask import Response
    from .models import AtlasArt
    chal, err = _challenge_for(get_current_user(), challenge_id)
    if err:
        return err
    a = AtlasArt.query.get(chal.id)
    if a is None:
        return _error("No art", 404)
    return Response(a.data, mimetype=a.mime, headers={
        "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'"})


@bp.route("/admin/art/<int:challenge_id>", methods=["POST"])
@admins_only
def admin_art_upload(challenge_id):
    from .models import AtlasArt
    chal = ProxmoxChallenge.query.get_or_404(challenge_id)
    f = request.files.get("file")
    if f is None or not f.filename:
        return _error("Choose an image.")
    data = f.read(ART_MAX_BYTES + 1)
    if len(data) > ART_MAX_BYTES:
        return _error("The image is larger than %d KB." % (ART_MAX_BYTES // 1024))
    mime = _art_mime(data)
    if mime is None:
        return _error("Use a PNG, JPEG, GIF or WebP image.")
    a = AtlasArt.query.get(chal.id)
    if a is None:
        a = AtlasArt(challenge_id=chal.id, mime=mime, data=data)
        db.session.add(a)
    else:
        a.mime, a.data, a.updated_at = mime, data, service.utcnow()
    db.session.commit()
    events.record("art_uploaded", "Challenge art uploaded (%d KB)" % max(1, len(data) // 1024), challenge=chal)
    return _ok(version=art_version(chal.id))


@bp.route("/admin/art/<int:challenge_id>/delete", methods=["POST"])
@admins_only
def admin_art_delete(challenge_id):
    from .models import AtlasArt
    AtlasArt.query.filter_by(challenge_id=challenge_id).delete()
    db.session.commit()
    return _ok()


# ----------------------------------------------------------------------------
# VPN configuration file (one shared file, uploaded by an admin, downloaded by players)
# ----------------------------------------------------------------------------
VPN_MAX_BYTES = 256 * 1024
VPN_EXTENSIONS = (".ovpn", ".conf", ".zip", ".txt")


def vpn_info():
    from CTFd.utils import get_config
    name = get_config("atlas_vpn_name")
    if not name or not get_config("atlas_vpn_data"):
        return None
    return {"name": name, "size": int(get_config("atlas_vpn_size") or 0),
            "uploaded": get_config("atlas_vpn_uploaded")}


@bp.route("/admin/vpn", methods=["POST"])
@admins_only
def admin_vpn_upload():
    import base64
    import os
    from CTFd.utils import set_config
    f = request.files.get("file")
    if f is None or not f.filename:
        return _error("Choose a file.")
    name = os.path.basename(f.filename.replace("\\", "/")).strip()
    name = "".join(c for c in name if c.isalnum() or c in "._- ")[:80] or "lab-vpn.ovpn"
    if not name.lower().endswith(VPN_EXTENSIONS):
        return _error("Use a VPN configuration file: %s" % ", ".join(VPN_EXTENSIONS))
    data = f.read(VPN_MAX_BYTES + 1)
    if not data:
        return _error("The file is empty.")
    if len(data) > VPN_MAX_BYTES:
        return _error("The file is larger than %d KB." % (VPN_MAX_BYTES // 1024))
    set_config("atlas_vpn_data", base64.b64encode(data).decode())
    set_config("atlas_vpn_name", name)
    set_config("atlas_vpn_size", str(len(data)))
    set_config("atlas_vpn_uploaded", service.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"))
    events.record("vpn_uploaded", "VPN configuration uploaded: %s (%d bytes)" % (name, len(data)), level="warning")
    return _ok(vpn=vpn_info())


@bp.route("/admin/vpn/delete", methods=["POST"])
@admins_only
def admin_vpn_delete():
    from CTFd.utils import set_config
    for key in ("atlas_vpn_data", "atlas_vpn_name", "atlas_vpn_size", "atlas_vpn_uploaded"):
        set_config(key, None)
    events.record("vpn_deleted", "VPN configuration removed", level="warning")
    return _ok()


@bp.route("/api/vpn", methods=["GET"])
@authed_only
def player_vpn_download():
    """The lab VPN configuration, for logged-in players only."""
    import base64
    from flask import Response
    from CTFd.utils import get_config
    info = vpn_info()
    if info is None:
        return _error("No VPN configuration has been uploaded yet.", 404)
    data = base64.b64decode(get_config("atlas_vpn_data"))
    events.record("vpn_downloaded", "VPN configuration downloaded", user=get_current_user())
    return Response(data, mimetype="application/octet-stream", headers={
        "Content-Disposition": 'attachment; filename="%s"' % info["name"],
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@bp.route("/admin/templates", methods=["GET"])
@admins_only
def admin_templates():
    """Templates the challenge editor can choose from (read live from the hypervisor)."""
    problems = settings.problems()
    if problems:
        return jsonify({"success": False, "error": " ".join(problems), "templates": []})
    try:
        templates = get_client().list_templates()
    except ProxmoxError as exc:
        return jsonify({"success": False, "error": str(exc), "templates": []})
    return jsonify({"success": True, "templates": [
        {"type": t["type"], "node": t["node"], "vmid": t["vmid"], "name": t["name"]}
        for t in templates]})


@bp.route("/admin/instances", methods=["GET"])
@admins_only
def admin_instances():
    """Machines with who started them and what the hypervisor currently reports for each."""
    scope = request.args.get("scope", "active")
    q = (request.args.get("q") or "").strip().lower()[:100]
    query = ProxmoxInstance.query
    if scope == "active":   # also lists machines whose owner is still in the waiting period
        query = query.filter(db.or_(
            ProxmoxInstance.status.in_(ACTIVE_STATUSES + ("attention",)),
            ProxmoxInstance.cooldown_until > service.utcnow()))
    since, until = _date_range(request.args)
    if since:
        query = query.filter(ProxmoxInstance.created_at >= since)
    if until:
        query = query.filter(ProxmoxInstance.created_at < until)
    rows = query.order_by(ProxmoxInstance.id.desc()).limit(500).all()

    users = {u.id: u for u in Users.query.filter(Users.id.in_({r.user_id for r in rows} or {0})).all()}
    from CTFd.models import Teams
    team_ids = {u.team_id for u in users.values() if u.team_id}
    teams = {t.id: t for t in Teams.query.filter(Teams.id.in_(team_ids or {0})).all()}
    chals = {c.id: c for c in ProxmoxChallenge.query.filter(
        ProxmoxChallenge.id.in_({r.challenge_id for r in rows} or {0})).all()}
    live = service.live_state([r for r in rows if r.status in ACTIVE_STATUSES + ("attention",)])

    out = []
    for inst in rows:
        chal = chals.get(inst.challenge_id)
        if chal is None:
            continue
        u = users.get(inst.user_id)
        t = teams.get(u.team_id) if u and u.team_id else None
        item = dict(service.serialize(inst, chal, admin=True),
                    challenge_name=chal.name,
                    started_by=u.name if u else None,
                    started_by_email=u.email if u else None,
                    team_name=t.name if t else None,
                    live=live.get(inst.vmid) if inst.vmid else None)
        hay = " ".join(str(x or "") for x in (item["challenge_name"], item["started_by"],
                                              item["team_name"], inst.name, inst.vmid, inst.ip)).lower()
        if q and q not in hay:
            continue
        out.append(item)
    counts = {
        "running": ProxmoxInstance.query.filter_by(status="running").count(),
        "starting": ProxmoxInstance.query.filter_by(status="provisioning").count(),
        "stopping": ProxmoxInstance.query.filter_by(status="stopping").count(),
        "attention": ProxmoxInstance.query.filter_by(status="attention").count(),
        "cooldown": ProxmoxInstance.query.filter(ProxmoxInstance.cooldown_until > service.utcnow()).count(),
    }
    return jsonify({"success": True, "instances": out, "counts": counts,
                    "hypervisor_error": live.get("_error")})


def _admin_delete(inst):
    """Delete one machine for an admin. Always goes through the exact-match check."""
    events.record("admin_delete", "Admin asked to delete VM %s '%s'" % (inst.vmid, inst.name), inst=inst)
    if inst.status == "running":
        if service.stop_instance(inst):
            return "stopping"
    elif inst.status in ("provisioning", "stopping", "attention"):
        service._claim(inst.id, inst.status)
        service.destroy_instance(inst.id, "stopped")
    db.session.expire_all()
    return ProxmoxInstance.query.get(inst.id).status


@bp.route("/admin/instances/<int:instance_id>/stop", methods=["POST"])
@admins_only
def admin_stop(instance_id):
    inst = ProxmoxInstance.query.get_or_404(instance_id)
    status = _admin_delete(inst)
    inst = ProxmoxInstance.query.get(instance_id)
    return _ok(status=status, detail=inst.error if status == "attention" else None)


@bp.route("/admin/instances/<int:instance_id>/clear-cooldown", methods=["POST"])
@admins_only
def admin_clear_cooldown(instance_id):
    """Admin override: let this user/team start this challenge's machine again right away."""
    inst = ProxmoxInstance.query.get_or_404(instance_id)
    n = service.clear_cooldown(inst.account_id, inst.challenge_id)
    events.record("cooldown_cleared", "Admin lifted the waiting period; the user can start a new machine now",
                  inst=inst)
    return _ok(cleared=n)


@bp.route("/admin/instances/bulk-stop", methods=["POST"])
@admins_only
def admin_bulk_stop():
    ids = (request.get_json(silent=True) or {}).get("ids") or []
    try:
        ids = sorted({int(i) for i in ids})[:200]
    except (TypeError, ValueError):
        return _error("ids must be a list of numbers")
    results = []
    for inst in ProxmoxInstance.query.filter(ProxmoxInstance.id.in_(ids or [0])).all():
        status = _admin_delete(inst)
        results.append({"id": inst.id, "status": status})
    return _ok(results=results)


@bp.route("/admin/instances/<int:instance_id>/edit", methods=["POST"])
@admins_only
def admin_edit(instance_id):
    inst = ProxmoxInstance.query.get_or_404(instance_id)
    data = request.get_json(silent=True) or {}
    minutes = data.get("minutes_left")
    if minutes in ("", None):
        minutes = None
    else:
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            return _error("Time left must be a whole number of minutes.")
        if not 1 <= minutes <= 10080:
            return _error("Time left must be between 1 and 10080 minutes (7 days).")
    reset = bool(data.get("reset_extensions"))
    if minutes is None and not reset:
        return _error("Nothing to change.")
    try:
        inst = service.admin_edit(inst, minutes_left=minutes, reset_extensions=reset)
    except service.InstanceStateError as exc:
        return _error(str(exc), 409)
    chal = ProxmoxChallenge.query.get(inst.challenge_id)
    return _ok(instance=service.serialize(inst, chal, admin=True))


@bp.route("/admin/instances/<int:instance_id>/forget", methods=["POST"])
@admins_only
def admin_forget(instance_id):
    """Drop CTF's record without touching the hypervisor (for machines already removed by hand)."""
    inst = ProxmoxInstance.query.get_or_404(instance_id)
    if inst.status == "running":
        return _error("Stop it instead. Removing a running machine from CTF would leave it running in the hypervisor.", 409)
    try:
        service.forget_instance(inst)
    except service.InstanceStateError as exc:
        return _error(str(exc), 409)
    return _ok()


@bp.route("/admin/orphans/scan", methods=["POST"])
@admins_only
def admin_orphans_scan():
    try:
        return _ok(orphans=service.find_orphans())
    except ProxmoxError as exc:
        return _error(str(exc), 400)


@bp.route("/admin/orphans/delete", methods=["POST"])
@admins_only
def admin_orphans_delete():
    items = (request.get_json(silent=True) or {}).get("items") or []
    if not isinstance(items, list) or not items:
        return _error("Pick at least one machine from a scan.")
    try:
        return _ok(results=service.delete_orphans(items[:200]))
    except ProxmoxError as exc:
        return _error(str(exc), 400)


# ----------------------------------------------------------------------------
# Admin: settings
# ----------------------------------------------------------------------------
def _settings_payload():
    out = {}
    for field, (kind, default) in cfg.FIELDS.items():
        src = cfg.source(field)
        entry = {"source": src, "env": cfg.env_name(field)}
        if kind == "secret":
            entry["is_set"] = bool(cfg.get(field))   # never send the secret itself
        else:
            value = cfg.get(field)
            entry["value"] = "" if value is None else value
        out[field] = entry
    return out


@bp.route("/admin/settings", methods=["GET"])
@admins_only
def admin_settings():
    return _ok(settings=_settings_payload(), problems=settings.problems(),
               provider=settings.provider, vpn=vpn_info())


@bp.route("/admin/settings", methods=["POST"])
@admins_only
def admin_settings_save():
    data = request.get_json(silent=True) or {}
    clean, errors = {}, {}
    for field, (kind, _default) in cfg.FIELDS.items():
        if field not in data:
            continue
        if cfg.source(field) == "env":
            continue  # pinned by the environment; the panel cannot change it
        if kind == "secret" and str(data.get(field) or "").strip() == "":
            continue  # blank secret = keep the saved one
        value, err = cfg.validate(field, data.get(field))
        if err:
            errors[field] = err
        else:
            clean[field] = value
    for field, (kind, _default) in cfg.FIELDS.items():
        if kind == "secret" and data.get("clear_" + field) and cfg.source(field) != "env":
            clean[field] = ""

    def effective(field):
        if field in clean:
            return int(clean[field] or 0)
        return int(cfg.get(field) or 0)
    vmin, vmax = effective("vmid_min"), effective("vmid_max")
    if vmin and vmax and vmin >= vmax:
        errors["vmid_max"] = "must be higher than the minimum"

    # Running machines are only ever deleted if they match the pool and name prefix,
    # so changing either while machines exist would strand them.
    active = ProxmoxInstance.query.filter(ProxmoxInstance.status.in_(ACTIVE_STATUSES)).count()
    if active:
        for field in ("pool", "name_prefix"):
            if field in clean and clean[field] != (cfg.get(field) or ""):
                errors[field] = ("%d machine(s) are running. Stop them before changing this, "
                                 "or they could not be cleaned up." % active)
    if errors:
        return jsonify({"success": False, "errors": errors}), 400

    for field, value in clean.items():
        if cfg.FIELDS[field][0] == "secret" and value:
            value = cfg.encrypt(value)
        set_config(cfg.DB_PREFIX + field, value)
    if clean:
        shown = ["%s=%s" % (f, "(changed)" if cfg.FIELDS[f][0] == "secret" else (v if v != "" else "(cleared)"))
                 for f, v in sorted(clean.items())]
        events.record("settings_changed", "Settings changed: " + ", ".join(sorted(clean)), detail="\n".join(shown))
        from . import notify
        notify.settings_changed(getattr(get_current_user(), "name", "admin"), sorted(clean))
    return _ok(settings=_settings_payload(), problems=settings.problems(),
               saved=sorted(clean))


@bp.route("/admin/test-connection", methods=["POST"])
@admins_only
@ratelimit(method="POST", limit=20, interval=60)
def admin_test_connection():
    """Check credentials (saved or just typed) and list the pools they can see."""
    data = request.get_json(silent=True) or {}

    def pick(field):
        if cfg.source(field) == "env":
            return cfg.get(field)
        typed = str(data.get(field) or "").strip()
        if cfg.FIELDS[field][0] == "secret":
            return typed or cfg.get(field)
        return typed if field in data else cfg.get(field)

    errors = {}
    values = {}
    for field in ("url", "token_id", "token_secret", "ca_bundle"):
        raw = pick(field)
        if raw:
            value, err = cfg.validate(field, raw)
            if err:
                errors[field] = err
            values[field] = value
    if errors:
        return jsonify({"success": False, "errors": errors}), 400
    verify = pick("verify_tls")
    verify = verify if isinstance(verify, bool) else str(verify).lower() in ("1", "true", "yes", "on")
    try:
        client = client_from(values.get("url"), values.get("token_id"), values.get("token_secret"),
                             verify_tls=verify, ca_bundle=values.get("ca_bundle") or None)
        version = client.version()
        pools = client.list_pools()
    except ProxmoxError as exc:
        events.record("connection_failed", "Connection test failed for %s" % values.get("url"),
                      level="warning", detail=str(exc))
        return jsonify({"success": False, "error": str(exc)}), 400
    return _ok(version=version, pools=pools)


# ----------------------------------------------------------------------------
# Admin: event log
# ----------------------------------------------------------------------------
def _date_range(args):
    """from=YYYY-MM-DD, to=YYYY-MM-DD (both days included; UTC) -> (since, until) datetimes or None."""
    from datetime import datetime, timedelta
    out = []
    for key, add in (("from", 0), ("to", 1)):
        v = (args.get(key) or "").strip()[:10]
        try:
            out.append(datetime.strptime(v, "%Y-%m-%d") + timedelta(days=add) if v else None)
        except ValueError:
            out.append(None)
    return out[0], out[1]


def _filters(args):
    since, until = _date_range(args)
    seen, _ = _date_range({"from": args.get("seen_from")})
    out = {"since": since, "until": until, "seen_since": seen}
    for k in ("user", "challenge", "ip", "kind", "country", "institution", "status", "type", "q", "category"):
        out[k] = (args.get(k) or "").strip()[:100] or None
    return out


def _event_query():
    a = request.args
    q = ProxmoxEvent.query
    if a.get("level") in events.LEVELS:
        q = q.filter(ProxmoxEvent.level == a["level"])
    if a.get("min_level") == "warning":
        q = q.filter(ProxmoxEvent.level.in_(("warning", "error")))
    if a.get("action"):
        q = q.filter(ProxmoxEvent.action == a["action"][:32])
    for field in ("challenge_id", "instance_id", "user_id", "vmid"):
        if a.get(field):
            try:
                q = q.filter(getattr(ProxmoxEvent, field) == int(a[field]))
            except ValueError:
                pass
    since, until = _date_range(a)
    if since:
        q = q.filter(ProxmoxEvent.created_at >= since)
    if until:
        q = q.filter(ProxmoxEvent.created_at < until)
    for arg, cols in (("user", (ProxmoxEvent.user_name, ProxmoxEvent.actor_name, ProxmoxEvent.team_name)),
                      ("ip", (ProxmoxEvent.actor_ip,)), ("challenge", (ProxmoxEvent.challenge_name,))):
        val = (a.get(arg) or "").strip()[:100].replace("%", "").replace("_", "")
        if val:
            q = q.filter(db.or_(*[c.ilike("%" + val + "%") for c in cols]))
    text_q = (a.get("q") or "").strip()[:100]
    if text_q:
        like = "%" + text_q.replace("%", "").replace("_", "") + "%"
        q = q.filter(db.or_(ProxmoxEvent.message.ilike(like), ProxmoxEvent.detail.ilike(like),
                            ProxmoxEvent.user_name.ilike(like), ProxmoxEvent.team_name.ilike(like),
                            ProxmoxEvent.challenge_name.ilike(like), ProxmoxEvent.actor_name.ilike(like),
                            ProxmoxEvent.actor_ip.ilike(like)))
    return q.order_by(ProxmoxEvent.id.desc())


def _event_dict(e):
    return {
        "id": e.id, "time": service._iso(e.created_at), "level": e.level, "action": e.action,
        "message": e.message, "detail": e.detail,
        "actor_kind": e.actor_kind, "actor_name": e.actor_name, "actor_ip": e.actor_ip,
        "user_id": e.user_id, "user_name": e.user_name, "team_name": e.team_name,
        "challenge_id": e.challenge_id, "challenge_name": e.challenge_name,
        "instance_id": e.instance_id, "vmid": e.vmid, "node": e.node,
    }


@bp.route("/admin/events", methods=["GET"])
@admins_only
def admin_events():
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    try:
        per = int(request.args.get("per_page", 25))
    except ValueError:
        per = 25
    per = per if per in (25, 50, 100) else 25
    q = _event_query()
    total = q.count()
    rows = q.offset((page - 1) * per).limit(per).all()
    actions = [a for (a,) in db.session.query(ProxmoxEvent.action).distinct().order_by(ProxmoxEvent.action).all()]
    chals = db.session.query(ProxmoxEvent.challenge_id, ProxmoxEvent.challenge_name).filter(
        ProxmoxEvent.challenge_id.isnot(None)).distinct().all()
    counts = {lvl: ProxmoxEvent.query.filter_by(level=lvl).count() for lvl in events.LEVELS}
    return jsonify({"success": True, "events": [_event_dict(e) for e in rows], "total": total,
                    "page": page, "pages": max(1, (total + per - 1) // per), "per_page": per, "actions": actions,
                    "challenges": sorted({(c, n) for c, n in chals if n}, key=lambda x: x[1]),
                    "counts": counts, "retention_days": settings.log_retention_days})


@bp.route("/admin/events.csv", methods=["GET"])
@admins_only
def admin_events_csv():
    import csv
    import io
    from flask import Response

    def cell(v):
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v   # no spreadsheet formulas

    cols = ["id", "time", "level", "action", "message", "user_name", "team_name", "challenge_name",
            "instance_id", "vmid", "node", "actor_kind", "actor_name", "actor_ip", "detail"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for e in _event_query().limit(20000).all():
        d = _event_dict(e)
        w.writerow([cell(d[c]) for c in cols])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=proxmox-events.csv"})


# ----------------------------------------------------------------------------
# Questions
# ----------------------------------------------------------------------------
from CTFd.models import Hints, Unlocks  # noqa: E402
from CTFd.utils.user import get_current_team  # noqa: E402

from . import questions as qmod  # noqa: E402
from .models import AtlasQuestion  # noqa: E402


@bp.route("/api/questions/<int:challenge_id>", methods=["GET"])
@authed_only
def student_questions(challenge_id):
    user = get_current_user()
    chal, err = _challenge_for(user, challenge_id)
    if err:
        return err
    items = qmod.student_view(chal.id, user.account_id, user)
    return _ok(questions=items, earned=sum(q["points"] for q in items if q["solved"]),
               available=sum(q["points"] for q in items))


@bp.route("/api/progress/<int:challenge_id>", methods=["GET"])
@authed_only
def student_progress(challenge_id):
    """Who answered how many questions of this challenge, and who found the flag."""
    from CTFd.utils.config.visibility import scores_visible
    user = get_current_user()
    chal, err = _challenge_for(user, challenge_id)
    if err:
        return err
    me = user.account_id
    rows = qmod.progress([chal.id], include_hidden=is_admin())
    if not scores_visible() and not is_admin():
        rows = [r for r in rows if r["account_id"] == me]
    mine = next((r for r in rows if r["account_id"] == me), None)
    for r in rows:
        r["me"] = r["account_id"] == me
    return _ok(rows=rows, me=mine, questions=len(qmod.for_challenge(chal.id)),
               total=qmod.points_for(chal)["total"])


@bp.route("/admin/progress", methods=["GET"])
@admins_only
def admin_progress():
    """Question and flag progress of every account across ATLAS challenges."""
    cid = request.args.get("challenge_id", type=int)
    ids = [cid] if cid else [c.id for c in ProxmoxChallenge.query.all()]
    rows = qmod.progress(ids, include_hidden=True)
    chals = [{"id": c.id, "name": c.name} for c in ProxmoxChallenge.query.order_by(ProxmoxChallenge.name).all()]
    return _ok(rows=rows, challenges=chals)


@bp.route("/admin/progress.csv", methods=["GET"])
@admins_only
def admin_progress_csv():
    import csv
    import io
    from flask import Response
    cid = request.args.get("challenge_id", type=int)
    ids = [cid] if cid else [c.id for c in ProxmoxChallenge.query.all()]
    cols = ["challenge_name", "name", "answered", "questions", "question_points", "flag", "earned", "total", "percent", "last"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in qmod.progress(ids, include_hidden=True):
        w.writerow([("'" + str(r[c])) if str(r[c])[:1] in ("=", "+", "-", "@") else r[c] for c in cols])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=atlas-progress.csv"})


@bp.route("/api/questions/<int:question_id>/answer", methods=["POST"])
@authed_only
@during_ctf_time_only
@require_verified_emails
@ratelimit(method="POST", limit=30, interval=60)
def student_answer(question_id):
    user = get_current_user()
    q = AtlasQuestion.query.get(question_id)
    if q is None:
        return _error("Question not found", 404)
    chal, err = _challenge_for(user, q.challenge_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    try:
        result = qmod.answer(q, chal, user, get_current_team(), data.get("answer"))
    except qmod.QuestionError as exc:
        return _error(str(exc), 400)
    if result.get("correct") and not result.get("already"):
        from . import notify
        number = [x.id for x in qmod.for_challenge(chal.id)].index(q.id) + 1
        notify.question(user, chal, number, result.get("points") or 0)
    return _ok(**result)


@bp.route("/admin/questions/<int:challenge_id>", methods=["GET"])
@admins_only
def admin_questions(challenge_id):
    ProxmoxChallenge.query.get_or_404(challenge_id)
    hints = [{"id": h.id, "number": n, "cost": h.cost or 0, "preview": (h.content or "")[:80]}
             for n, h in enumerate(qmod.challenge_hints(challenge_id), start=1)]
    return _ok(questions=[qmod.admin_view(q) for q in qmod.for_challenge(challenge_id)], hints=hints)


@bp.route("/admin/questions/<int:challenge_id>", methods=["POST"])
@admins_only
def admin_question_create(challenge_id):
    chal = ProxmoxChallenge.query.get_or_404(challenge_id)
    try:
        values = qmod.clean(request.get_json(silent=True) or {})
        qmod.check_hint_ids(chal.id, (request.get_json(silent=True) or {}).get("hint_ids"))
    except qmod.QuestionError as exc:
        return _error(str(exc), 400)
    last = db.session.query(db.func.max(AtlasQuestion.position)).filter_by(challenge_id=chal.id).scalar()
    q = AtlasQuestion(challenge_id=chal.id, position=(last or 0) + 1, **values)
    db.session.add(q)
    db.session.commit()
    data = request.get_json(silent=True) or {}
    if "hint_ids" in data:
        try:
            qmod.set_hints(q, data["hint_ids"])
        except qmod.QuestionError as exc:
            return _error(str(exc), 400)
    events.record("question_added", "Question added: %s" % q.prompt[:100], challenge=chal)
    return _ok(question=qmod.admin_view(q))


@bp.route("/admin/questions/q/<int:question_id>", methods=["POST"])
@admins_only
def admin_question_update(question_id):
    q = AtlasQuestion.query.get_or_404(question_id)
    try:
        values = qmod.clean(request.get_json(silent=True) or {})
        qmod.check_hint_ids(q.challenge_id, (request.get_json(silent=True) or {}).get("hint_ids"))
    except qmod.QuestionError as exc:
        return _error(str(exc), 400)
    for k, v in values.items():
        setattr(q, k, v)
    db.session.commit()
    data = request.get_json(silent=True) or {}
    if "hint_ids" in data:
        try:
            qmod.set_hints(q, data["hint_ids"])
        except qmod.QuestionError as exc:
            return _error(str(exc), 400)
    events.record("question_edited", "Question edited: %s" % q.prompt[:100],
                  challenge=ProxmoxChallenge.query.get(q.challenge_id))
    return _ok(question=qmod.admin_view(q))


@bp.route("/admin/questions/q/<int:question_id>/delete", methods=["POST"])
@admins_only
def admin_question_delete(question_id):
    q = AtlasQuestion.query.get_or_404(question_id)
    chal = ProxmoxChallenge.query.get(q.challenge_id)
    prompt = q.prompt[:100]
    removed = qmod.delete_question(q)
    events.record("question_deleted", "Question deleted (%d awarded point entries removed): %s" % (removed, prompt),
                  level="warning", challenge=chal)
    return _ok(removed_awards=removed)


@bp.route("/admin/questions/<int:challenge_id>/order", methods=["POST"])
@admins_only
def admin_question_order(challenge_id):
    ids = (request.get_json(silent=True) or {}).get("ids") or []
    qs = {q.id: q for q in qmod.for_challenge(challenge_id)}
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        return _error("ids must be numbers")
    if sorted(ids) != sorted(qs):
        return _error("Send every question of this challenge exactly once.")
    for pos, qid in enumerate(ids, start=1):
        qs[qid].position = pos
    db.session.commit()
    return _ok()


# ----------------------------------------------------------------------------
# Hint unlocks: CTF deducts the points itself; record who unlocked what
# ----------------------------------------------------------------------------
@bp.record_once
def _show_total_points(state):
    """Players see an ATLAS challenge's full worth: final flag + all its questions.

    Only the displayed "value" in the challenge API changes. Scoring is untouched: the flag
    still scores challenge.value and each question scores its own award. Admin views get
    the stored value, so editing a challenge never saves the inflated number.
    """
    import json
    import re
    from urllib.parse import urlparse
    app = state.app
    path_re = re.compile(r"^/api/v1/challenges(/\d+)?/?$")
    app.jinja_env.globals["atlas_points"] = lambda challenge: qmod.points_for(challenge)
    app.jinja_env.globals["atlas_hint_links"] = lambda challenge_id: set(qmod.hint_links(challenge_id))
    app.jinja_env.globals["atlas_art_version"] = art_version
    app.jinja_env.globals["atlas_connect"] = lambda: {
        "vpn": vpn_info(), "box_name": settings.connect_box_name or "Attack box",
        "box_url": settings.connect_box_url, "notes": settings.connect_notes}

    @app.after_request
    def _add_question_points(response):
        try:
            if (request.method != "GET" or response.status_code != 200 or not response.is_json
                    or not path_re.match(request.path) or request.args.get("view") == "admin"
                    or urlparse(request.referrer or "").path.startswith("/admin")):
                return response
            payload = response.get_json(silent=True) or {}
            data = payload.get("data")
            items = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
            ids = [c["id"] for c in items if isinstance(c, dict) and c.get("type") == "atlas" and "id" in c]
            extra = qmod.totals(ids)
            if not extra:
                return response
            user = get_current_user()
            mine = {}
            if user is not None and user.account_id is not None:
                mine = {r["challenge_id"]: r for r in qmod.progress(list(extra), include_hidden=True,
                                                                    account_id=user.account_id)}
            counts = dict(db.session.query(AtlasQuestion.challenge_id, db.func.count(AtlasQuestion.id))
                          .filter(AtlasQuestion.challenge_id.in_(list(extra))).group_by(AtlasQuestion.challenge_id).all())
            for c in items:
                if isinstance(c, dict) and c.get("id") in extra and isinstance(c.get("value"), int):
                    flag_value = c["value"]
                    c["value"] += extra[c["id"]]
                    r = mine.get(c["id"])
                    earned = r["earned"] if r else 0
                    c["atlas_progress"] = {
                        "earned": earned, "total": c["value"],
                        "answered": r["answered"] if r else 0, "questions": counts.get(c["id"], 0),
                        "flag": bool(r and r["flag"]), "flag_value": flag_value,
                        "percent": int(round(100.0 * earned / c["value"])) if c["value"] else 0,
                    }
            response.set_data(json.dumps(payload))
        except Exception:  # noqa: BLE001 - never break the challenge API
            pass
        return response


@bp.record_once
def _label_scoreboard_timeline(state):
    """Name each point on the scoreboard's Top 10 graph (final flag, question, hint)."""
    import json
    import re
    from CTFd.models import Awards, Challenges
    from CTFd.utils.dates import isoformat
    app = state.app
    path_re = re.compile(r"^/api/v1/scoreboard/top/\d+/?$")

    @app.after_request
    def _add_labels(response):
        try:
            if (request.method != "GET" or response.status_code != 200 or not response.is_json
                    or not path_re.match(request.path)):
                return response
            payload = response.get_json(silent=True) or {}
            data = payload.get("data") or {}
            entries = [e for acc in data.values() if isinstance(acc, dict) for e in acc.get("solves", [])]
            if not entries:
                return response
            cids = {e["challenge_id"] for e in entries if e.get("challenge_id")}
            names = dict(db.session.query(Challenges.id, Challenges.name).filter(Challenges.id.in_(cids or {0})).all())
            uids = {e["user_id"] for e in entries if not e.get("challenge_id") and e.get("user_id")}
            tids = {e["team_id"] for e in entries if not e.get("challenge_id") and e.get("team_id")}
            awards = {}
            if uids or tids:
                q = Awards.query.filter(db.or_(Awards.user_id.in_(uids or {0}), Awards.team_id.in_(tids or {0})))
                for a in q.all():
                    awards[(a.user_id, a.team_id, a.value, isoformat(a.date))] = a.name
            for e in entries:
                if e.get("challenge_id"):
                    e["label"] = names.get(e["challenge_id"], "")
                else:
                    e["label"] = awards.get((e.get("user_id"), e.get("team_id"), e.get("value"), e.get("date")), "")
            response.set_data(json.dumps(payload))
        except Exception:  # noqa: BLE001 - never break the scoreboard
            pass
        return response


@bp.record_once
def _hint_logging(state):
    app = state.app

    @app.after_request
    def _log_hint_unlock(response):
        try:
            if (request.method == "POST" and request.path.rstrip("/") == "/api/v1/unlocks"
                    and response.status_code == 200):
                body = request.get_json(silent=True) or {}
                if body.get("type") == "hints":
                    hint = Hints.query.get(int(body.get("target")))
                    user = get_current_user()
                    if hint is not None and user is not None:
                        from CTFd.models import Challenges
                        chal = Challenges.query.get(hint.challenge_id)
                        number = [h.id for h in Hints.query.filter_by(challenge_id=hint.challenge_id)
                                  .order_by(Hints.id).all()].index(hint.id) + 1
                        events.record("hint_unlocked", "Hint %d unlocked (-%d points)" % (number, hint.cost or 0),
                                      challenge=chal, user=user)
                        if chal is not None:
                            from . import notify
                            notify.hint(user, chal, number, hint.cost or 0)
                        # CTF names the deduction "Hint <global id>"; name it after the challenge instead
                        # so the profile shows where the points went.
                        from CTFd.models import Awards
                        award = (Awards.query.filter_by(user_id=user.id, name=hint.name)
                                 .order_by(Awards.id.desc()).first())
                        if award is not None and chal is not None:
                            award.name = ("Hint %d · %s" % (number, chal.name))[:80]
                            if not award.category or award.category in (hint.name, "hints"):
                                award.category = chal.category
                            db.session.commit()
        except Exception:  # noqa: BLE001 - logging must never break the response
            pass
        return response


# ----------------------------------------------------------------------------
# Public share page: title, picture and description of one challenge, with a sign-up link.
# Open to everyone (social sites read it to build the preview card). It shows nothing a
# player could use to solve the challenge: no flags, questions, hints, files or machines.
# ----------------------------------------------------------------------------
def _shareable(challenge_id):
    from CTFd.models import Challenges
    if not settings_share_enabled():
        return None
    chal = Challenges.query.filter_by(id=challenge_id).first()
    if chal is None or chal.state != "visible":
        return None
    from CTFd.utils import get_config
    if get_config("challenge_visibility") == "admins":
        return None
    if (chal.requirements or {}).get("anonymize"):   # its name is hidden until unlocked
        return None
    return chal


def settings_share_enabled():
    return bool(cfg.get("share_enabled"))


def share_url(challenge):
    from flask import url_for
    try:
        if challenge is None or _shareable(challenge.id) is None:
            return None
        return url_for("atlas.share_page", challenge_id=challenge.id, _external=True)
    except Exception:  # noqa: BLE001
        return None


def _plain(html, limit=220):
    import html as htmlmod
    import re
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", str(html or ""), flags=re.S | re.I)
    text = htmlmod.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0]
        text = cut.rstrip(" .,;:") + "…"
    return text


@bp.route("/share/<int:challenge_id>", methods=["GET"])
def share_page(challenge_id):
    from flask import abort, url_for
    from CTFd.models import Tags
    from CTFd.utils import get_config
    chal = _shareable(challenge_id)
    if chal is None:
        abort(404)
    locked = bool((chal.requirements or {}).get("prerequisites"))
    description = None if locked else chal.html
    summary = ("Unlocks after earlier challenges in %s." % (get_config("ctf_name") or "this CTF")) if locked \
        else (_plain(chal.html) or "A %s challenge." % (chal.category or "CTF"))
    tags = [t.value for t in Tags.query.filter_by(challenge_id=chal.id).all()]
    os_label = (getattr(chal, "platform", None) or getattr(chal, "os_label", None)) if chal.type == "atlas" else None
    points = qmod.points_for(chal)["total"] if chal.type == "atlas" else int(chal.value or 0)
    from .models import AtlasArt
    has_art = AtlasArt.query.get(chal.id) is not None
    image = url_for("atlas.share_image", challenge_id=chal.id, v=art_version(chal.id) or 0, _external=True)
    target = "%s#%s-%d" % (url_for("challenges.listing"), chal.name, chal.id)
    user = get_current_user()
    registration_open = get_config("registration_visibility", "public") != "private"
    return render_template(
        "atlas_share.html", chal=chal, summary=summary, description=description, locked=locked,
        tags=tags, os_label=os_label, points=points, image=image, has_art=has_art,
        page_url=url_for("atlas.share_page", challenge_id=chal.id, _external=True),
        ctf_name=get_config("ctf_name") or "CTF", logged_in=user is not None, target=target,
        register_url=url_for("auth.register", next=target) if registration_open else None,
        login_url=url_for("auth.login", next=target))


@bp.route("/share/<int:challenge_id>/image", methods=["GET"])
def share_image(challenge_id):
    import os
    from flask import abort, send_file, Response
    from .models import AtlasArt
    chal = _shareable(challenge_id)
    if chal is None:
        abort(404)
    headers = {"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff",
               "Content-Security-Policy": "default-src 'none'"}
    a = AtlasArt.query.get(chal.id)
    if a is not None:
        return Response(a.data, mimetype=a.mime, headers=headers)
    resp = send_file(os.path.join(os.path.dirname(__file__), "assets", "share-card.png"), mimetype="image/png")
    resp.headers.update(headers)
    return resp


# ----------------------------------------------------------------------------
# Admin: Discord
# ----------------------------------------------------------------------------
@bp.route("/admin/discord/test", methods=["POST"])
@admins_only
@ratelimit(method="POST", limit=20, interval=60)
def admin_discord_test():
    from . import notify
    channel = (request.get_json(silent=True) or {}).get("channel")
    if channel not in notify.CHANNELS:
        return _error("Unknown channel")
    ok, err = notify.test_message(channel)
    return _ok(message="Test message sent.") if ok else _error(err or "Not sent")


@bp.route("/admin/discord/leaderboard", methods=["POST"])
@admins_only
@ratelimit(method="POST", limit=10, interval=60)
def admin_discord_leaderboard():
    from . import notify
    ok, err = notify.post_leaderboard(force=True)
    return _ok(message="Leaderboard posted.") if ok else _error(err or "Not sent")


@bp.record_once
def _discord_hooks(state):
    """Watch for solves, logins, registrations and reset requests and tell Discord."""
    from CTFd.models import Challenges, Solves
    from . import notify
    app = state.app
    app.jinja_env.globals["atlas_share_url"] = share_url
    app.jinja_env.globals["atlas_can_see_logins"] = can_see_logins
    app.jinja_env.globals["atlas_asset_url"] = asset_url
    app.jinja_env.globals["atlas_writeups_enabled"] = lambda: bool(cfg.get("writeups_enabled"))
    app.jinja_env.globals["atlas_timezone"] = lambda: cfg.get("display_timezone") or "UTC"
    app.jinja_env.globals["atlas_today"] = lambda: service.utcnow().strftime("%Y-%m-%d")

    def atlas_date(value):
        """'2026-12-05' -> '5 Dec 2026' (empty or odd values come back as they are)."""
        from datetime import datetime
        try:
            d = datetime.strptime(str(value), "%Y-%m-%d")
        except ValueError:
            return value or ""
        return "%d %s %d" % (d.day, d.strftime("%b"), d.year)
    app.jinja_env.globals["atlas_date"] = atlas_date

    static_prefixes = ("/themes/", "/plugins/atlas/assets/", "/files/", "/static/", "/plugins/atlas/v/")

    @app.after_request
    def _note_visit(response):
        """Players stay logged in for days, so the first request of each day counts as a visit."""
        try:
            if (session.get("id") and response.status_code < 400
                    and request.endpoint not in ("auth.login", "auth.register", "auth.logout")
                    and not request.path.startswith(static_prefixes)):
                user = get_current_user()
                if user is not None:
                    from . import stats
                    stats.note_visit(user)
        except Exception:  # noqa: BLE001
            pass
        return response

    @app.after_request
    def _discord_events(response):
        try:
            if request.method != "POST":
                return response
            endpoint = request.endpoint or ""
            redirected = response.status_code in (301, 302, 303)
            if request.path.rstrip("/") == "/api/v1/challenges/attempt" and response.status_code == 200:
                if not notify.enabled("activity"):
                    return response
                data = (response.get_json(silent=True) or {}).get("data") or {}
                if data.get("status") != "correct":
                    return response
                body = request.get_json(silent=True) or request.form or {}
                chal = Challenges.query.get(int(body.get("challenge_id")))
                user = get_current_user()
                if chal is None or user is None:
                    return response
                real = (Solves.query.join(Users, Solves.user_id == Users.id)
                        .filter(Solves.challenge_id == chal.id, Users.hidden.is_(False),
                                Users.banned.is_(False), Users.type != "admin").count())
                notify.solve(user, chal, first_blood=(real == 1))
            elif endpoint == "auth.login":
                from . import stats
                if redirected and session.get("id"):
                    user = get_current_user()
                    if user is not None:
                        stats.record_login("login", user)
                        notify.login_ok(user)
                elif response.status_code == 200:
                    name = request.form.get("name", "")
                    known = Users.query.filter(db.or_(Users.name == name, Users.email == name)).first() if name else None
                    stats.record_login("failed", known, name=name)
                    notify.login_failed(name)
            elif endpoint == "auth.register" and redirected and session.get("id"):
                from . import stats
                user = get_current_user()
                if user is not None:
                    stats.record_login("register", user)
                    notify.registered(user)
            elif endpoint == "auth.reset_password" and not (request.view_args or {}).get("data") \
                    and request.form.get("email"):
                notify.reset_requested()
        except Exception:  # noqa: BLE001 - notifications must never break the response
            pass
        return response


# ----------------------------------------------------------------------------
# Statistics, login calendars and question submissions
# ----------------------------------------------------------------------------
_asset_versions = {}


def asset_url(name):
    """/plugins/atlas/assets/<name>?v=<hash of the file>, so browsers load a changed file at once."""
    import hashlib
    import os
    if name not in _asset_versions:
        with open(os.path.join(os.path.dirname(__file__), "assets", os.path.basename(name)), "rb") as fh:
            _asset_versions[name] = hashlib.sha1(fh.read()).hexdigest()[:8]
    return "/plugins/atlas/assets/%s?v=%s" % (name, _asset_versions[name])


def can_see_logins(user_id):
    """A player's login calendar is shown to that player and to admins only."""
    user = get_current_user()
    return user is not None and (is_admin() or user.id == int(user_id))


@bp.route("/admin/stats/<section>", methods=["GET"])
@admins_only
def admin_stats(section):
    from . import stats
    f = _filters(request.args)
    if section == "overview":
        return _ok(**stats.overview(f["since"], f["until"]))
    if section == "players":
        return _ok(**stats.players(f))
    if section == "geo":
        return _ok(**stats.geography(f["since"], f["until"]))
    if section == "ips":
        return _ok(**stats.ips(request.args.get("q", ""), request.args.get("shared") == "1", since=f["since"], until=f["until"]))
    if section == "solves":
        f = _filters(request.args)
        return _ok(**stats.solves(f["since"], f["until"], (f["challenge"] or "").strip() or None))
    if section == "logins":
        uid = request.args.get("user_id", type=int)
        data = stats.logins(uid, _filters(request.args))
        if uid:
            u = Users.query.get(uid)
            data["user"] = {"id": uid, "name": u.name if u else "#%d" % uid}
        return _ok(**data)
    return _error("Unknown section", 404)


@bp.route("/admin/stats/users", methods=["GET"])
@admins_only
def admin_stats_user_search():
    q = (request.args.get("q") or "").strip()
    rows = []
    if q:
        like = "%" + q.replace("%", "").replace("_", "") + "%"
        rows = [{"id": u.id, "name": u.name} for u in
                Users.query.filter(db.or_(Users.name.ilike(like), Users.email.ilike(like))).order_by(Users.name).limit(15)]
    return _ok(users=rows)


@bp.route("/api/logins/<int:user_id>", methods=["GET"])
@authed_only
def player_login_calendar(user_id):
    """Logins and visits per day: only for the player themself and admins."""
    from . import stats
    if not can_see_logins(user_id):
        return _error("Not allowed", 403)
    first = stats.AtlasLogin.query.order_by(stats.AtlasLogin.date).first()
    return _ok(logins=stats.calendar(user_id), activity=stats.activity_calendar(user_id),
               since=stats._iso(first.date) if first else None)


@bp.route("/api/activity/<int:user_id>", methods=["GET"])
def player_activity_calendar(user_id):
    """Flags, answers and hints per day: shown to whoever may see this player's profile."""
    from CTFd.utils.config.visibility import accounts_visible
    from . import stats
    target = Users.query.get(user_id)
    me = get_current_user()
    allowed = is_admin() or (me is not None and me.id == user_id) or (
        target is not None and accounts_visible() and not target.hidden and not target.banned)
    if target is None or not allowed:
        return _error("Not allowed", 403)
    return _ok(activity=stats.activity_calendar(user_id))


@bp.route("/admin/stats/lookup", methods=["GET"])
@admins_only
def admin_stats_lookup():
    from . import stats
    return _ok(**stats.lookup(request.args.get("q", "")))


@bp.route("/admin/stats/player/<int:user_id>", methods=["GET"])
@admins_only
def admin_stats_player(user_id):
    from . import stats
    since, until = _date_range(request.args)
    data = stats.player_detail(user_id, since, until)
    return _ok(**data) if data else _error("No such player", 404)


@bp.route("/admin/question-submissions", methods=["GET"])
@admins_only
def admin_question_submissions():
    from . import stats
    return _ok(**stats.question_submissions(request.args.get("type", ""), request.args.get("q", ""),
                                            request.args.get("page", 1, type=int), filters=_filters(request.args)))


@bp.route("/admin/question-submissions.csv", methods=["GET"])
@admins_only
def admin_question_submissions_csv():
    import csv
    import io
    from flask import Response
    from . import stats
    data = stats.question_submissions(request.args.get("type", ""), request.args.get("q", ""), 1, per_page=100000,
                                      filters=_filters(request.args))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "date_utc", "user", "team", "challenge", "question", "prompt", "answer", "correct", "points", "ip"])

    def safe(v):
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
    for r in data["rows"]:
        w.writerow([safe(x) for x in (r["id"], r["date"], r["user"], r["team"], r["challenge"], r["number"],
                                      r["prompt"], r["provided"], "yes" if r["correct"] else "no", r["points"], r["ip"])])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=question-submissions.csv"})


# ----------------------------------------------------------------------------
# Statistics overview and reports (PDF / CSV, scheduled, Discord / email)
# ----------------------------------------------------------------------------
# ----------------------------------------------------------------------------
# Updates: the core CTF engine, ATLAS and the theme (done by the root updater on the server)
# ----------------------------------------------------------------------------
@bp.route("/admin/updates", methods=["GET"])
@admins_only
def admin_updates():
    from . import updates
    data = updates.overview()
    if request.args.get("log") == "1":
        data["log"] = updates.log_tail()
    return _ok(**data)


@bp.route("/admin/updates/check", methods=["POST"])
@admins_only
@ratelimit(method="POST", limit=6, interval=60)
def admin_updates_check():
    from . import updates
    return _ok(**updates.overview(force=True))


@bp.route("/admin/updates/request", methods=["POST"])
@admins_only
@ratelimit(method="POST", limit=3, interval=60)
def admin_updates_request():
    from . import updates
    data = request.get_json(silent=True) or {}
    user = get_current_user()
    try:
        rid = updates.request(data.get("target"), data.get("version"), user.name, bool(data.get("confirm_untested")))
    except ValueError as exc:
        return _error(str(exc))
    what = ("core CTF engine %s -> %s, ATLAS and theme" % (updates.core_version(), data.get("version"))
            if data.get("target") == "core" else "ATLAS and theme")
    events.record("update_requested", "Update requested: %s" % what, level="warning", user=user)
    return _ok(request=rid)


@bp.route("/admin/stats/compare", methods=["GET"])
@admins_only
def admin_stats_compare():
    """The best N users (top=, at most 20) or chosen users (ids=1,2,3) side by side; from= / to= as elsewhere."""
    from . import stats
    f = _filters(request.args)
    ids = [int(x) for x in (request.args.get("ids") or "").split(",") if x.strip().isdigit()][:20]
    return _ok(**stats.compare(request.args.get("top", 5, type=int), f["since"], f["until"], ids or None))


@bp.route("/admin/stats/overview", methods=["GET"])
@admins_only
def admin_stats_overview():
    from . import stats
    f = _filters(request.args)
    return _ok(**stats.overview(f["since"], f["until"]))


def _csv_response(name, headers, rows):
    import csv
    import io
    from flask import Response
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)

    def safe(v):
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
    for r in rows:
        w.writerow([safe(x) for x in r])
    return Response(buf.getvalue().encode("utf-8-sig"), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=%s" % name, "Cache-Control": "no-store"})


@bp.route("/admin/flag-submissions", methods=["GET"])
@admins_only
def admin_flag_submissions():
    from . import stats
    return _ok(**stats.flag_submissions(_filters(request.args), request.args.get("page", 1, type=int)))


@bp.route("/admin/flag-submissions.csv", methods=["GET"])
@admins_only
def admin_flag_submissions_csv():
    from . import stats
    d = stats.flag_submissions(_filters(request.args), 1, per_page=200000)
    return _csv_response("flag-submissions.csv", ["id", "date_utc", "user", "team", "challenge", "category", "result", "submitted", "ip"],
                         [[r["id"], r["date"], r["user"], r["team"], r["challenge"], r["category"], r["type"], r["provided"], r["ip"]]
                          for r in d["rows"]])


@bp.route("/admin/user-list", methods=["GET"])
@admins_only
def admin_user_list():
    from . import stats
    return _ok(**stats.user_list(_filters(request.args), request.args.get("page", 1, type=int)))


@bp.route("/admin/user-list.csv", methods=["GET"])
@admins_only
def admin_user_list_csv():
    from . import stats
    d = stats.user_list(_filters(request.args), 1, per_page=200000)
    return _csv_response("users.csv", ["id", "name", "email", "type", "team", "country", "institution", "registered_utc",
                                       "last_seen_utc", "verified", "banned", "hidden"],
                         [[r["id"], r["name"], r["email"], r["type"], r["team"], r["country"], r["institution"], r["created"],
                           r["last_seen"], r["verified"], r["banned"], r["hidden"]] for r in d["rows"]])


def _file_response(filename, mime, data, inline=False):
    from flask import Response
    return Response(data, mimetype=mime, headers={
        "Content-Disposition": '%s; filename="%s"' % ("inline" if inline else "attachment", filename.replace('"', "")),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@bp.route("/admin/reports", methods=["GET"])
@admins_only
def admin_reports():
    from . import notify, reports
    from .models import AtlasReport, AtlasReportRun
    return _ok(reports=[reports.as_dict(r) for r in AtlasReport.query.order_by(AtlasReport.name).all()],
               runs=[reports.run_dict(x) for x in AtlasReportRun.query.order_by(AtlasReportRun.created_at.desc()).limit(40).all()],
               sections=[{"key": k, "label": label} for k, label, _ in reports.SECTIONS],
               periods=[{"key": k, "label": v[0]} for k, v in reports.PERIODS.items()],
               channels=[{"key": c, "set": notify.enabled(c)} for c in notify.CHANNELS])


@bp.route("/admin/reports", methods=["POST"])
@bp.route("/admin/reports/<int:report_id>", methods=["POST"])
@admins_only
def admin_report_save(report_id=None):
    from . import reports
    from .models import AtlasReport
    values, errors = reports.clean(request.get_json(silent=True) or {})
    if errors:
        return jsonify({"success": False, "errors": errors}), 400
    r = AtlasReport.query.get_or_404(report_id) if report_id else AtlasReport()
    for k, v in values.items():
        setattr(r, k, v)
    if not report_id:
        db.session.add(r)
    db.session.commit()
    events.record("report_saved", "Report '%s' %s" % (r.name, "changed" if report_id else "created"))
    return _ok(report=reports.as_dict(r))


@bp.route("/admin/reports/<int:report_id>/delete", methods=["POST"])
@admins_only
def admin_report_delete(report_id):
    from .models import AtlasReport, AtlasReportRun
    r = AtlasReport.query.get_or_404(report_id)
    AtlasReportRun.query.filter_by(report_id=r.id).delete()
    db.session.delete(r)
    db.session.commit()
    events.record("report_deleted", "Report '%s' deleted" % r.name, level="warning")
    return _ok()


@bp.route("/admin/reports/<int:report_id>/run", methods=["POST"])
@admins_only
@ratelimit(method="POST", limit=10, interval=60)
def admin_report_run(report_id):
    from . import reports
    from .models import AtlasReport
    r = AtlasReport.query.get_or_404(report_id)
    row = reports.run(r, "manual")
    if row is None:
        return _error(r.last_status or "Report failed")
    return _ok(run=reports.run_dict(row), report=reports.as_dict(r))


@bp.route("/admin/reports/runs/<int:run_id>/file", methods=["GET"])
@admins_only
def admin_report_file(run_id):
    from .models import AtlasReportRun
    x = AtlasReportRun.query.get_or_404(run_id)
    if x.data is None:
        return _error("This file was too large to keep", 404)
    return _file_response(x.filename, x.mime, x.data)


@bp.route("/admin/reports/download", methods=["GET"])
@admins_only
@ratelimit(method="GET", limit=20, interval=60)
def admin_report_download():
    """One-off export: ?sections=a,b&period=7d&format=pdf|csv (several CSV tables come as a zip)."""
    from . import reports
    keys = [k for k in (request.args.get("sections") or "").split(",") if k in reports.SECTION_KEYS]
    if not keys:
        return _error("Choose at least one section")
    period = request.args.get("period") if request.args.get("period") in reports.PERIODS else "all"
    fmt = request.args.get("format", "pdf")
    formats = [f for f in fmt.split(",") if f in reports.FORMATS] or ["pdf"]
    name = (request.args.get("name") or "Export")[:80]
    since, until = _date_range(request.args)
    filename, mime, data = reports.build_file(name, keys, period, formats, since, until)
    inline = request.args.get("inline") == "1" and mime == "application/pdf"
    if not inline:
        events.record("report_download", "Exported %s (%s)" % (", ".join(keys), ", ".join(formats)))
    return _file_response(filename, mime, data, inline=inline)


@bp.route("/admin/reports/preview", methods=["GET"])
@admins_only
@ratelimit(method="GET", limit=30, interval=60)
def admin_report_preview():
    """The tables a report would contain, without making a file. rows= caps each table (the page splits it into pages)."""
    from . import reports
    keys = [k for k in (request.args.get("sections") or "").split(",") if k in reports.SECTION_KEYS]
    if not keys:
        return _error("Choose at least one kind of result")
    period = request.args.get("period") if request.args.get("period") in reports.PERIODS else "all"
    since, until = _date_range(request.args)
    limit = min(max(request.args.get("rows", 25, type=int), 1), 10000)
    tables = reports.build_tables(keys, period, since, until)
    return _ok(period=reports._period_text(period, since, until), total_rows=sum(len(t["rows"]) for t in tables),
               tables=[{"title": t["title"], "section": t.get("section"), "note": t.get("note"), "headers": t["headers"],
                        "rows": [[("" if v is None else v) for v in r] for r in t["rows"][:limit]],
                        "total": len(t["rows"]), "numeric": t.get("numeric") or []} for t in tables])


# ----------------------------------------------------------------------------
# Challenge page tabs: reviews, writeups, activity; favourites
# ----------------------------------------------------------------------------
def _community_chal(challenge_id):
    from . import community
    user = get_current_user()
    try:
        return user, community.challenge_for(user, challenge_id), None
    except community.NotAllowed as exc:
        return user, None, _error(str(exc), 404)


@bp.route("/api/challenge/<int:challenge_id>/reviews", methods=["GET"])
@authed_only
def challenge_reviews(challenge_id):
    from . import community
    user, chal, err = _community_chal(challenge_id)
    return err or _ok(**community.reviews(chal, user))


@bp.route("/api/challenge/<int:challenge_id>/writeups", methods=["GET"])
@authed_only
def challenge_writeups(challenge_id):
    from . import community
    user, chal, err = _community_chal(challenge_id)
    return err or _ok(**community.writeups(chal, user))


@bp.route("/api/challenge/<int:challenge_id>/writeups", methods=["POST"])
@bp.route("/api/challenge/<int:challenge_id>/writeups/<int:writeup_id>", methods=["POST"])
@authed_only
@require_verified_emails
@ratelimit(method="POST", limit=10, interval=60)
def challenge_writeup_save(challenge_id, writeup_id=None):
    from . import community, notify
    user, chal, err = _community_chal(challenge_id)
    if err:
        return err
    try:
        w = community.save_writeup(chal, user, request.get_json(silent=True) or {}, writeup_id)
    except community.NotAllowed as exc:
        return _error(str(exc), 403)
    except ValueError as exc:
        return _error(str(exc), 400)
    events.record("writeup_saved", "Writeup %s: %s (%s)" % ("edited" if writeup_id else "submitted", w.title[:80], w.status),
                  challenge=chal, user=user)
    if not is_admin() and not writeup_id and notify.enabled("activity"):
        notify.send("activity", {"title": "Writeup submitted",
                                 "description": "**%s** shared a writeup for **%s**%s." % (
                                     notify.md(user.name, 60), notify.md(chal.name),
                                     " (waiting for approval)" if w.status == "pending" else ""),
                                 "color": notify.COLORS["question"]})
    return _ok(writeup=community.writeup_dict(w, user))


@bp.route("/api/challenge/<int:challenge_id>/writeups/<int:writeup_id>/unlock", methods=["POST"])
@authed_only
@require_verified_emails
@ratelimit(method="POST", limit=20, interval=60)
def challenge_writeup_unlock(challenge_id, writeup_id):
    """Pay the writeup's cost (once per user, or per team in team mode) and get its text."""
    from . import community
    user, chal, err = _community_chal(challenge_id)
    if err:
        return err
    try:
        w, paid = community.unlock_writeup(chal, user, writeup_id)
    except community.NotAllowed as exc:
        return _error(str(exc), 403)
    if paid:
        events.record("writeup_unlocked", "Writeup unlocked: %s (-%d points)" % (w.title[:80], paid), challenge=chal, user=user)
    return _ok(paid=paid, writeup=community.writeup_dict(w, user, cost=community.cost_of(w), unlocked=True))


@bp.route("/admin/writeups/<int:writeup_id>/cost", methods=["POST"])
@admins_only
def admin_writeup_cost(writeup_id):
    """This writeup's own cost; empty = use the challenge's (or the site default)."""
    from . import community
    from .models import AtlasWriteup
    w = AtlasWriteup.query.get_or_404(writeup_id)
    try:
        w.cost = community.clean_cost((request.get_json(silent=True) or {}).get("cost"))
    except ValueError as exc:
        return _error(str(exc))
    db.session.commit()
    events.record("writeup_cost", "Writeup cost: %s = %s" % (w.title[:80], "default" if w.cost is None else w.cost))
    return _ok(cost=community.cost_of(w), own_cost=w.cost)


@bp.route("/admin/challenge/<int:challenge_id>/writeup-cost", methods=["POST"])
@admins_only
def admin_challenge_writeup_cost(challenge_id):
    """The cost of every writeup on this challenge that has no cost of its own; empty = the site default."""
    from . import community
    from CTFd.models import Challenges
    chal = Challenges.query.get_or_404(challenge_id)
    try:
        cost = community.clean_cost((request.get_json(silent=True) or {}).get("cost"))
    except ValueError as exc:
        return _error(str(exc))
    community.set_challenge_cost(chal.id, cost)
    events.record("writeup_cost", "Writeup cost for %s: %s" % (chal.name[:80], "default" if cost is None else cost), challenge=chal)
    return _ok(cost=cost)


@bp.route("/api/writeups/<int:writeup_id>/delete", methods=["POST"])
@authed_only
def writeup_delete(writeup_id):
    from .models import AtlasWriteup
    user = get_current_user()
    w = AtlasWriteup.query.get(writeup_id)
    if w is None or (w.user_id != user.id and not is_admin()):
        return _error("Writeup not found", 404)
    title = w.title
    from .models import AtlasWriteupUnlock      # points already paid stay spent (they are awards)
    AtlasWriteupUnlock.query.filter_by(writeup_id=w.id).delete(synchronize_session=False)
    db.session.delete(w)
    db.session.commit()
    events.record("writeup_deleted", "Writeup deleted: %s" % title[:80], user=user)
    return _ok()


@bp.route("/admin/writeups", methods=["GET"])
@admins_only
def admin_writeups():
    from . import community
    return _ok(writeups=community.pending_writeups())


@bp.route("/admin/writeups/<int:writeup_id>/status", methods=["POST"])
@admins_only
def admin_writeup_status(writeup_id):
    from . import community
    from .models import AtlasWriteup
    w = AtlasWriteup.query.get_or_404(writeup_id)
    data = request.get_json(silent=True) or {}
    try:
        community.set_status(w, data.get("status"), data.get("note"), get_current_user())
    except ValueError as exc:
        return _error(str(exc))
    events.record("writeup_reviewed", "Writeup %s: %s" % (w.status, w.title[:80]))
    return _ok(writeup=community.writeup_dict(w, get_current_user()))


@bp.route("/api/challenge/<int:challenge_id>/activity", methods=["GET"])
@authed_only
def challenge_activity(challenge_id):
    from . import community
    user, chal, err = _community_chal(challenge_id)
    return err or _ok(**community.activity(chal, user))


@bp.route("/api/favorites", methods=["GET"])
@authed_only
def favorites_list():
    from . import community
    return _ok(favorites=community.favorites(get_current_user()))


@bp.route("/api/favorites/<int:challenge_id>", methods=["POST"])
@authed_only
@ratelimit(method="POST", limit=60, interval=60)
def favorites_toggle(challenge_id):
    from . import community
    user, chal, err = _community_chal(challenge_id)
    if err:
        return err
    return _ok(favorite=community.toggle_favorite(user, chal))



# ----------------------------------------------------------------------------
# Log stream: every log and user action in one searchable list
# ----------------------------------------------------------------------------
def _stream_args():
    from . import logstream
    f = _filters(request.args)
    f["level"] = request.args.get("level") or None
    raw = request.args.get("sources")
    sources = None if raw is None else [x for x in raw.split(",") if x in logstream.SOURCE_KEYS]   # "none" -> []
    return f, sources


@bp.route("/admin/logs", methods=["GET"])
@admins_only
def admin_logs_page():
    from . import logstream
    return render_template("plugins/atlas/templates/atlas_logs.html", nonce=session.get("nonce"),
                           sources=logstream.SOURCES, version=_version())


@bp.route("/admin/logs/data", methods=["GET"])
@admins_only
def admin_logs_data():
    from . import logstream
    f, sources = _stream_args()
    limit = min(max(request.args.get("limit", 100, type=int), 10), 500)
    rows, more = logstream.stream(f, sources, before=request.args.get("before"), after=request.args.get("after"), limit=limit)
    return _ok(entries=rows, more=more)


@bp.route("/admin/logs.csv", methods=["GET"])
@admins_only
def admin_logs_csv():
    from . import logstream
    f, sources = _stream_args()
    rows, _ = logstream.stream(f, sources, limit=50000)
    return _csv_response("log-stream.csv", ["time_utc", "source", "what", "level", "user", "challenge", "ip", "country", "text", "detail"],
                         [[r["t"], r["src"], r["kind"], r["level"], r["user"], r["challenge"], r["ip"], r["country"],
                           r["text"], r["detail"]] for r in rows])
