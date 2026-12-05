"""
ATLAS (Automated Training Lab Allocation System): give each user their own LXC container or QEMU VM,
cloned from a hypervisor template chosen on the challenge.
"""
__version__ = "1.2.10"   # see ctfd-customizations/CHANGELOG.md
# Core CTF engine versions this plugin and the theme were tested on (Admin > ATLAS > Updates marks the others).
TESTED_CORE = ("3.8.9",)

import contextlib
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
    register_admin_plugin_script,
    register_admin_plugin_stylesheet,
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
    """Check the plugin's own fields before CTF writes them."""
    if creating or "guest_type" in data:
        if data.get("guest_type") not in ("qemu", "lxc"):
            raise exc("Pick a hypervisor template (guest type must be qemu or lxc).")
    if creating and not data.get("template_vmid"):
        raise exc("Pick a hypervisor template for this challenge.")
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
    if data.get("release_date"):
        from datetime import datetime
        try:
            datetime.strptime(str(data["release_date"]).strip(), "%Y-%m-%d")
        except ValueError:
            raise exc("Release date must be a date like 2026-12-31.")
        data["release_date"] = str(data["release_date"]).strip()
    if data.get("platform"):
        items = [p.strip() for p in str(data["platform"]).split(",") if p.strip()]
        if len(", ".join(items)) > 255 or any(len(p) > 60 for p in items):
            raise exc("System type: up to 255 characters in total, 60 per entry.")
        if any(c in str(data["platform"]) for c in '<>"'):
            raise exc("System type cannot contain < > or quotes.")
        data["platform"] = ", ".join(items)
    for field, limit in (("service_label", 64), ("connection_hint", 500), ("os_label", 64),
                         ("template_name", 128), ("template_node", 64)):
        if field in data and data[field] and len(str(data[field])) > limit:
            raise exc("'%s' is too long (max %d characters)." % (field, limit))


def _store_clean(challenge, data):
    """Save the normalised values (path '/DVWA', tidy system list) after CTF stored the raw form."""
    changed = False
    if "service_path" in data:
        challenge.service_path = data["service_path"] or ""
        changed = True
    if "platform" in data:
        challenge.platform = data["platform"] or ""
        challenge.os_label = (challenge.platform.split(",")[0].strip() if challenge.platform else challenge.os_label or "")[:64]
        changed = True
    if "release_date" in data:
        challenge.release_date = data["release_date"] or ""
        changed = True
    if changed:
        db.session.commit()
    return challenge


def clean_path(value, exc):
    """A path on the user's machine, like /DVWA or /app/login.php?x=1. Never another host."""
    p = str(value).strip()
    if not p.startswith("/"):
        p = "/" + p
    if len(p) > 255:
        raise exc("Path is too long (max 255 characters).")
    if p.startswith("//") or "\\" in p or any(c.isspace() or ord(c) < 32 for c in p) or ":" in p.split("?")[0]:
        raise exc("Path must look like /DVWA or /app/login.php (no spaces, no other host).")
    return p


def _asset_version(name):
    with open(os.path.join(os.path.dirname(__file__), "assets", name), "rb") as fh:
        return hashlib.sha1(fh.read()).hexdigest()[:8]


class ProxmoxChallengeType(BaseChallenge):
    id = "atlas"
    name = "atlas"
    templates = {
        "create": "/plugins/atlas/assets/create.html",
        "update": "/plugins/atlas/assets/update.html",
        "view": "/plugins/atlas/assets/view.html",
    }
    # The file hash is part of the path, so browsers never run an old copy after an update
    # (served by routes.versioned_asset; a query string would be escaped by CTF's admin page).
    scripts = {
        "create": "/plugins/atlas/v/%s/create.js" % _asset_version("create.js"),
        "update": "/plugins/atlas/v/%s/update.js" % _asset_version("update.js"),
        "view": "/plugins/atlas/v/%s/view.js" % _asset_version("view.js"),
    }
    route = "/plugins/atlas/assets/"
    blueprint = Blueprint(
        "atlas_assets", __name__,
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
        from CTFd.utils.user import is_admin
        if not is_admin():
            # Players never see which template, node or guest type sits behind a challenge.
            return data
        data.update({
            "guest_type": challenge.guest_type,
            "template_node": challenge.template_node,
            "template_vmid": challenge.template_vmid,
            "template_name": challenge.template_name,
            "service_port": challenge.service_port,
            "service_label": challenge.service_label,
            "connection_hint": challenge.connection_hint,
            "os_label": challenge.os_label or "",
            "platform": challenge.platform or "",
            "release_date": challenge.release_date or "",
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
        from .models import AtlasArt
        AtlasArt.query.filter_by(challenge_id=challenge.id).delete()
        db.session.commit()
        return super().delete(challenge)


# Earlier names of this plugin: "proxmox_instances" (deployed), then "labforge" (dev only).
OLD_NAMES = ("proxmox", "labforge")
TABLES = ("challenge", "instances", "events", "questions", "answers")  # (hint_links is new in ATLAS)
RENAMED_TABLES = tuple(("%s_%s" % (old, t), "atlas_%s" % t) for old in OLD_NAMES for t in TABLES)


@contextlib.contextmanager
def _schema_lock():
    """Let only one gunicorn worker at a time change the plugin's tables.

    Every worker loads the plugin, so with WORKERS > 1 they would otherwise race to rename
    tables or add columns. MySQL/MariaDB and PostgreSQL get a named database lock. SQLite
    (local testing, one process) needs none.
    """
    from sqlalchemy import text
    dialect = db.engine.dialect.name
    if dialect not in ("mysql", "mariadb", "postgresql"):
        yield
        return
    with db.engine.connect() as conn:
        if dialect == "postgresql":
            conn.execute(text("SELECT pg_advisory_lock(727274)"))
        else:
            got = conn.execute(text("SELECT GET_LOCK('ctfd_atlas_schema', 120)")).scalar()
            if got != 1:
                raise RuntimeError("ATLAS: timed out waiting for another worker to finish the schema update")
        try:
            yield
        finally:
            if dialect == "postgresql":
                conn.execute(text("SELECT pg_advisory_unlock(727274)"))
            else:
                conn.execute(text("SELECT RELEASE_LOCK('ctfd_atlas_schema')"))


def _migrate_from_old_name():
    """One-time move from the plugin's old names to ATLAS.

    Renames the tables (keeping all data) and switches existing challenges of type
    "proxmox" or "labforge" to "atlas". A table is renamed only while the old one exists
    and the new one does not, so this is safe on every start. Must run before db.create_all().
    """
    from sqlalchemy import inspect, text
    insp = inspect(db.engine)
    todo = []
    for old, new in RENAMED_TABLES:
        if insp.has_table(old) and not insp.has_table(new) and new not in [n for _, n in todo]:
            todo.append((old, new))
    if not todo and not insp.has_table("challenges"):
        return
    with db.engine.begin() as conn:
        for old, new in todo:
            conn.execute(text("ALTER TABLE %s RENAME TO %s" % (old, new)))
        if insp.has_table("challenges"):
            conn.execute(text("UPDATE challenges SET type = 'atlas' WHERE type IN ('proxmox', 'labforge')"))


def _add_missing_columns():
    """Tiny forward-only migration for tables created by an earlier version of this plugin."""
    from sqlalchemy import inspect, text
    wanted = {
        "atlas_instances": {"marker": "VARCHAR(64)", "cooldown_until": "DATETIME",
                            "running_at": "DATETIME", "ended_at": "DATETIME"},
        "atlas_challenge": {"service_scheme": "VARCHAR(8)", "service_path": "VARCHAR(255)",
                            "os_label": "VARCHAR(64)", "platform": "VARCHAR(255)", "release_date": "VARCHAR(10)"},
        "atlas_writeups": {"cost": "INTEGER"},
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
        with _schema_lock():
            _migrate_from_old_name()
            db.create_all()
            _add_missing_columns()
    CHALLENGE_CLASSES["atlas"] = ProxmoxChallengeType
    register_plugin_assets_directory(app, base_path="/plugins/atlas/assets/")
    from .routes import bp
    app.register_blueprint(bp)
    # Registers the Alpine component used by the player view (works in any theme).
    # ?v=<hash of the file> so browsers fetch the new copy after an update (assets are cached)
    with open(os.path.join(os.path.dirname(__file__), "assets", "instance.js"), "rb") as fh:
        version = hashlib.sha1(fh.read()).hexdigest()[:8]
    register_plugin_script("/plugins/atlas/assets/instance.js?v=" + version)
    register_admin_plugin_menu_bar("ATLAS", "/plugins/atlas/admin")
    register_admin_plugin_menu_bar("Log stream", "/plugins/atlas/admin/logs")
    # Admin pages: full width and the same colours as the player theme (?v= busts the browser cache).
    with open(os.path.join(os.path.dirname(__file__), "assets", "admin-theme.css"), "rb") as fh:
        css_version = hashlib.sha1(fh.read()).hexdigest()[:8]
    register_admin_plugin_stylesheet("/plugins/atlas/assets/admin-theme.css?v=" + css_version)
    register_admin_plugin_script("/plugins/atlas/admin/brand.js")
    # Admin > Submissions "Question answers" tab, Admin > Statistics tabs, login calendar
    for name in ("heatmap.js", "admin-extra.js"):
        with open(os.path.join(os.path.dirname(__file__), "assets", name), "rb") as fh:
            register_admin_plugin_script("/plugins/atlas/assets/%s?v=%s" % (name, hashlib.sha1(fh.read()).hexdigest()[:8]))
    # White-labelling: pages say "CTF" / "Powered by ShefLabs CTF", never the platform's own name.
    from . import branding
    branding.init_app(app)
    with open(os.path.join(os.path.dirname(__file__), "assets", "branding.js"), "rb") as fh:
        brand_version = hashlib.sha1(fh.read()).hexdigest()[:8]
    register_plugin_script("/plugins/atlas/assets/branding.js?v=" + brand_version)
    register_admin_plugin_script("/plugins/atlas/assets/branding.js?v=" + brand_version)  # Automated Training Lab Allocation System
    service.start_reaper(app)
    from . import notify
    notify.start_leaderboard_thread(app)
    from . import reports
    reports.start_thread(app)
