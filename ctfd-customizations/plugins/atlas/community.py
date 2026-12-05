"""
The challenge page's extra tabs and favorites:

  Reviews    the platform's own challenge ratings (thumbs up / down and a review; only after solving)
  Writeups   walkthroughs by users who solved the challenge, and official ones by admins
  Activity   what you did on this challenge (with what you typed) and what everyone did (no answers shown)
  Favorites the heart on a challenge; listed on the user's profile
"""
from CTFd.models import Challenges, Fails, Hints, Ratings, Solves, Tracking, Unlocks, Users, db
from CTFd.utils import get_config
from CTFd.utils.challenges import get_solve_ids_for_user_id
from CTFd.utils.user import get_current_user, is_admin

from . import config as cfg
from .models import AtlasAnswer, AtlasFavorite, AtlasQuestion, AtlasWriteup, ProxmoxEvent, utcnow


class NotAllowed(Exception):
    pass


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def challenge_for(user, challenge_id):
    """A challenge this user may open (any type), or raise NotAllowed."""
    from CTFd.utils.config import is_teams_mode
    chal = Challenges.query.filter_by(id=challenge_id).first()
    if chal is None or (chal.state != "visible" and not is_admin()):
        raise NotAllowed("Challenge not found")
    prereqs = (chal.requirements or {}).get("prerequisites", [])
    if prereqs and not is_admin() and not set(prereqs) <= get_solve_ids_for_user_id(user.id):
        raise NotAllowed("Challenge not found")
    if is_teams_mode() and user.team_id is None and not is_admin():
        raise NotAllowed("Join or create a team first.")
    return chal


def solved(user, challenge_id):
    return int(challenge_id) in get_solve_ids_for_user_id(user.id)


def _quiet_ids():
    return {uid for (uid,) in db.session.query(Users.id).filter(db.or_(Users.hidden.is_(True), Users.banned.is_(True),
                                                                       Users.type == "admin")).all()}


# --------------------------------------------------------------------------
# Reviews (the platform's Ratings table)
# --------------------------------------------------------------------------
def reviews(chal, user):
    mode = get_config("challenge_ratings", default="public") or "public"
    if mode == "disabled":
        return {"mode": "disabled"}
    rows = Ratings.query.filter_by(challenge_id=chal.id).order_by(Ratings.date.desc()).all()
    quiet = _quiet_ids()
    names = dict(db.session.query(Users.id, Users.name).filter(Users.id.in_({r.user_id for r in rows} or {0})).all())
    counted = [r for r in rows if r.user_id not in quiet or r.user_id == user.id]
    up = sum(1 for r in counted if r.value > 0)
    mine = next((r for r in rows if r.user_id == user.id), None)
    show_all = mode == "public" or is_admin()
    listed = [r for r in rows if (show_all and (r.user_id not in quiet or is_admin())) or r.user_id == user.id]
    return {
        "mode": mode,
        "summary": {"up": up, "down": len(counted) - up, "count": len(counted),
                    "liked": int(round(100.0 * up / len(counted))) if counted else None} if show_all else None,
        "mine": {"value": mine.value, "review": mine.review or "", "date": _iso(mine.date)} if mine else None,
        "can_rate": is_admin() or solved(user, chal.id),
        "reviews": [{"name": names.get(r.user_id, "?"), "mine": r.user_id == user.id, "value": r.value,
                     "review": r.review or "", "date": _iso(r.date)} for r in listed if (r.review or r.user_id == user.id)],
    }


# --------------------------------------------------------------------------
# Writeups
# --------------------------------------------------------------------------
def _render(md):
    from CTFd.utils.config.pages import build_markdown
    return build_markdown(md or "", sanitize=True)


def writeup_dict(w, user, full=True):
    return {"id": w.id, "title": w.title, "author": w.author_name, "mine": user is not None and w.user_id == user.id,
            "official": bool(w.official), "status": w.status, "note": w.note if (is_admin() or (user and w.user_id == user.id)) else None,
            "link": w.link, "html": _render(w.body) if full else None, "body": w.body if (is_admin() or (user and w.user_id == user.id)) else None,
            "created_at": _iso(w.created_at), "updated_at": _iso(w.updated_at), "challenge_id": w.challenge_id}


def writeups(chal, user):
    if not cfg.get("writeups_enabled"):
        return {"enabled": False}
    has_solved = is_admin() or solved(user, chal.id)
    can_read = has_solved or cfg.get("writeups_visibility") == "everyone"
    rows = AtlasWriteup.query.filter_by(challenge_id=chal.id).order_by(AtlasWriteup.official.desc(), AtlasWriteup.created_at).all()
    visible = [w for w in rows if is_admin() or w.status == "approved" or w.user_id == user.id]
    approved = [w for w in rows if w.status == "approved"]
    return {
        "enabled": True, "can_read": can_read, "can_write": has_solved, "need_approval": bool(cfg.get("writeups_need_approval")),
        "visibility": cfg.get("writeups_visibility"), "admin": is_admin(),
        "count": len(approved), "official_count": sum(1 for w in approved if w.official),
        "writeups": [writeup_dict(w, user) for w in visible] if can_read else
                    [writeup_dict(w, user) for w in visible if w.user_id == user.id],
    }


def save_writeup(chal, user, data, writeup_id=None):
    import re
    if not cfg.get("writeups_enabled"):
        raise NotAllowed("Writeups are turned off.")
    if not (is_admin() or solved(user, chal.id)):
        raise NotAllowed("Solve the challenge first, then share how you did it.")
    title = re.sub(r"\s+", " ", str(data.get("title") or "")).strip()[:200]
    body = str(data.get("body") or "").strip()
    link = str(data.get("link") or "").strip()[:500]
    if len(title) < 3:
        raise ValueError("Give the writeup a title.")
    if len(body) < 20 and not link:
        raise ValueError("Write at least a few sentences, or add a link.")
    if len(body) > 50000:
        raise ValueError("The writeup is too long (50,000 characters at most).")
    if link and not re.match(r"^https?://[^\s\"'<>]{3,490}$", link):
        raise ValueError("The link must start with http:// or https://.")
    if writeup_id:
        w = AtlasWriteup.query.filter_by(id=writeup_id, challenge_id=chal.id).first()
        if w is None or (w.user_id != user.id and not is_admin()):
            raise NotAllowed("Writeup not found")
    else:
        w = AtlasWriteup(challenge_id=chal.id, user_id=user.id, author_name=user.name)
        db.session.add(w)
    w.title, w.body, w.link = title, body, link or None
    w.official = bool(data.get("official")) and is_admin()
    if is_admin():
        w.status = "approved"
        w.reviewed_by = user.name
    else:
        w.status = "pending" if cfg.get("writeups_need_approval") else "approved"
        w.note = None
    w.updated_at = utcnow()
    db.session.commit()
    return w


def set_status(w, status, note, admin):
    if status not in ("approved", "rejected", "pending"):
        raise ValueError("Unknown status")
    w.status, w.note, w.reviewed_by = status, (note or "")[:500] or None, admin.name
    db.session.commit()
    return w


def pending_writeups():
    rows = (db.session.query(AtlasWriteup, Challenges.name).join(Challenges, Challenges.id == AtlasWriteup.challenge_id)
            .order_by(AtlasWriteup.status != "pending", AtlasWriteup.created_at.desc()).limit(300).all())
    return [dict(writeup_dict(w, None, full=False), challenge=cn) for w, cn in rows]


# --------------------------------------------------------------------------
# Activity on one challenge
# --------------------------------------------------------------------------
def activity(chal, user):
    """mine: everything this user (or their team) did here; everyone: solves and right answers by others."""
    from CTFd.utils.config import is_teams_mode
    from CTFd.utils.config.visibility import scores_visible
    team = is_teams_mode() and user.team_id
    member_ids = [u.id for u in Users.query.filter_by(team_id=user.team_id).all()] if team else [user.id]
    names = dict(db.session.query(Users.id, Users.name).all())
    qnum = {q.id: n for n, q in enumerate(AtlasQuestion.query.filter_by(challenge_id=chal.id)
                                          .order_by(AtlasQuestion.position, AtlasQuestion.id).all(), start=1)}
    hints = {h.id: n for n, h in enumerate(Hints.query.filter_by(challenge_id=chal.id).order_by(Hints.id).all(), start=1)}
    mine = []

    def add(kind, when, text, who=None, extra=None):
        """Teammates see each other's progress; what someone typed and their machine stay theirs."""
        if not when:
            return
        own = who is None or who == user.id
        if kind == "machine" and not own:
            return
        mine.append({"kind": kind, "date": _iso(when), "text": text, "who": names.get(who) if team and who and not own else None,
                     "extra": extra if own else None, "private": kind in ("machine", "wrong flag", "wrong answer", "opened", "hint")})

    for t in Tracking.query.filter(Tracking.type == "challenges.open", Tracking.target == chal.id,
                                   Tracking.user_id.in_(member_ids)).all():
        add("opened", t.date, "Opened the challenge", t.user_id)
    for s in Solves.query.filter(Solves.challenge_id == chal.id, Solves.user_id.in_(member_ids)).all():
        add("final flag", s.date, "Captured the final flag (+%d)" % (chal.value or 0), s.user_id)
    for f in Fails.query.filter(Fails.challenge_id == chal.id, Fails.user_id.in_(member_ids)).all():
        add("wrong flag", f.date, "Wrong flag", f.user_id, (f.provided or "")[:200])
    for a in AtlasAnswer.query.filter(AtlasAnswer.challenge_id == chal.id, AtlasAnswer.user_id.in_(member_ids)).all():
        add("answer" if a.correct else "wrong answer", a.date,
            ("Answered Q%s" if a.correct else "Wrong answer to Q%s") % qnum.get(a.question_id, "?"), a.user_id, (a.provided or "")[:200])
    for un in Unlocks.query.filter(Unlocks.type == "hints", Unlocks.target.in_(list(hints) or [0]),
                                   Unlocks.user_id.in_(member_ids)).all():
        add("hint", un.date, "Unlocked hint %d" % hints.get(un.target, 0), un.user_id)
    for e in ProxmoxEvent.query.filter(ProxmoxEvent.challenge_id == chal.id, ProxmoxEvent.user_id.in_(member_ids),
                                       ProxmoxEvent.action.in_(("start_requested", "running", "extended", "stopped",
                                                                "expired", "failed", "deleted"))).all():
        add("machine", e.created_at, {"start_requested": "Asked for a machine", "running": "Machine ready",
                                      "extended": "Extended the machine", "stopped": "Stopped the machine",
                                      "expired": "Machine time ran out", "failed": "Machine failed to start",
                                      "deleted": "Machine removed"}.get(e.action, e.action), e.user_id)
    for r in Ratings.query.filter(Ratings.challenge_id == chal.id, Ratings.user_id.in_(member_ids)).all():
        add("review", r.date, "Rated it %s" % ("up" if r.value > 0 else "down"), r.user_id)
    for w in AtlasWriteup.query.filter(AtlasWriteup.challenge_id == chal.id, AtlasWriteup.user_id.in_(member_ids)).all():
        add("writeup", w.created_at, "Submitted the writeup \"%s\" (%s)" % (w.title, w.status), w.user_id)
    mine.sort(key=lambda x: x["date"], reverse=True)

    everyone = []
    if is_admin() or scores_visible():
        quiet = _quiet_ids() if not is_admin() else set()
        solves = Solves.query.filter_by(challenge_id=chal.id).order_by(Solves.date).all()
        first = True
        for s in solves:
            if s.user_id in quiet:
                continue
            everyone.append({"kind": "first blood" if first else "final flag", "date": _iso(s.date),
                             "who": names.get(s.user_id), "text": "captured the final flag" + (" first" if first else "")})
            first = False
        for a in AtlasAnswer.query.filter(AtlasAnswer.challenge_id == chal.id, AtlasAnswer.solved_key.isnot(None)).all():
            if a.user_id in quiet:
                continue
            everyone.append({"kind": "answer", "date": _iso(a.date), "who": names.get(a.user_id),
                             "text": "answered Q%s" % qnum.get(a.question_id, "?")})
        everyone.sort(key=lambda x: x["date"], reverse=True)
    return {"mine": mine, "everyone": everyone[:300], "team": bool(team),
            "opened_by": db.session.query(db.func.count(db.distinct(Tracking.user_id)))
            .filter(Tracking.type == "challenges.open", Tracking.target == chal.id).scalar() or 0}


# --------------------------------------------------------------------------
# Favorites
# --------------------------------------------------------------------------
def toggle_favorite(user, chal):
    f = AtlasFavorite.query.get((user.id, chal.id))
    if f:
        db.session.delete(f)
        db.session.commit()
        return False
    db.session.add(AtlasFavorite(user_id=user.id, challenge_id=chal.id))
    db.session.commit()
    return True


def favorites(user):
    rows = (db.session.query(AtlasFavorite, Challenges).join(Challenges, Challenges.id == AtlasFavorite.challenge_id)
            .filter(AtlasFavorite.user_id == user.id).order_by(AtlasFavorite.created_at.desc()).all())
    done = get_solve_ids_for_user_id(user.id)
    out = []
    for f, c in rows:
        if c.state != "visible" and not is_admin():
            continue
        out.append({"id": c.id, "name": c.name, "category": c.category, "value": c.value, "type": c.type,
                    "solved": c.id in done, "added": _iso(f.created_at)})
    return out
