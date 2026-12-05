"""
Admin statistics (Admin > Statistics tabs) and login calendars. Read-only.

Sources: CTF's own tables (users, teams, solves, fails, tracking = IP addresses each account used and when it
was last seen) plus ATLAS's answers and login log (atlas_logins, recorded from the day ATLAS 1.1 was installed).
All times are UTC.
"""
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import median

from CTFd.models import Challenges, Fails, Solves, Teams, Tracking, Users, db
from CTFd.utils.countries import lookup_country_code

from . import geo
from .insights import teams_mode
from .models import AtlasAnswer, AtlasLogin, AtlasQuestion, utcnow


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _cname(code):
    return (lookup_country_code(code) or code) if code else None


def _players():
    """Accounts that play: not admins. Hidden/banned are included but flagged."""
    return Users.query.filter(Users.type != "admin").all()


# --------------------------------------------------------------------------
# Players
# --------------------------------------------------------------------------
def players():
    now = utcnow()
    users = _players()
    ids = [u.id for u in users]
    last_seen = dict(db.session.query(Tracking.user_id, db.func.max(Tracking.date))
                     .filter(Tracking.type.is_(None), Tracking.user_id.in_(ids or [0])).group_by(Tracking.user_id).all())
    solvers = {uid for (uid,) in db.session.query(Solves.user_id).distinct().all()}
    answerers = {uid for (uid,) in db.session.query(AtlasAnswer.user_id).distinct().all()}

    def active(days):
        return sum(1 for u in users if last_seen.get(u.id) and last_seen[u.id] >= now - timedelta(days=days))

    day0 = (now - timedelta(days=59)).date()
    reg = Counter(u.created.date() for u in users if u.created and u.created.date() >= day0)
    registrations = [{"day": (day0 + timedelta(days=i)).isoformat(), "n": reg.get(day0 + timedelta(days=i), 0)}
                     for i in range(60)]
    countries = Counter(u.country for u in users if u.country)
    inst = Counter((u.affiliation or "").strip() for u in users if (u.affiliation or "").strip())
    return {
        "totals": {
            "players": len(users), "verified": sum(1 for u in users if u.verified),
            "banned": sum(1 for u in users if u.banned), "hidden": sum(1 for u in users if u.hidden),
            "admins": Users.query.filter_by(type="admin").count(),
            "teams": Teams.query.count() if teams_mode() else None,
            "with_solves": sum(1 for u in users if u.id in solvers),
            "with_answers": sum(1 for u in users if u.id in answerers),
            "never_played": sum(1 for u in users if u.id not in solvers and u.id not in answerers),
            "active_24h": active(1), "active_7d": active(7), "active_30d": active(30),
        },
        "registrations": registrations,
        "countries": [{"code": c, "name": _cname(c), "n": n} for c, n in countries.most_common()],
        "institutions": [{"name": k, "n": n} for k, n in inst.most_common(30)],
        "recent": [{"id": u.id, "name": u.name, "country": u.country, "institution": u.affiliation,
                    "created": _iso(u.created), "last_seen": _iso(last_seen.get(u.id)),
                    "verified": bool(u.verified), "banned": bool(u.banned), "hidden": bool(u.hidden)}
                   for u in sorted(users, key=lambda u: u.created or now, reverse=True)[:50]],
    }


# --------------------------------------------------------------------------
# IP addresses and where they are
# --------------------------------------------------------------------------
def _ip_rows():
    """{ip: {"users": {id: name}, "first", "last", "logins", "failed"}} from tracking and the login log."""
    names = dict(db.session.query(Users.id, Users.name).all())
    admins = {uid for (uid,) in db.session.query(Users.id).filter(Users.type == "admin").all()}
    rows = defaultdict(lambda: {"users": {}, "first": None, "last": None, "logins": 0, "failed": 0, "admin": False})

    def seen(r, when):
        if when:
            r["first"] = when if r["first"] is None or when < r["first"] else r["first"]
            r["last"] = when if r["last"] is None or when > r["last"] else r["last"]

    for ip, uid, first, last in (db.session.query(Tracking.ip, Tracking.user_id, db.func.min(Tracking.date),
                                                  db.func.max(Tracking.date))
                                 .filter(Tracking.type.is_(None), Tracking.ip.isnot(None))
                                 .group_by(Tracking.ip, Tracking.user_id).all()):
        r = rows[ip]
        if uid is not None:
            r["users"][uid] = names.get(uid, "#%d" % uid)
            r["admin"] = r["admin"] or uid in admins
        seen(r, first); seen(r, last)
    for ip, uid, kind, n, first, last in (db.session.query(AtlasLogin.ip, AtlasLogin.user_id, AtlasLogin.kind,
                                                            db.func.count(AtlasLogin.id), db.func.min(AtlasLogin.date),
                                                            db.func.max(AtlasLogin.date))
                                          .filter(AtlasLogin.ip.isnot(None))
                                          .group_by(AtlasLogin.ip, AtlasLogin.user_id, AtlasLogin.kind).all()):
        r = rows[ip]
        if kind == "failed":
            r["failed"] += n
        else:
            r["logins"] += n
            if uid is not None:
                r["users"][uid] = names.get(uid, "#%d" % uid)
                r["admin"] = r["admin"] or uid in admins
        seen(r, first); seen(r, last)
    return rows


def ips(q="", shared_only=False, limit=1000):
    rows = _ip_rows()
    out = []
    q = (q or "").strip().lower()
    for ip, r in rows.items():
        g = geo.lookup(ip)
        item = {"ip": ip, "country": g["country"] if g else None, "country_name": _cname(g["country"]) if g else None,
                "city": g["city"] if g else None, "private": geo.private(ip),
                "accounts": [{"id": k, "name": v} for k, v in sorted(r["users"].items(), key=lambda kv: kv[1].lower())],
                "first": _iso(r["first"]), "last": _iso(r["last"]), "logins": r["logins"], "failed": r["failed"],
                "admin": r["admin"]}
        if shared_only and len(item["accounts"]) < 2:
            continue
        if q and q not in " ".join([ip, item["country_name"] or "", item["city"] or ""] +
                                   [a["name"] for a in item["accounts"]]).lower():
            continue
        out.append(item)
    out.sort(key=lambda x: x["last"] or "", reverse=True)
    per_user = Counter(uid for r in rows.values() for uid in r["users"])
    names = dict(db.session.query(Users.id, Users.name).all())
    return {
        "total": len(rows), "shown": min(len(out), limit), "rows": out[:limit],
        "shared": sum(1 for r in rows.values() if len(r["users"]) > 1),
        "many_ips": [{"id": uid, "name": names.get(uid), "ips": n} for uid, n in per_user.most_common(15) if n > 1],
    }


def geography():
    """Countries and cities: from players' profiles and from where their IP addresses are."""
    rows = _ip_rows()
    users = {u.id: u for u in _players()}
    by_country = defaultdict(lambda: {"ip_players": set(), "profile_players": 0, "ips": 0, "logins": 0, "failed": 0})
    cities = defaultdict(lambda: {"players": set(), "ips": 0, "logins": 0, "lat": None, "lon": None})
    user_ip_countries = defaultdict(set)
    unknown = 0
    for ip, r in rows.items():
        g = geo.lookup(ip)
        if not g:
            unknown += 1
            continue
        c = by_country[g["country"]]
        c["ips"] += 1; c["logins"] += r["logins"]; c["failed"] += r["failed"]
        players_here = {uid for uid in r["users"] if uid in users}
        c["ip_players"] |= players_here
        for uid in players_here:
            user_ip_countries[uid].add(g["country"])
        if g.get("lat") is not None:
            key = (g["country"], g["city"] or g["region"] or "?")
            ct = cities[key]
            ct["players"] |= players_here; ct["ips"] += 1; ct["logins"] += r["logins"]
            ct["lat"], ct["lon"] = round(g["lat"], 2), round(g["lon"], 2)
    for u in users.values():
        if u.country:
            by_country[u.country]["profile_players"] += 1
    countries = sorted(({"code": k, "name": _cname(k), "ip_players": len(v["ip_players"]),
                         "profile_players": v["profile_players"], "ips": v["ips"], "logins": v["logins"],
                         "failed": v["failed"]} for k, v in by_country.items()),
                       key=lambda x: (-x["ip_players"], -x["profile_players"], x["name"] or ""))
    city_rows = sorted(({"country": k[0], "country_name": _cname(k[0]), "city": k[1], "players": len(v["players"]),
                         "ips": v["ips"], "logins": v["logins"], "lat": v["lat"], "lon": v["lon"]}
                        for k, v in cities.items()), key=lambda x: (-x["players"], -x["ips"]))
    mismatch = []
    for uid, seen_in in user_ip_countries.items():
        u = users[uid]
        if u.country and u.country not in seen_in:
            mismatch.append({"id": uid, "name": u.name, "profile": u.country, "profile_name": _cname(u.country),
                             "seen": sorted(seen_in)})
    return {"countries": countries, "cities": city_rows[:300], "unknown_ips": unknown,
            "mismatch": sorted(mismatch, key=lambda m: m["name"].lower())[:100]}


# --------------------------------------------------------------------------
# Solves and timing
# --------------------------------------------------------------------------
def solves():
    now = utcnow()
    chals = {c.id: c for c in Challenges.query.all()}
    hidden = {u.id for u in Users.query.filter(db.or_(Users.hidden.is_(True), Users.banned.is_(True),
                                                      Users.type == "admin")).all()}
    names = dict(db.session.query(Users.id, Users.name).all())
    opened = {}
    for uid, cid, first in (db.session.query(Tracking.user_id, Tracking.target, db.func.min(Tracking.date))
                            .filter(Tracking.type == "challenges.open").group_by(Tracking.user_id, Tracking.target).all()):
        opened[(uid, cid)] = first
    openers = Counter(cid for (uid, cid) in opened if uid not in hidden)
    fails = Counter(cid for (cid,) in db.session.query(Fails.challenge_id)
                    .filter(~Fails.user_id.in_(hidden or {0})).all())
    qtotal = Counter(cid for (cid,) in db.session.query(AtlasQuestion.challenge_id).all())
    ans_ok, ans_bad = Counter(), Counter()
    for cid, ok in db.session.query(AtlasAnswer.challenge_id, AtlasAnswer.solved_key.isnot(None)) \
            .filter(~AtlasAnswer.user_id.in_(hidden or {0})).all():
        (ans_ok if ok else ans_bad)[cid] += 1
    per = defaultdict(list)
    recent, by_hour, by_day = [], Counter(), Counter()
    day0 = (now - timedelta(days=29)).date()
    for s in Solves.query.order_by(Solves.date).all():
        if s.user_id in hidden or s.challenge_id not in chals:
            continue
        start = opened.get((s.user_id, s.challenge_id))
        took = int((s.date - start).total_seconds()) if start and s.date >= start else None
        per[s.challenge_id].append((s.date, s.user_id, took))
        by_hour[s.date.hour] += 1
        if s.date.date() >= day0:
            by_day[s.date.date()] += 1
        recent.append({"challenge": chals[s.challenge_id].name, "user": names.get(s.user_id), "user_id": s.user_id,
                       "date": _iso(s.date), "seconds": took})
    rows = []
    for cid, c in chals.items():
        lst = per.get(cid, [])
        times = [t for _, _, t in lst if t is not None]
        first = lst[0] if lst else None
        rows.append({
            "id": cid, "name": c.name, "category": c.category, "type": c.type, "state": c.state, "value": c.value,
            "solves": len(lst), "opened": openers.get(cid, 0),
            "solve_rate": int(round(100.0 * len(lst) / openers[cid])) if openers.get(cid) else None,
            "wrong_flags": fails.get(cid, 0), "questions": qtotal.get(cid, 0),
            "answers_right": ans_ok.get(cid, 0), "answers_wrong": ans_bad.get(cid, 0),
            "first_blood": {"user": names.get(first[1]), "user_id": first[1], "date": _iso(first[0]),
                            "seconds": first[2]} if first else None,
            "avg_seconds": int(sum(times) / len(times)) if times else None,
            "median_seconds": int(median(times)) if times else None,
            "fastest_seconds": min(times) if times else None,
        })
    rows.sort(key=lambda r: (-r["solves"], r["name"].lower()))
    return {
        "challenges": rows,
        "by_hour": [by_hour.get(h, 0) for h in range(24)],
        "by_day": [{"day": (day0 + timedelta(days=i)).isoformat(), "n": by_day.get(day0 + timedelta(days=i), 0)}
                   for i in range(30)],
        "recent": list(reversed(recent))[:50],
        "total": sum(len(v) for v in per.values()),
    }


# --------------------------------------------------------------------------
# Logins
# --------------------------------------------------------------------------
CAL_DAYS = 371   # 53 weeks, like a contribution calendar


def calendar(user_id=None, kinds=("login", "register")):
    """Logins per UTC day for the last 53 weeks (oldest first)."""
    today = utcnow().date()
    day0 = today - timedelta(days=CAL_DAYS - 1)
    q = db.session.query(AtlasLogin.date).filter(AtlasLogin.kind.in_(kinds),
                                                 AtlasLogin.date >= utcnow() - timedelta(days=CAL_DAYS))
    if user_id is not None:
        q = q.filter(AtlasLogin.user_id == user_id)
    counts = Counter(d.date() for (d,) in q.all())
    return [{"day": (day0 + timedelta(days=i)).isoformat(), "n": counts.get(day0 + timedelta(days=i), 0)}
            for i in range(CAL_DAYS)]


def activity_calendar(user_id):
    """Days a player was active: final flags, wrong flags and question answers (from CTF's own records)."""
    today = utcnow().date()
    day0 = today - timedelta(days=CAL_DAYS - 1)
    since = utcnow() - timedelta(days=CAL_DAYS)
    counts = Counter()
    for model in (Solves, Fails):
        for (d,) in db.session.query(model.date).filter(model.user_id == user_id, model.date >= since).all():
            counts[d.date()] += 1
    for (d,) in db.session.query(AtlasAnswer.date).filter(AtlasAnswer.user_id == user_id, AtlasAnswer.date >= since).all():
        counts[d.date()] += 1
    return [{"day": (day0 + timedelta(days=i)).isoformat(), "n": counts.get(day0 + timedelta(days=i), 0)}
            for i in range(CAL_DAYS)]


def logins(user_id=None):
    now = utcnow()
    base = AtlasLogin.query
    if user_id is not None:
        base = base.filter(AtlasLogin.user_id == user_id)
    since = now - timedelta(days=CAL_DAYS)
    week = [[0] * 24 for _ in range(7)]
    for (d,) in db.session.query(AtlasLogin.date).filter(AtlasLogin.kind.in_(("login", "register")),
                                                         AtlasLogin.date >= since,
                                                         *( [AtlasLogin.user_id == user_id] if user_id is not None else [])).all():
        week[d.weekday()][d.hour] += 1

    def count(kind, days):
        return base.filter(AtlasLogin.kind == kind, AtlasLogin.date >= now - timedelta(days=days)).count()

    failed_ips = (db.session.query(AtlasLogin.ip, db.func.count(AtlasLogin.id))
                  .filter(AtlasLogin.kind == "failed", AtlasLogin.date >= now - timedelta(days=30))
                  .group_by(AtlasLogin.ip).order_by(db.func.count(AtlasLogin.id).desc()).limit(15).all())
    failed_names = (db.session.query(AtlasLogin.name, db.func.count(AtlasLogin.id))
                    .filter(AtlasLogin.kind == "failed", AtlasLogin.date >= now - timedelta(days=30))
                    .group_by(AtlasLogin.name).order_by(db.func.count(AtlasLogin.id).desc()).limit(15).all())
    first = db.session.query(db.func.min(AtlasLogin.date)).scalar()
    recent = base.order_by(AtlasLogin.date.desc()).limit(100).all()
    return {
        "since": _iso(first),
        "totals": {
            "logins_24h": count("login", 1), "logins_7d": count("login", 7), "logins_30d": count("login", 30),
            "failed_24h": count("failed", 1), "failed_7d": count("failed", 7),
            "registrations_30d": count("register", 30),
            "users_7d": db.session.query(db.func.count(db.distinct(AtlasLogin.user_id)))
                        .filter(AtlasLogin.kind == "login", AtlasLogin.date >= now - timedelta(days=7),
                                *([AtlasLogin.user_id == user_id] if user_id is not None else [])).scalar() or 0,
        },
        "calendar": calendar(user_id),
        "week_hours": week,
        "failed_ips": [{"ip": ip, "n": n, "country": (geo.lookup(ip) or {}).get("country")} for ip, n in failed_ips],
        "failed_names": [{"name": nm, "n": n} for nm, n in failed_names],
        "recent": [{"kind": r.kind, "name": r.name, "user_id": r.user_id, "ip": r.ip, "country": r.country,
                    "country_name": _cname(r.country), "city": r.city, "date": _iso(r.date),
                    "browser": (r.user_agent or "")[:120]} for r in recent],
    }


def record_login(kind, user=None, name=None):
    """Store one login / failed login / registration for the current request. Never raises."""
    from flask import request
    from CTFd.utils.user import get_ip
    try:
        ip = get_ip()
        g = geo.lookup(ip) or {}
        db.session.add(AtlasLogin(kind=kind, user_id=getattr(user, "id", None),
                                  name=(getattr(user, "name", None) or name or "")[:128], ip=ip,
                                  country=g.get("country"), city=(g.get("city") or "")[:128] or None,
                                  user_agent=(request.headers.get("User-Agent") or "")[:256]))
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()


# --------------------------------------------------------------------------
# Question submissions (Admin > Submissions > Questions)
# --------------------------------------------------------------------------
def question_submissions(kind="", q="", page=1, per_page=50):
    from CTFd.models import Challenges as C
    query = (db.session.query(AtlasAnswer, AtlasQuestion, C.name, Users.name)
             .join(AtlasQuestion, AtlasQuestion.id == AtlasAnswer.question_id)
             .join(C, C.id == AtlasAnswer.challenge_id)
             .outerjoin(Users, Users.id == AtlasAnswer.user_id))
    if kind == "correct":
        query = query.filter(AtlasAnswer.correct.is_(True))
    elif kind == "incorrect":
        query = query.filter(AtlasAnswer.correct.is_(False))
    q = (q or "").strip()
    if q:
        like = "%" + q.replace("%", "").replace("_", "") + "%"
        query = query.filter(db.or_(Users.name.ilike(like), C.name.ilike(like), AtlasAnswer.provided.ilike(like),
                                    AtlasQuestion.prompt.ilike(like), AtlasAnswer.ip.ilike(like)))
    total = query.count()
    page = max(1, int(page or 1))
    rows = query.order_by(AtlasAnswer.date.desc()).offset((page - 1) * per_page).limit(per_page).all()
    team_names = {}
    if teams_mode():
        team_names = dict(db.session.query(Teams.id, Teams.name).all())
    numbers = {}
    for cid in {a.challenge_id for a, _, _, _ in rows}:
        for n, qid in enumerate([x.id for x in AtlasQuestion.query.filter_by(challenge_id=cid)
                                 .order_by(AtlasQuestion.position, AtlasQuestion.id).all()], start=1):
            numbers[qid] = n
    return {
        "total": total, "page": page, "pages": max(1, (total + per_page - 1) // per_page),
        "counts": {"all": AtlasAnswer.query.count(),
                   "correct": AtlasAnswer.query.filter(AtlasAnswer.correct.is_(True)).count(),
                   "incorrect": AtlasAnswer.query.filter(AtlasAnswer.correct.is_(False)).count()},
        "rows": [{"id": a.id, "date": _iso(a.date), "user": uname, "user_id": a.user_id,
                  "team": team_names.get(a.account_id) if teams_mode() else None, "account_id": a.account_id,
                  "challenge": cname, "challenge_id": a.challenge_id, "number": numbers.get(qq.id),
                  "prompt": qq.prompt, "kind": qq.kind, "provided": a.provided, "correct": bool(a.correct),
                  "points": qq.points if a.solved_key else 0, "ip": a.ip}
                 for a, qq, cname, uname in rows],
    }
