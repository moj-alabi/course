"""
Event log for troubleshooting. Every lifecycle step, failure and admin action is stored with:
  who the machine belongs to (user, team/account), the challenge, the instance / VM,
  and who triggered the event (student, admin or the system) with their IP.
Names are copied into the row so the log still reads correctly after a user or challenge is deleted.
"""
import logging

from flask import has_request_context

from CTFd.models import Challenges, Teams, Users, db

from .config import settings
from .models import ProxmoxEvent, utcnow

log = logging.getLogger("CTFd.plugins.proxmox_instances")

LEVELS = ("info", "warning", "error")


def _scrub(text):
    """Never let the API token secret end up in the log."""
    if not text:
        return text
    text = str(text)
    try:
        secret = settings.token_secret
    except Exception:  # noqa: BLE001
        secret = None
    if secret and len(secret) >= 6:
        text = text.replace(secret, "***")
    return text


def _actor():
    if not has_request_context():
        return "system", None, None, None
    from CTFd.utils.user import get_current_user, get_ip, is_admin
    try:
        user = get_current_user()
        ip = get_ip()
    except Exception:  # noqa: BLE001
        return "system", None, None, None
    if user is None:
        return "anonymous", None, None, ip
    return ("admin" if is_admin() else "student"), user.id, user.name, ip


def record(action, message, level="info", inst=None, challenge=None, user=None, detail=None,
           vmid=None, node=None):
    """Store one event. Never raises: logging must not break the action being logged."""
    try:
        if level not in LEVELS:
            level = "info"
        user_id = inst.user_id if inst is not None else (user.id if user is not None else None)
        account_id = inst.account_id if inst is not None else (user.account_id if user is not None else None)
        challenge_id = inst.challenge_id if inst is not None else (challenge.id if challenge is not None else None)
        u = user if (user is not None and user.id == user_id) else (Users.query.get(user_id) if user_id else None)
        team = Teams.query.get(u.team_id) if (u is not None and u.team_id) else None
        chal = challenge if (challenge is not None and challenge.id == challenge_id) else (
            Challenges.query.get(challenge_id) if challenge_id else None)
        kind, actor_id, actor_name, ip = _actor()
        ev = ProxmoxEvent(
            created_at=utcnow(), level=level, action=action[:32],
            message=_scrub(message)[:300], detail=_scrub(detail)[:4000] if detail else None,
            actor_kind=kind, actor_id=actor_id, actor_name=actor_name, actor_ip=ip,
            user_id=user_id, user_name=u.name if u else None,
            account_id=account_id, team_name=team.name if team else None,
            challenge_id=challenge_id, challenge_name=chal.name if chal else None,
            instance_id=inst.id if inst is not None else None,
            vmid=vmid if vmid is not None else (inst.vmid if inst is not None else None),
            node=node if node is not None else (inst.node if inst is not None else None),
        )
        db.session.add(ev)
        db.session.commit()
        getattr(log, "warning" if level == "warning" else level)(
            "[%s] %s (user=%s challenge=%s instance=%s vm=%s by %s)", action, ev.message,
            ev.user_name, ev.challenge_name, ev.instance_id, ev.vmid, kind)
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        log.error("could not store event %s: %s", action, exc)


def prune(days):
    """Delete events older than `days`. Returns how many were removed."""
    from datetime import timedelta
    cutoff = utcnow() - timedelta(days=max(1, int(days)))
    n = ProxmoxEvent.query.filter(ProxmoxEvent.created_at < cutoff).delete(synchronize_session=False)
    db.session.commit()
    return n
