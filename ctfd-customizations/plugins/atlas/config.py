"""
Plugin settings.

Each setting is read from, in order:
  1. the HYPERVISOR_* environment variable, if set (lets ops pin values; shown read-only in the panel).
     The older PROXMOX_* names are still accepted.
  2. the value saved in Admin > ATLAS (CTF's config table, keys "proxmox_<name>")
  3. the default below

The API token secret is stored encrypted (Fernet, key derived from CTF's SECRET_KEY) and is
never sent back to the browser. If SECRET_KEY changes, re-enter the secret.
"""
import base64
import hashlib
import ipaddress
import os
import re

from flask import current_app, has_app_context

# name -> (type, default)
FIELDS = {
    "url": ("str", None),
    "token_id": ("str", None),
    "token_secret": ("secret", None),
    "verify_tls": ("bool", True),
    "ca_bundle": ("str", None),
    "pool": ("str", None),
    "name_prefix": ("str", "ctfd"),
    "vmid_min": ("int", 0),
    "vmid_max": ("int", 0),
    "full_clone": ("bool", False),
    "storage": ("str", None),
    "ip_allowlist": ("str", ""),
    "max_active_per_account": ("int", 2),
    "max_active_total": ("int", 50),
    "renew_minutes": ("int", 20),
    "cooldown_minutes": ("int", 30),
    # How users reach their machine (shown on every lab challenge)
    "connect_box_name": ("str", "SLCA Connect"),
    "connect_box_url": ("str", "https://practice.sheflabs.com"),
    "connect_notes": ("str", ""),
    # Time zone used to show exact times (challenge activity, reviews, writeups, admin pages)
    "display_timezone": ("str", "UTC"),
    # Writeups: who may read them, and whether an admin approves each one first
    "writeups_enabled": ("bool", True),
    "writeups_need_approval": ("bool", True),
    "writeups_visibility": ("str", "solvers"),       # solvers | everyone (non-solvers pay the writeup's cost)
    "writeups_default_cost": ("int", 0),              # points to read a writeup before solving (0 = free)
    # Public share page for each challenge (title, picture, description; no flags or machines)
    "share_enabled": ("bool", True),
    # Discord webhooks (stored encrypted, like the token secret)
    "discord_leaderboard_url": ("secret", None),
    "discord_activity_url": ("secret", None),
    "discord_security_url": ("secret", None),
    "discord_leaderboard_minutes": ("int", 60),
    "discord_leaderboard_size": ("int", 10),
    "provision_timeout": ("int", 300),
    "log_retention_days": ("int", 90),
}
DB_PREFIX = "proxmox_"
ENCRYPTED_MARK = "fernet:"


def env_name(field):
    return "HYPERVISOR_" + field.upper()


LEGACY_ENV_PREFIX = "PROXMOX_"


def env(name, default=None):
    """Read HYPERVISOR_<name>, falling back to the older PROXMOX_<name>."""
    for prefix in ("HYPERVISOR_", LEGACY_ENV_PREFIX):
        value = os.environ.get(prefix + name)
        if value not in (None, ""):
            return value
    return default


def _fernet():
    from cryptography.fernet import Fernet
    secret = str(current_app.config.get("SECRET_KEY") or "")
    key = hashlib.sha256(("ctfd-proxmox-instances|" + secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(value):
    return ENCRYPTED_MARK + _fernet().encrypt(value.encode()).decode()


def decrypt(value):
    if not value:
        return None
    if not value.startswith(ENCRYPTED_MARK):
        return None  # never trust an unencrypted value written by something else
    try:
        return _fernet().decrypt(value[len(ENCRYPTED_MARK):].encode()).decode()
    except Exception:  # noqa: BLE001 - wrong SECRET_KEY or tampered value
        return None


def _db_raw(field):
    if not has_app_context():
        return None
    from CTFd.utils import get_config
    value = get_config(DB_PREFIX + field)
    return None if value in (None, "") else str(value)


def source(field):
    """Where a field's current value comes from: 'env', 'panel' or 'default'."""
    if env(field.upper()) is not None:
        return "env"
    if _db_raw(field) is not None:
        return "panel"
    return "default"


def _raw(field):
    value = env(field.upper())
    if value is not None:
        return value
    value = _db_raw(field)
    if value is None:
        return None
    if FIELDS[field][0] == "secret":
        return decrypt(value)
    return value


def _coerce(field, value):
    kind, default = FIELDS[field]
    if value is None:
        return default
    if kind == "bool":
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if kind == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    return value


def get(field):
    return _coerce(field, _raw(field))


# --------------------------------------------------------------------------
# Validation used by the admin form
# --------------------------------------------------------------------------
INT_LIMITS = {
    "vmid_min": (0, 999999999),
    "vmid_max": (0, 999999999),
    "max_active_per_account": (1, 50),
    "max_active_total": (1, 10000),
    "renew_minutes": (1, 1440),
    "cooldown_minutes": (0, 1440),
    "provision_timeout": (30, 3600),
    "log_retention_days": (1, 3650),
    "writeups_default_cost": (0, 100000),
    "discord_leaderboard_minutes": (0, 10080),
    "discord_leaderboard_size": (1, 25),
}
_POOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_PREFIX_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,15}$")
_TOKEN_RE = re.compile(r"^[^\s@!]+@[^\s@!]+![A-Za-z0-9][A-Za-z0-9_.-]*$")
_STORAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def validate(field, value):
    """Return (clean_value, error). value is the submitted string ('' clears it)."""
    kind = FIELDS[field][0]
    value = "" if value is None else str(value).strip()
    if value == "":
        return "", None
    if kind == "bool":
        return ("true" if value.lower() in ("1", "true", "yes", "on") else "false"), None
    if kind == "int":
        try:
            n = int(value)
        except ValueError:
            return None, "must be a whole number"
        lo, hi = INT_LIMITS[field]
        if not lo <= n <= hi:
            return None, "must be between %d and %d" % (lo, hi)
        return str(n), None
    if field == "url":
        if not re.match(r"^https?://[A-Za-z0-9.\-\[\]:]+(:\d+)?/?$", value):
            return None, "must look like https://hypervisor.example.lan:8006"
        return value.rstrip("/"), None
    if field == "token_id":
        if not _TOKEN_RE.match(value):
            return None, "must look like user@realm!tokenname, e.g. ctfd@pve!students"
        return value, None
    if field == "token_secret":
        if len(value) > 200 or any(c.isspace() for c in value):
            return None, "does not look like a hypervisor token secret"
        return value, None
    if field == "display_timezone":
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(value)
        except Exception:  # noqa: BLE001
            return None, "must be a time zone name like UTC, Africa/Lagos or Europe/London"
        return value, None
    if field == "writeups_visibility":
        if value not in ("solvers", "everyone"):
            return None, "must be solvers or everyone"
        return value, None
    if field.startswith("discord_") and field.endswith("_url"):
        from .notify import WEBHOOK_RE
        if not WEBHOOK_RE.match(value):
            return None, "must be a Discord webhook URL like https://discord.com/api/webhooks/123.../abc..."
        return value, None
    if field == "connect_box_url":
        if value.lower() == "none":
            return "none", None
        if not re.match(r"^https?://[^\s\"'<>]{1,300}$", value):
            return None, "must be a web address starting with http:// or https://"
        return value, None
    if field == "connect_box_name":
        if len(value) > 60 or any(c in value for c in "<>\""):
            return None, "up to 60 characters, no < > or quotes"
        return value, None
    if field == "connect_notes":
        if len(value) > 2000:
            return None, "up to 2000 characters"
        return value, None
    if field == "pool":
        if not _POOL_RE.match(value):
            return None, "letters, digits, '-', '_' and '.' only"
        return value, None
    if field == "name_prefix":
        if not _PREFIX_RE.match(value):
            return None, "lowercase letters, digits and '-' only, up to 16 characters"
        return value, None
    if field == "storage":
        if not _STORAGE_RE.match(value):
            return None, "letters, digits, '-', '_' and '.' only"
        return value, None
    if field == "ip_allowlist":
        parts = [p.strip() for p in value.split(",") if p.strip()]
        for p in parts:
            try:
                ipaddress.ip_network(p, strict=False)
            except ValueError:
                return None, "'%s' is not a valid network like 10.50.0.0/24" % p
        return ",".join(parts), None
    if field == "ca_bundle":
        if len(value) > 500:
            return None, "path is too long"
        return value, None
    return value, None


class Settings:
    """Typed view over the effective settings (env > panel > default)."""

    @property
    def provider(self):
        # "proxmox" (default) or "mock" (in-memory, for local testing only). Environment only.
        value = (env("PROVIDER") or "proxmox").strip().lower()
        return "proxmox" if value in ("hypervisor", "real") else value

    @property
    def url(self):
        return get("url")

    @property
    def token_id(self):
        return get("token_id")

    @property
    def token_secret(self):
        return get("token_secret")

    @property
    def verify_tls(self):
        return get("verify_tls")

    @property
    def ca_bundle(self):
        return get("ca_bundle")

    @property
    def pool(self):
        return get("pool")

    @property
    def name_prefix(self):
        prefix = "".join(c for c in (get("name_prefix") or "ctfd").lower()
                         if c.isalnum() or c == "-")
        return prefix or "ctfd"

    @property
    def full_clone(self):
        return get("full_clone")

    @property
    def storage(self):
        return get("storage")

    @property
    def vmid_min(self):
        return get("vmid_min")

    @property
    def vmid_max(self):
        return get("vmid_max")

    @property
    def ip_allowlist(self):
        return [c.strip() for c in (get("ip_allowlist") or "").split(",") if c.strip()]

    @property
    def max_active_per_account(self):
        return max(1, get("max_active_per_account"))

    @property
    def max_active_total(self):
        return max(1, get("max_active_total"))

    @property
    def renew_minutes(self):
        return max(1, get("renew_minutes"))

    @property
    def cooldown_minutes(self):
        """Wait after a machine ends (user stop or time up) before the same account can
        start that challenge's machine again. 0 turns it off. Admins are never held back."""
        return max(0, get("cooldown_minutes"))

    @property
    def connect_box_name(self):
        return get("connect_box_name") or ""

    @property
    def connect_box_url(self):
        value = get("connect_box_url") or ""
        return "" if value.lower() == "none" else value

    @property
    def connect_notes(self):
        return get("connect_notes") or ""

    @property
    def provision_timeout(self):
        return max(30, get("provision_timeout"))

    @property
    def log_retention_days(self):
        return max(1, get("log_retention_days"))

    # Reaper knobs stay environment-only (read before an app context exists).
    @property
    def reaper_enabled(self):
        return (env("DISABLE_REAPER") or "").strip().lower() not in (
            "1", "true", "yes", "on")

    @property
    def reaper_interval(self):
        try:
            return max(5, int(env("REAPER_INTERVAL") or 30))
        except ValueError:
            return 30

    def problems(self):
        """Human readable configuration problems (empty list when fine)."""
        if self.provider == "mock":
            return [] if self.pool else ["Pick a pool in Admin > ATLAS."]
        out = []
        if self.provider != "proxmox":
            out.append("HYPERVISOR_PROVIDER must be unset or 'mock'.")
        for label, value in (("Hypervisor URL", self.url), ("API token ID", self.token_id),
                             ("API token secret", self.token_secret), ("Pool", self.pool)):
            if not value:
                out.append("%s is not set." % label)
        if _db_raw("token_secret") and not env("TOKEN_SECRET") \
                and self.token_secret is None:
            out.append("The saved API token secret can no longer be read (CTF's SECRET_KEY "
                       "changed?). Enter it again.")
        if self.vmid_min and self.vmid_max and self.vmid_min >= self.vmid_max:
            out.append("VM ID range: the minimum must be lower than the maximum.")
        return out


settings = Settings()
