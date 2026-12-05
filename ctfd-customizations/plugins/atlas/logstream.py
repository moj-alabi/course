"""
Log stream (Admin > Log stream): every log and user action in one list, newest first, searchable.

Sources: logins / visits / failed logins, registrations, flag submissions, question answers, hints, challenges
opened, ratings, writeups, awards, notifications, and the ATLAS event log (machines, settings, reports, ...).
Read-only; built from the tables that already hold this information.
"""
from datetime import datetime

from CTFd.models import Awards, Challenges, Notifications, Ratings, Submissions, Tracking, Unlocks, Users, db
from CTFd.models import Hints

from . import geo
from .models import AtlasAnswer, AtlasLogin, AtlasQuestion, AtlasWriteup, ProxmoxEvent

SOURCES = [
    ("login", "Logins"), ("account", "Registrations"), ("flag", "Flag submissions"), ("answer", "Question answers"),
    ("hint", "Hints"), ("opened", "Challenges opened"), ("rating", "Ratings"), ("writeup", "Writeups"),
    ("award", "Awards"), ("notification", "Notifications"), ("system", "System (ATLAS event log)"),
]
SOURCE_KEYS = [k for k, _ in SOURCES]
# ATLAS events already shown through their own source
_DUPLICATE_EVENTS = ("question_correct", "question_wrong", "hint_unlocked", "writeup_saved")


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ") if dt else None   # microseconds, so "after" never repeats an entry


def _parse(iso):
    if not iso:
        return None
    try:
        return datetime.strptime(iso.replace("Z", "")[:26], "%Y-%m-%dT%H:%M:%S.%f")
    except ValueError:
        try:
            return datetime.strptime(iso.replace("Z", "")[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return None


def _like(v):
    v = (v or "").strip()[:100].replace("%", "").replace("_", "")
    return "%" + v + "%" if v else None


def stream(f, sources=None, before=None, after=None, limit=100):
    """f: since, until, user, challenge, ip, q, level. Returns (entries newest first, has_more)."""
    sources = SOURCE_KEYS if sources is None else [s for s in sources if s in SOURCE_KEYS]
    before, after = _parse(before), _parse(after)
    per = limit * (6 if f.get("q") else 1) + 1
    names = dict(db.session.query(Users.id, Users.name).all())
    chals = dict(db.session.query(Challenges.id, Challenges.name).all())
    user_ids = None
    if _like(f.get("user")):
        user_ids = {uid for (uid,) in db.session.query(Users.id).filter(db.or_(Users.name.ilike(_like(f["user"])),
                                                                               Users.email.ilike(_like(f["user"])))).all()}
    chal_ids = None
    if _like(f.get("challenge")):
        chal_ids = {cid for (cid,) in db.session.query(Challenges.id).filter(Challenges.name.ilike(_like(f["challenge"]))).all()}
    ipl = _like(f.get("ip"))
    out = []

    def window(q, col):
        if f.get("since"):
            q = q.filter(col >= f["since"])
        if f.get("until"):
            q = q.filter(col < f["until"])
        if before:
            q = q.filter(col < before)
        if after:
            q = q.filter(col > after)
        return q.order_by(col.desc()).limit(per)

    def who(q, col):
        return q.filter(col.in_(user_ids or {0})) if user_ids is not None else q

    def what(q, col):
        return q.filter(col.in_(chal_ids or {0})) if chal_ids is not None else q

    def where(q, col):
        return q.filter(col.ilike(ipl)) if ipl else q

    def add(src, kind, when, text, user_id=None, challenge_id=None, ip=None, detail=None, level="info", user_name=None):
        out.append({"t": _iso(when), "src": src, "kind": kind, "level": level,
                    "user": user_name or (names.get(user_id) if user_id else None), "user_id": user_id,
                    "challenge": chals.get(challenge_id) if challenge_id else None, "challenge_id": challenge_id,
                    "ip": ip, "country": (geo.lookup(ip) or {}).get("country") if ip else None,
                    "text": text, "detail": detail})

    only_chal = chal_ids is not None
    if "login" in sources and not only_chal:
        q = where(who(AtlasLogin.query.filter(AtlasLogin.kind != "register"), AtlasLogin.user_id), AtlasLogin.ip)
        if user_ids is not None:   # failed logins of unknown names: match the name typed too
            q = AtlasLogin.query.filter(AtlasLogin.kind != "register", db.or_(AtlasLogin.user_id.in_(user_ids or {0}),
                                                                             AtlasLogin.name.ilike(_like(f["user"]))))
            q = where(q, AtlasLogin.ip)
        for r in window(q, AtlasLogin.date).all():
            add("login", {"login": "login", "visit": "visit", "failed": "failed login"}.get(r.kind, r.kind), r.date,
                {"login": "Logged in", "visit": "Came back (still logged in)", "failed": "Wrong password for \"%s\"" % (r.name or "")}.get(r.kind, r.kind),
                r.user_id, None, r.ip, (r.user_agent or "")[:200], "warning" if r.kind == "failed" else "info", r.name)
    if "account" in sources and not only_chal and not ipl:
        reg_ip = dict(db.session.query(AtlasLogin.user_id, AtlasLogin.ip).filter(AtlasLogin.kind == "register").all())
        for u in window(who(Users.query, Users.id), Users.created).all():
            add("account", "registered", u.created, "Created the account%s" % (" (admin)" if u.type == "admin" else ""),
                u.id, None, reg_ip.get(u.id), u.email)
    if "flag" in sources:
        q = where(what(who(Submissions.query, Submissions.user_id), Submissions.challenge_id), Submissions.ip)
        for s in window(q, Submissions.date).all():
            ok = s.type == "correct"
            add("flag", "right flag" if ok else "wrong flag", s.date, ("Captured the flag of %s" if ok else "Wrong flag on %s") % chals.get(s.challenge_id, "?"),
                s.user_id, s.challenge_id, s.ip, (s.provided or "")[:300])
    if "answer" in sources:
        qnum, seen = {}, {}
        for qq in AtlasQuestion.query.order_by(AtlasQuestion.challenge_id, AtlasQuestion.position, AtlasQuestion.id).all():
            seen[qq.challenge_id] = seen.get(qq.challenge_id, 0) + 1
            qnum[qq.id] = (seen[qq.challenge_id],)
        q = where(what(who(AtlasAnswer.query, AtlasAnswer.user_id), AtlasAnswer.challenge_id), AtlasAnswer.ip)
        for a in window(q, AtlasAnswer.date).all():
            n = qnum.get(a.question_id, ("?",))[0]
            add("answer", "right answer" if a.correct else "wrong answer", a.date,
                ("Answered Q%s of %s" if a.correct else "Wrong answer to Q%s of %s") % (n, chals.get(a.challenge_id, "?")),
                a.user_id, a.challenge_id, a.ip, (a.provided or "")[:300])
    if "hint" in sources:
        hints = {h.id: h for h in Hints.query.all()}
        q = where(who(Unlocks.query.filter(Unlocks.type == "hints"), Unlocks.user_id), Unlocks.ip)
        if chal_ids is not None:
            q = q.filter(Unlocks.target.in_([h.id for h in hints.values() if h.challenge_id in chal_ids] or [0]))
        for un in window(q, Unlocks.date).all():
            h = hints.get(un.target)
            add("hint", "hint", un.date, "Unlocked a hint on %s%s" % (chals.get(h.challenge_id, "?") if h else "?",
                                                                   " (-%d)" % h.cost if h and h.cost else ""),
                un.user_id, h.challenge_id if h else None, un.ip)
    if "opened" in sources:
        q = where(who(Tracking.query.filter(Tracking.type == "challenges.open"), Tracking.user_id), Tracking.ip)
        if chal_ids is not None:
            q = q.filter(Tracking.target.in_(chal_ids or {0}))
        for t in window(q, Tracking.date).all():
            add("opened", "opened", t.date, "Opened %s" % chals.get(t.target, "?"), t.user_id, t.target, t.ip)
    if "rating" in sources and not ipl:
        for r in window(what(who(Ratings.query, Ratings.user_id), Ratings.challenge_id), Ratings.date).all():
            add("rating", "rating", r.date, "Rated %s %s" % (chals.get(r.challenge_id, "?"), "up" if r.value > 0 else "down"),
                r.user_id, r.challenge_id, None, (r.review or "")[:300])
    if "writeup" in sources and not ipl:
        for w in window(what(who(AtlasWriteup.query, AtlasWriteup.user_id), AtlasWriteup.challenge_id), AtlasWriteup.created_at).all():
            add("writeup", "writeup", w.created_at, "%s writeup \"%s\" for %s (%s)" % ("Official" if w.official else "Shared a",
                                                                                     w.title, chals.get(w.challenge_id, "?"), w.status),
                w.user_id, w.challenge_id, None, None, "info", w.author_name)
    if "award" in sources and not ipl and not only_chal:
        q = who(Awards.query.filter(~Awards.name.like("Q% · %"), ~Awards.name.like("Hint % · %")), Awards.user_id)
        for aw in window(q, Awards.date).all():
            add("award", "award", aw.date, "Award \"%s\" (%+d)" % (aw.name, aw.value or 0), aw.user_id, None, None, aw.description)
    if "notification" in sources and user_ids is None and not ipl and not only_chal:
        for n in window(Notifications.query, Notifications.date).all():
            add("notification", "notification", n.date, "Notification sent: %s" % n.title, None, None, None, (n.content or "")[:300])
    if "system" in sources:
        q = ProxmoxEvent.query.filter(~ProxmoxEvent.action.in_(_DUPLICATE_EVENTS))
        if user_ids is not None:
            q = q.filter(db.or_(ProxmoxEvent.user_id.in_(user_ids or {0}), ProxmoxEvent.actor_id.in_(user_ids or {0})))
        if chal_ids is not None:
            q = q.filter(ProxmoxEvent.challenge_id.in_(chal_ids or {0}))
        if ipl:
            q = q.filter(ProxmoxEvent.actor_ip.ilike(ipl))
        if f.get("level") in ("info", "warning", "error"):
            q = q.filter(ProxmoxEvent.level == f["level"])
        for e in window(q, ProxmoxEvent.created_at).all():
            add("system", e.action, e.created_at, e.message, e.user_id, e.challenge_id, e.actor_ip,
                ("by %s %s" % ("user" if e.actor_kind == "student" else (e.actor_kind or ""), e.actor_name or "")).strip() +
                ("\n" + e.detail if e.detail else ""), e.level, e.user_name)
    if f.get("level") in ("warning", "error"):
        out = [e for e in out if e["level"] == f["level"] or (f["level"] == "warning" and e["level"] == "error")]
    q = (f.get("q") or "").strip().lower()
    if q:
        out = [e for e in out if q in " ".join(str(e.get(k) or "") for k in ("text", "detail", "user", "challenge", "ip", "kind")).lower()]
    out.sort(key=lambda e: e["t"] or "", reverse=(after is None))
    if after is not None:          # newest entries since the last poll, oldest first so the page can prepend them
        out = out[-limit:]
        out.reverse()
        return out, False
    return out[:limit], len(out) > limit
