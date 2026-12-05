"""
Proxmox instances: give each student their own LXC container or QEMU VM,
cloned from a Proxmox template chosen on the challenge.
"""
import hashlib
import os

from flask import Blueprint

from CTFd.exceptions.challenges import (
    ChallengeCreateException,
    ChallengeUpdateException,
)
from CTFd.models import db
from CTFd.plugins import (
    register_admin_plugin_menu_bar,
    register_plugin_assets_directory,
    register_plugin_script,
)
from CTFd.plugins.challenges import CHALLENGE_CLASSES, BaseChallenge

from . import service
from .models import ProxmoxChallenge  # noqa: F401  (registers the tables)

INT_RANGES = {
    "template_vmid": (1, 999999999),
    "service_port": (1, 65535),
    "ttl_minutes": (5, 10080),
    "max_renewals": (0, 20),
}


def _validate(data, exc, creating):
    """Check the plugin's own fields before CTFd writes them."""
    if creating or "guest_type" in data:
        if data.get("guest_type") not in ("qemu", "lxc"):
            raise exc("Pick a Proxmox template (guest type must be qemu or lxc).")
    if creating and not data.get("template_vmid"):
        raise exc("Pick a Proxmox template for this challenge.")
    for field, (lo, hi) in INT_RANGES.items():
        if field in data and data[field] not in (None, ""):
            try:
                value = int(data[field])
            except (TypeError, ValueError):
                raise exc("'%s' must be a number." % field)
            if not lo <= value <= hi:
                raise exc("'%s' must be between %d and %d." % (field, lo, hi))
    if data.get("service_scheme") not in (None, "", "http", "https"):
        raise exc("Link type must be http, https or none.")
    if "service_path" in data and data["service_path"] not in (None, ""):
        data["service_path"] = clean_path(data["service_path"], exc)
    for field, limit in (("service_label", 64), ("connection_hint", 500),
                         ("template_name", 128), ("template_node", 64)):
        if field in data and data[field] and len(str(data[field])) > limit:
            raise exc("'%s' is too long (max %d characters)." % (field, limit))


def _store_clean(challenge, data):
    """Save the normalised path (e.g. 'DVWA' -> '/DVWA') after CTFd stored the raw form."""
    if "service_path" in data:
        challenge.service_path = data["service_path"] or ""
        db.session.commit()
    return challenge


def clean_path(value, exc):
    """A path on the student's machine, like /DVWA or /app/login.php?x=1. Never another host."""
    p = str(value).strip()
    if not p.startswith("/"):
        p = "/" + p
    if len(p) > 255:
        raise exc("Path is too long (max 255 characters).")
    if p.startswith("//") or "\\" in p or any(c.isspace() or ord(c) < 32 for c in p) or ":" in p.split("?")[0]:
        raise exc("Path must look like /DVWA or /app/login.php (no spaces, no other host).")
    return p


class ProxmoxChallengeType(BaseChallenge):
    id = "labforge"
    name = "labforge"
    templates = {
        "create": "/plugins/labforge/assets/create.html",
        "update": "/plugins/labforge/assets/update.html",
        "view": "/plugins/labforge/assets/view.html",
    }
    scripts = {
        "create": "/plugins/labforge/assets/create.js",
        "update": "/plugins/labforge/assets/update.js",
        "view": "/plugins/labforge/assets/view.js",
    }
    route = "/plugins/labforge/assets/"
    blueprint = Blueprint(
        "labforge_assets", __name__,
        template_folder="templates", static_folder="assets")
    challenge_model = ProxmoxChallenge

    @classmethod
    def create(cls, request):
        data = dict(request.form or request.get_json() or {})
        _validate(data, ChallengeCreateException, creating=True)
        challenge = super().create(request)
        return _store_clean(challenge, data)

    @classmethod
    def read(cls, challenge):
        challenge = ProxmoxChallenge.query.filter_by(id=challenge.id).first()
        data = super().read(challenge)
        data.update({
            "guest_type": challenge.guest_type,
            "template_node": challenge.template_node,
            "template_vmid": challenge.template_vmid,
            "template_name": challenge.template_name,
            "service_port": challenge.service_port,
            "service_label": challenge.service_label,
            "connection_hint": challenge.connection_hint,
            "service_scheme": challenge.service_scheme or "",
            "service_path": challenge.service_path or "",
            "ttl_minutes": challenge.ttl_minutes,
            "max_renewals": challenge.max_renewals,
        })
        return data

    @classmethod
    def update(cls, challenge, request):
        data = dict(request.form or request.get_json() or {})
        _validate(data, ChallengeUpdateException, creating=False)
        challenge = super().update(challenge, request)
        return _store_clean(challenge, data)

    @classmethod
    def delete(cls, challenge):
        service.destroy_for_challenge(challenge.id)
        from . import questions
        questions.delete_for_challenge(challenge.id)
        return super().delete(challenge)


RENAMED_TABLES = (("proxmox_challenge", "labforge_challenge"),
                  ("proxmox_instances", "labforge_instances"),
                  ("proxmox_events", "labforge_events"))


def _migrate_from_old_name():
    """One-time move from the plugin's old name ("proxmox_instances") to LabForge.

    Renames the tables (keeping all data) and switches existing challenges of type
    "proxmox" to "labforge". Runs only while an old table exists and its new one does not,
    so it is safe on every start. Must run before db.create_all().
    """
    from sqlalchemy import inspect, text
    insp = inspect(db.engine)
    todo = [(o, n) for o, n in RENAMED_TABLES if insp.has_table(o) and not insp.has_table(n)]
    if not todo and not insp.has_table("challenges"):
        return
    with db.engine.begin() as conn:
        for old, new in todo:
            conn.execute(text("ALTER TABLE %s RENAME TO %s" % (old, new)))
        if insp.has_table("challenges"):
            conn.execute(text("UPDATE challenges SET type = 'labforge' WHERE type = 'proxmox'"))


def _add_missing_columns():
    """Tiny forward-only migration for tables created by an earlier version of this plugin."""
    from sqlalchemy import inspect, text
    wanted = {
        "labforge_instances": {"marker": "VARCHAR(64)"},
        "labforge_challenge": {"service_scheme": "VARCHAR(8)", "service_path": "VARCHAR(255)"},
    }
    insp = inspect(db.engine)
    for table, cols in wanted.items():
        if not insp.has_table(table):
            continue
        have = {c["name"] for c in insp.get_columns(table)}
        for col, ddl in cols.items():
            if col not in have:
                with db.engine.begin() as conn:
                    conn.execute(text("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, ddl)))


def load(app):
    with app.app_context():
        _migrate_from_old_name()
        db.create_all()
        _add_missing_columns()
    CHALLENGE_CLASSES["labforge"] = ProxmoxChallengeType
    register_plugin_assets_directory(app, base_path="/plugins/labforge/assets/")
    from .routes import bp
    app.register_blueprint(bp)
    # Registers the Alpine component used by the player view (works in any theme).
    # ?v=<hash of the file> so browsers fetch the new copy after an update (assets are cached)
    with open(os.path.join(os.path.dirname(__file__), "assets", "instance.js"), "rb") as fh:
        version = hashlib.sha1(fh.read()).hexdigest()[:8]
    register_plugin_script("/plugins/labforge/assets/instance.js?v=" + version)
    register_admin_plugin_menu_bar("LabForge", "/plugins/labforge/admin")
    service.start_reaper(app)
