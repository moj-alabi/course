"""
Discord notifications. Three optional webhooks, set in Admin > ATLAS > Discord:

  leaderboard  the top players/teams, posted every N minutes (only when it changed) or on demand
  activity     final flags (with first blood), questions answered, hints unlocked
  security     logins (with IP address), failed logins, registrations, password reset requests,
               ATLAS settings changes

Messages are sent from a background thread so a slow or unreachable Discord never delays a
player's request. Webhook URLs are stored encrypted and never sent back to the browser.
"""
import hashlib
import logging
import queue
import re
import threading
import time
from datetime import datetime, timezone

from flask import has_request_context, request

from . import config as cfg

log = logging.getLogger("CTFd.plugins.atlas")

CHANNELS = ("leaderboard", "activity", "security")
WEBHOOK_RE = re.compile(r"^https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/webhooks/\d{5,30}/[A-Za-z0-9_\-]{20,120}$")
COLORS = {"flag": 0x2E9E5B, "first": 0xF5B301, "question": 0x3B82F6, "hint": 0xE5484D,
          "login": 0x5470C6, "admin": 0xA855F7, "fail": 0xC0392B, "info": 0xEC672C}
TIMEOUT = 6
QUEUE_MAX = 500

_queue = queue.Queue(maxsize=QUEUE_MAX)
_worker = None
_worker_lock = threading.Lock()


def url_for_channel(channel):
    return cfg.get("discord_%s_url" % channel) or None


def enabled(channel):
    return bool(url_for_channel(channel))


def md(text, limit=100):
    """Plain text safe for Discord markdown (no formatting, links or mentions sneak in)."""
    text = re.sub(r"\s+", " ", str(text if text is not None else "")).strip()
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    return re.sub(r"([\\*_~`|>\[\]()#@<:-])", r"\\\1", text)


def _brand():
    try:
        from CTFd.utils import get_config
        return (get_config("ctf_name") or "CTF")[:80]
    except Exception:  # noqa: BLE001
        return "CTF"


def site_url():
    """The public address of the CTF, for links in messages (remembered from real requests)."""
    root = None
    if has_request_context():
        root = request.url_root.rstrip("/")
        _remember_root(root)
    if not root:
        root = _kv_get("site_url")
    return root


_root_seen = None


def _remember_root(root):
    global _root_seen
    if root and root != _root_seen and not root.startswith(("http://localhost", "http://127.")):
        _root_seen = root
        try:
            _kv_set("site_url", root)
        except Exception:  # noqa: BLE001
            pass


def _kv_get(key):
    from .models import AtlasKV
    row = AtlasKV.query.get(key)
    return row.value if row else None


def _kv_set(key, value):
    from CTFd.models import db
    from .models import AtlasKV
    row = AtlasKV.query.get(key)
    if row is None:
        db.session.add(AtlasKV(key=key, value=value))
    else:
        row.value = value
    db.session.commit()


def _claim(key):
    """True for exactly one worker per key."""
    from sqlalchemy.exc import IntegrityError
    from CTFd.models import db
    from .models import AtlasKV
    try:
        db.session.add(AtlasKV(key=key, value="1"))
        db.session.commit()
        return True
    except IntegrityError:
        db.session.rollback()
        return False


# --------------------------------------------------------------------------
# Delivery
# --------------------------------------------------------------------------
def _payload(embed):
    embed = dict(embed)
    embed.setdefault("timestamp", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    embed.setdefault("footer", {"text": "Powered by ShefLabs CTF"})
    return {"username": _brand(), "embeds": [embed], "allowed_mentions": {"parse": []}}


def deliver(url, payload):
    """POST one message. Returns (ok, error). Waits once if Discord asks us to slow down."""
    import requests
    for attempt in range(2):
        try:
            r = requests.post(url, json=payload, timeout=TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            return False, "Discord could not be reached (%s)" % type(exc).__name__
        if r.status_code in (200, 204):
            return True, None
        if r.status_code == 429 and attempt == 0:
            try:
                wait = float((r.json() or {}).get("retry_after", 1))
            except Exception:  # noqa: BLE001
                wait = 1.0
            time.sleep(min(max(wait, 0.5), 5.0))
            continue
        if r.status_code in (401, 403, 404):
            return False, "Discord rejected the webhook (HTTP %d). Check the URL; the webhook may have been deleted." % r.status_code
        return False, "Discord answered HTTP %d" % r.status_code
    return False, "Discord is rate limiting this webhook"


def _run():
    while True:
        url, payload = _queue.get()
        try:
            ok, err = deliver(url, payload)
            if not ok:
                log.warning("discord: %s", err)
        except Exception as exc:  # noqa: BLE001
            log.warning("discord: send failed: %s", exc)
        finally:
            _queue.task_done()


def _ensure_worker():
    global _worker
    if _worker is not None and _worker.is_alive():
        return
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run, name="atlas-discord", daemon=True)
            _worker.start()


def send(channel, embed):
    """Queue a message for one channel. Never raises; does nothing if the channel is not set up."""
    try:
        url = url_for_channel(channel)
        if not url:
            return False
        _ensure_worker()
        _queue.put_nowait((url, _payload(embed)))
        return True
    except queue.Full:
        log.warning("discord: queue full, dropped a %s message", channel)
    except Exception as exc:  # noqa: BLE001
        log.warning("discord: could not queue a %s message: %s", channel, exc)
    return False


def flush(timeout=10):
    """Wait until queued messages are sent (used by tests)."""
    end = time.time() + timeout
    while _queue.unfinished_tasks and time.time() < end:
        time.sleep(0.02)


# --------------------------------------------------------------------------
# Who / where
# --------------------------------------------------------------------------
def _who(user):
    from CTFd.utils.config import is_teams_mode
    name = md(user.name, 60)
    if is_teams_mode() and getattr(user, "team", None) is not None:
        name += " (team %s)" % md(user.team.name, 60)
    return name


def _quiet(user):
    """Admins and hidden accounts are not announced in the activity channel."""
    return user is None or user.type == "admin" or bool(user.hidden) or bool(user.banned)


def _client_fields():
    from CTFd.utils.user import get_ip
    fields = [{"name": "IP address", "value": md(get_ip(), 64) or "unknown", "inline": True}]
    ua = request.headers.get("User-Agent", "")
    if ua:
        fields.append({"name": "Browser", "value": md(ua, 180), "inline": False})
    return fields


# --------------------------------------------------------------------------
# Activity
# --------------------------------------------------------------------------
def solve(user, challenge, first_blood=False):
    if _quiet(user) or not enabled("activity"):
        return
    base = site_url()
    embed = {
        "title": ("First blood! " if first_blood else "") + "Challenge solved",
        "description": "**%s** captured the final flag of **%s**." % (_who(user), md(challenge.name)),
        "color": COLORS["first" if first_blood else "flag"],
        "fields": [{"name": "Category", "value": md(challenge.category, 60) or "-", "inline": True},
                   {"name": "Points", "value": str(int(challenge.value or 0)), "inline": True}],
    }
    if base:
        embed["url"] = base + "/challenges#" + _anchor(challenge)
    send("activity", embed)


def question(user, challenge, number, points):
    if _quiet(user) or not enabled("activity"):
        return
    send("activity", {
        "title": "Question answered",
        "description": "**%s** answered question %d of **%s** (+%d points)." % (_who(user), number, md(challenge.name), points),
        "color": COLORS["question"],
    })


def hint(user, challenge, number, cost):
    if _quiet(user) or not enabled("activity"):
        return
    send("activity", {
        "title": "Hint unlocked",
        "description": "**%s** unlocked hint %d of **%s**%s." % (
            _who(user), number, md(challenge.name), (" (-%d points)" % cost) if cost else ""),
        "color": COLORS["hint"],
    })


def _anchor(challenge):
    from urllib.parse import quote
    return quote("%s-%d" % (challenge.name, challenge.id))


# --------------------------------------------------------------------------
# Security
# --------------------------------------------------------------------------
def login_ok(user):
    if not enabled("security"):
        return
    admin = user.type == "admin"
    send("security", {
        "title": "Admin login" if admin else "Login",
        "description": "**%s** logged in." % md(user.name, 60),
        "color": COLORS["admin" if admin else "login"],
        "fields": [{"name": "Account", "value": "admin" if admin else "player", "inline": True}] + _client_fields(),
    })


def login_failed(name):
    if not enabled("security"):
        return
    send("security", {
        "title": "Failed login",
        "description": "Wrong name or password for **%s**." % (md(name, 60) or "(blank)"),
        "color": COLORS["fail"],
        "fields": _client_fields(),
    })


def registered(user):
    if not enabled("security"):
        return
    send("security", {
        "title": "New registration",
        "description": "**%s** created an account." % md(user.name, 60),
        "color": COLORS["info"],
        "fields": _client_fields(),
    })


def reset_requested():
    if not enabled("security"):
        return
    send("security", {"title": "Password reset requested", "description": "Someone asked for a password reset email.",
                       "color": COLORS["info"], "fields": _client_fields()})


def settings_changed(admin_name, fields):
    if not enabled("security"):
        return
    send("security", {"title": "ATLAS settings changed",
                       "description": "**%s** changed: %s" % (md(admin_name, 60), md(", ".join(fields), 400)),
                       "color": COLORS["admin"]})


# --------------------------------------------------------------------------
# Leaderboard
# --------------------------------------------------------------------------
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def leaderboard_embed(size=None):
    from . import insights
    size = size or cfg.get("discord_leaderboard_size") or 10
    rows = insights.rankings("global")[:size]
    teams = insights.teams_mode()
    if rows:
        lines = []
        for r in rows:
            extra = "%d solved" % r["solved"]
            if r.get("questions"):
                extra += ", %d questions" % r["questions"]
            lines.append("%s **%s** · %d P · %s" % (MEDALS.get(r["rank"], "`#%d`" % r["rank"]), md(r["name"], 40),
                                                     r["points"], extra))
        desc = "\n".join(lines)
    else:
        desc = "No points scored yet."
    embed = {"title": "%s leaderboard (top %d %s)" % (_brand(), size, "teams" if teams else "players"),
             "description": desc[:4000], "color": COLORS["info"]}
    base = site_url()
    if base:
        embed["url"] = base + "/scoreboard"
    signature = hashlib.sha1(desc.encode()).hexdigest()
    return embed, signature


def post_leaderboard(force=False):
    """Post the leaderboard now. Unless forced, skip it when nothing changed since the last post.

    Returns (posted, error). Sent directly (not queued) so the admin sees any error.
    """
    url = url_for_channel("leaderboard")
    if not url:
        return False, "No leaderboard webhook is set."
    embed, signature = leaderboard_embed()
    if not force and _kv_get("discord_lb_sig") == signature:
        return False, None
    ok, err = deliver(url, _payload(embed))
    if ok:
        _kv_set("discord_lb_sig", signature)
    return ok, err


def leaderboard_tick(now=None):
    """Called every minute by every worker. Exactly one worker posts per interval."""
    minutes = cfg.get("discord_leaderboard_minutes") or 0
    if minutes <= 0 or not enabled("leaderboard"):
        return False
    slot = int((now or time.time()) // (minutes * 60))
    if not _claim("discord_lb:%d:%d" % (minutes, slot)):
        return False
    _prune_claims()
    posted, err = post_leaderboard(force=False)
    if err:
        log.warning("discord leaderboard: %s", err)
    return posted


def _prune_claims():
    from CTFd.models import db
    from .models import AtlasKV, utcnow
    from datetime import timedelta
    try:
        AtlasKV.query.filter(AtlasKV.key.like("discord_lb:%"),
                             AtlasKV.updated_at < utcnow() - timedelta(days=2)).delete(synchronize_session=False)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()


_lb_started = False


def start_leaderboard_thread(app):
    global _lb_started
    from .config import settings
    if _lb_started or not settings.reaper_enabled:   # same switch as the machine reaper (off in tests)
        return
    _lb_started = True

    def loop():
        while True:
            time.sleep(60)
            try:
                with app.app_context():
                    leaderboard_tick()
                    from CTFd.models import db
                    db.session.remove()
            except Exception as exc:  # noqa: BLE001
                log.warning("discord leaderboard pass failed: %s", exc)

    threading.Thread(target=loop, name="atlas-discord-leaderboard", daemon=True).start()


def test_message(channel):
    url = url_for_channel(channel)
    if not url:
        return False, "No webhook is set for this channel."
    names = {"leaderboard": "Leaderboard", "activity": "Player activity", "security": "Security"}
    return deliver(url, _payload({"title": "Test message",
                                  "description": "%s messages from %s will appear in this channel." % (names[channel], md(_brand())),
                                  "color": COLORS["info"]}))
