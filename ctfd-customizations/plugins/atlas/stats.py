"""
Admin statistics (Admin > Statistics tabs) and login calendars. Read-only.

Sources: CTF's own tables (users, teams, solves, fails, tracking = IP addresses each account used and when it
was last seen) plus ATLAS's answers and login log (atlas_logins, recorded from the day ATLAS 1.1 was installed).
All times are UTC.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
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


def _window(since=None, until=None, default=30, cap=None):
    """The UTC days a chart covers: the From / To filter when set, else the last `default` days.

    since / until are datetimes from routes._date_range (until is the day after "To"). Returns a list of dates,
    oldest first, at most `cap` days (the most recent ones)."""
    cap = cap or CAL_DAYS
    today = utcnow().date()
    end = (until - timedelta(days=1)).date() if until else today
    if since and not until:
        end = max(today, since.date())
    start = since.date() if since else end - timedelta(days=default - 1)
    if start > end:
        return []
    n = min((end - start).days + 1, cap)
    first = end - timedelta(days=n - 1)
    return [first + timedelta(days=i) for i in range(n)]


def _span(days):
    return {"from": days[0].isoformat(), "to": days[-1].isoformat(), "days": len(days)} if days else None


def _in(dt, since, until):
    return dt is not None and (not since or dt >= since) and (not until or dt < until)


def _players():
    """Accounts that play: not admins. Hidden/banned are included but flagged."""
    return Users.query.filter(Users.type != "admin").all()


# --------------------------------------------------------------------------
# Players
# --------------------------------------------------------------------------
def players(filters=None):
    f = filters or {}
    now = utcnow()
    users = _players()
    ids = [u.id for u in users]
    last_seen = dict(db.session.query(Tracking.user_id, db.func.max(Tracking.date))
                     .filter(Tracking.type.is_(None), Tracking.user_id.in_(ids or [0])).group_by(Tracking.user_id).all())
    solvers = {uid for (uid,) in db.session.query(Solves.user_id).distinct().all()}
    answerers = {uid for (uid,) in db.session.query(AtlasAnswer.user_id).distinct().all()}

    filtered = any(f.get(k) for k in ("since", "until", "user", "country", "institution", "status"))
    users = _filter_users(users, f, last_seen) if filtered else users

    def active(days):
        return sum(1 for u in users if last_seen.get(u.id) and last_seen[u.id] >= now - timedelta(days=days))

    days = _window(f.get("since"), f.get("until"), default=60)
    reg = Counter(u.created.date() for u in users if u.created)
    registrations = [{"day": d.isoformat(), "n": reg.get(d, 0)} for d in days]
    countries = Counter(u.country for u in users if u.country)
    inst = Counter((u.affiliation or "").strip() for u in users if (u.affiliation or "").strip())
    return {
        "window": _span(days),
        "totals": {
            "players": len(users), "verified": sum(1 for u in users if u.verified),
            "banned": sum(1 for u in users if u.banned), "hidden": sum(1 for u in users if u.hidden),
            "admins": Users.query.filter_by(type="admin").count(), "all_players": len(_players()) if filtered else None,
            "teams": Teams.query.count() if teams_mode() else None,
            "with_solves": sum(1 for u in users if u.id in solvers),
            "with_answers": sum(1 for u in users if u.id in answerers),
            "never_played": sum(1 for u in users if u.id not in solvers and u.id not in answerers),
            "active_24h": active(1), "active_7d": active(7), "active_30d": active(30),
        },
        "registrations": registrations,
        "countries": [{"code": c, "name": _cname(c), "n": n} for c, n in countries.most_common()],
        "institutions": [{"name": k, "n": n} for k, n in inst.most_common(30)],
        "recent": [{"id": u.id, "name": u.name, "email": u.email, "country": u.country, "institution": u.affiliation,
                    "created": _iso(u.created), "last_seen": _iso(last_seen.get(u.id)),
                    "verified": bool(u.verified), "banned": bool(u.banned), "hidden": bool(u.hidden),
                    "solved": u.id in solvers}
                   for u in sorted(users, key=lambda u: u.created or now, reverse=True)[:500]],
        "filtered": filtered,
    }


def _filter_users(users, f, last_seen=None):
    out = []
    q = (f.get("user") or "").strip().lower()
    inst = (f.get("institution") or "").strip().lower()
    for u in users:
        if f.get("since") and (not u.created or u.created < f["since"]):
            continue
        if f.get("until") and (not u.created or u.created >= f["until"]):
            continue
        if q and q not in (u.name or "").lower() and q not in (u.email or "").lower():
            continue
        if f.get("country") and (u.country or "") != f["country"]:
            continue
        if inst and inst not in (u.affiliation or "").lower():
            continue
        st = f.get("status")
        if st == "verified" and not u.verified or st == "unverified" and u.verified:
            continue
        if st == "banned" and not u.banned or st == "hidden" and not u.hidden:
            continue
        if st == "active" and (u.banned or u.hidden):
            continue
        out.append(u)
    return out


# --------------------------------------------------------------------------
# IP addresses and where they are
# --------------------------------------------------------------------------
def _ip_rows(since=None, until=None):
    """{ip: {"users": {id: name}, "first", "last", "logins", "failed"}} from tracking and the login log.

    since / until keep only activity in that window (tracking's last-seen time and logins)."""
    names = dict(db.session.query(Users.id, Users.name).all())
    admins = {uid for (uid,) in db.session.query(Users.id).filter(Users.type == "admin").all()}
    rows = defaultdict(lambda: {"users": {}, "first": None, "last": None, "logins": 0, "failed": 0, "admin": False})

    def seen(r, when):
        if when:
            r["first"] = when if r["first"] is None or when < r["first"] else r["first"]
            r["last"] = when if r["last"] is None or when > r["last"] else r["last"]

    for ip, uid, first, last in (db.session.query(Tracking.ip, Tracking.user_id, db.func.min(Tracking.date),
                                                  db.func.max(Tracking.date))
                                 .filter(Tracking.type.is_(None), Tracking.ip.isnot(None),
                                         *([Tracking.date >= since] if since else []), *([Tracking.date < until] if until else []))
                                 .group_by(Tracking.ip, Tracking.user_id).all()):
        r = rows[ip]
        if uid is not None:
            r["users"][uid] = names.get(uid, "#%d" % uid)
            r["admin"] = r["admin"] or uid in admins
        seen(r, first); seen(r, last)
    for ip, uid, kind, n, first, last in (db.session.query(AtlasLogin.ip, AtlasLogin.user_id, AtlasLogin.kind,
                                                            db.func.count(AtlasLogin.id), db.func.min(AtlasLogin.date),
                                                            db.func.max(AtlasLogin.date))
                                          .filter(AtlasLogin.ip.isnot(None),
                                                  *([AtlasLogin.date >= since] if since else []), *([AtlasLogin.date < until] if until else []))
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


def ips(q="", shared_only=False, limit=1000, since=None, until=None):
    rows = _ip_rows(since, until)
    out = []
    q = (q or "").strip().lower()
    for ip, r in rows.items():
        g = geo.lookup(ip)
        item = {"ip": ip, "country": g["country"] if g else None, "country_name": _cname(g["country"]) if g else None,
                "city": g["city"] if g else None, "private": geo.private(ip),
                "accounts": [{"id": k, "name": v} for k, v in sorted(r["users"].items(), key=lambda kv: kv[1].lower())],
                "first": _iso(r["first"]), "last": _iso(r["last"]), "logins": r["logins"], "failed": r["failed"],
                "admin": r["admin"]}
        if shared_only and (len(item["accounts"]) < 2 or item["private"]):
            continue
        if q and q not in " ".join([ip, item["country_name"] or "", item["city"] or ""] +
                                   [a["name"] for a in item["accounts"]]).lower():
            continue
        out.append(item)
    out.sort(key=lambda x: x["last"] or "", reverse=True)
    per_user = Counter(uid for r in rows.values() for uid in r["users"])
    names = dict(db.session.query(Users.id, Users.name).all())
    by_player = {}
    for ip, r in rows.items():
        g = geo.lookup(ip)
        for uid, nm in r["users"].items():
            p = by_player.setdefault(uid, {"id": uid, "name": nm, "ips": [], "countries": set(), "last": None,
                                           "logins": 0, "failed": 0, "shared_with": {}})
            p["ips"].append(ip)
            if g:
                p["countries"].add(g["country"])
            if r["last"] and (p["last"] is None or r["last"] > p["last"]):
                p["last"] = r["last"]
            p["logins"] += r["logins"] if len(r["users"]) == 1 else 0
            if geo.private(ip):
                continue        # VPN / proxy / LAN addresses are shared by design; not a signal
            for other, onm in r["users"].items():
                if other != uid:
                    p["shared_with"][other] = onm
    players_out = []
    for p in by_player.values():
        hay = " ".join([p["name"]] + p["ips"] + list(p["shared_with"].values())).lower()
        if q and q not in hay:
            continue
        if shared_only and not p["shared_with"]:
            continue
        players_out.append({"id": p["id"], "name": p["name"], "ips": sorted(p["ips"]), "ip_count": len(p["ips"]),
                            "countries": sorted(p["countries"]), "last": _iso(p["last"]),
                            "shared_with": [{"id": k, "name": v} for k, v in sorted(p["shared_with"].items(), key=lambda kv: kv[1].lower())]})
    players_out.sort(key=lambda x: x["last"] or "", reverse=True)
    return {
        "players": players_out[:limit],
        "total": len(rows), "shown": min(len(out), limit), "rows": out[:limit],
        "shared": sum(1 for ip, r in rows.items() if len(r["users"]) > 1 and not geo.private(ip)),
        "many_ips": [{"id": uid, "name": names.get(uid), "ips": n} for uid, n in per_user.most_common(15) if n > 1],
    }


def geography(since=None, until=None):
    """Countries and cities: from players' profiles and from where their IP addresses are."""
    rows = _ip_rows(since, until)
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
    active = {uid for r in rows.values() for uid in r["users"]} if (since or until) else None
    for u in users.values():
        if u.country and (active is None or u.id in active):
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
def solves(since=None, until=None, challenge=None):
    now = utcnow()
    chals = {c.id: c for c in Challenges.query.all()}
    hidden = {u.id for u in Users.query.filter(db.or_(Users.hidden.is_(True), Users.banned.is_(True),
                                                      Users.type == "admin")).all()}
    names = dict(db.session.query(Users.id, Users.name).all())
    opened = {}
    for uid, cid, first in (db.session.query(Tracking.user_id, Tracking.target, db.func.min(Tracking.date))
                            .filter(Tracking.type == "challenges.open").group_by(Tracking.user_id, Tracking.target).all()):
        opened[(uid, cid)] = first
    openers = Counter(cid for (uid, cid), first in opened.items() if uid not in hidden and _in(first, since, until))
    fails = Counter(cid for (cid, d) in db.session.query(Fails.challenge_id, Fails.date)
                    .filter(~Fails.user_id.in_(hidden or {0})).all() if _in(d, since, until))
    qtotal = Counter(cid for (cid,) in db.session.query(AtlasQuestion.challenge_id).all())
    ans_ok, ans_bad = Counter(), Counter()
    for cid, ok, d in db.session.query(AtlasAnswer.challenge_id, AtlasAnswer.solved_key.isnot(None), AtlasAnswer.date) \
            .filter(~AtlasAnswer.user_id.in_(hidden or {0})).all():
        if _in(d, since, until):
            (ans_ok if ok else ans_bad)[cid] += 1
    per = defaultdict(list)
    recent, by_hour, by_day = [], Counter(), Counter()
    days = _window(since, until, default=30)
    sq = Solves.query
    if since:
        sq = sq.filter(Solves.date >= since)
    if until:
        sq = sq.filter(Solves.date < until)
    for s in sq.order_by(Solves.date).all():
        if s.user_id in hidden or s.challenge_id not in chals:
            continue
        start = opened.get((s.user_id, s.challenge_id))
        took = int((s.date - start).total_seconds()) if start and s.date >= start else None
        per[s.challenge_id].append((s.date, s.user_id, took))
        by_hour[s.date.hour] += 1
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
    if challenge:
        rows = [r for r in rows if challenge.lower() in r["name"].lower()]
    rows.sort(key=lambda r: (-r["solves"], r["name"].lower()))
    cal_days = _window(since, until, default=CAL_DAYS)
    lo = datetime.combine(cal_days[0], datetime.min.time()) if cal_days else now
    flag_days = Counter(d.date() for (uid, d) in db.session.query(Solves.user_id, Solves.date)
                        .filter(Solves.date >= lo).all() if uid not in hidden)
    answer_days = Counter(d.date() for (uid, d) in db.session.query(AtlasAnswer.user_id, AtlasAnswer.date)
                          .filter(AtlasAnswer.date >= lo, AtlasAnswer.solved_key.isnot(None)).all() if uid not in hidden)
    return {
        "window": _span(days), "calendar_window": _span(cal_days),
        "calendar_flags": _day_list(flag_days, days=cal_days),
        "calendar_answers": _day_list(answer_days, days=cal_days),
        "challenges": rows,
        "by_hour": [by_hour.get(h, 0) for h in range(24)],
        "by_day": [{"day": d.isoformat(), "n": by_day.get(d, 0)} for d in days],
        "recent": list(reversed(recent))[:50],
        "total": sum(len(v) for v in per.values()),
    }


# --------------------------------------------------------------------------
# Logins
# --------------------------------------------------------------------------
CAL_DAYS = 371   # 53 weeks, like a contribution calendar


PRESENCE = ("login", "register", "visit")


def _day_list(counts, extra=None, days=None):
    if days is None:
        today = utcnow().date()
        days = [today - timedelta(days=CAL_DAYS - 1 - i) for i in range(CAL_DAYS)]
    out = []
    for d in days:
        row = {"day": d.isoformat(), "n": counts.get(d, 0)}
        if extra and d in extra:
            row["inferred"] = True
        out.append(row)
    return out


def _activity_days(user_id=None, since=None):
    """{(user_id, day)} for days with recorded activity (flags, wrong flags, answers, hints, challenge views)."""
    since = since or utcnow() - timedelta(days=CAL_DAYS)
    seen = set()
    for model in (Solves, Fails):
        q = db.session.query(model.user_id, model.date).filter(model.date >= since)
        if user_id is not None:
            q = q.filter(model.user_id == user_id)
        seen |= {(u, d.date()) for u, d in q.all() if d}
    q = db.session.query(AtlasAnswer.user_id, AtlasAnswer.date).filter(AtlasAnswer.date >= since)
    if user_id is not None:
        q = q.filter(AtlasAnswer.user_id == user_id)
    seen |= {(u, d.date()) for u, d in q.all() if d}
    q = db.session.query(Tracking.user_id, Tracking.date).filter(Tracking.type == "challenges.open", Tracking.date >= since)
    if user_id is not None:
        q = q.filter(Tracking.user_id == user_id)
    seen |= {(u, d.date()) for u, d in q.all() if d}
    return seen


def calendar(user_id=None, since=None, until=None):
    """Logins and visits per UTC day for the last 53 weeks (oldest first).

    A day counts every password login and registration, plus one "visit" for the first time a player used the
    site that day while still logged in from before (sessions last 7 days). Days before visits were recorded,
    or missed for any reason, still count once if the player did something that day (flag, answer, ...);
    those are marked "inferred". With since / until the calendar covers that range instead.
    """
    days = _window(since, until, default=CAL_DAYS)
    since = datetime.combine(days[0], datetime.min.time()) if days else utcnow()
    q = db.session.query(AtlasLogin.user_id, AtlasLogin.date).filter(AtlasLogin.kind.in_(PRESENCE), AtlasLogin.date >= since)
    if user_id is not None:
        q = q.filter(AtlasLogin.user_id == user_id)
    counts, present = Counter(), set()
    for uid, d in q.all():
        counts[d.date()] += 1
        present.add((uid, d.date()))
    inferred = set()
    for uid, day in _activity_days(user_id, since):
        if (uid, day) not in present:
            counts[day] += 1
            present.add((uid, day))
            inferred.add(day)
    return _day_list(counts, inferred, days=days)


def note_visit(user):
    """Record the first request of the UTC day from a player who did not log in that day. Cheap after the first."""
    day = utcnow().date()
    key = (user.id, day)
    if key in _seen_today:
        return
    if len(_seen_today) > 50000:
        _seen_today.clear()
    _seen_today.add(key)
    from .notify import _claim
    if not _claim("seen:%d:%s" % (user.id, day.strftime("%Y%m%d"))):
        return                      # another worker, or a login today, already counted this day
    record_login("visit", user)
    _prune_seen()


_seen_today = set()


def _prune_seen():
    import random
    if random.random() > 0.02:
        return
    from .models import AtlasKV
    try:
        AtlasKV.query.filter(AtlasKV.key.like("seen:%"), AtlasKV.updated_at < utcnow() - timedelta(days=3)) \
            .delete(synchronize_session=False)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()


def activity_calendar(user_id, since=None, until=None):
    """Things a player did per day: final flags, wrong flags, question answers and hints unlocked."""
    from CTFd.models import Unlocks
    days = _window(since, until, default=CAL_DAYS)
    since = datetime.combine(days[0], datetime.min.time()) if days else utcnow()
    counts = Counter()
    for model in (Solves, Fails, Unlocks):
        for (d,) in db.session.query(model.date).filter(model.user_id == user_id, model.date >= since).all():
            counts[d.date()] += 1
    for (d,) in db.session.query(AtlasAnswer.date).filter(AtlasAnswer.user_id == user_id, AtlasAnswer.date >= since).all():
        counts[d.date()] += 1
    return _day_list(counts, days=days)


def logins(user_id=None, filters=None):
    f = filters or {}
    now = utcnow()
    base = AtlasLogin.query
    if user_id is not None:
        base = base.filter(AtlasLogin.user_id == user_id)
    lo, hi = f.get("since"), f.get("until")
    ranged = bool(lo or hi)
    since = lo or now - timedelta(days=CAL_DAYS)
    week = [[0] * 24 for _ in range(7)]
    for (d,) in db.session.query(AtlasLogin.date).filter(AtlasLogin.kind.in_(PRESENCE),
                                                         AtlasLogin.date >= since, *([AtlasLogin.date < hi] if hi else []),
                                                         *( [AtlasLogin.user_id == user_id] if user_id is not None else [])).all():
        week[d.weekday()][d.hour] += 1
    fail_lo = lo or now - timedelta(days=30)
    fail_rng = [AtlasLogin.kind == "failed", AtlasLogin.date >= fail_lo] + ([AtlasLogin.date < hi] if hi else [])

    def count(kind, days):
        return base.filter(AtlasLogin.kind == kind, AtlasLogin.date >= now - timedelta(days=days)).count()

    failed_ips = (db.session.query(AtlasLogin.ip, db.func.count(AtlasLogin.id))
                  .filter(*fail_rng)
                  .group_by(AtlasLogin.ip).order_by(db.func.count(AtlasLogin.id).desc()).limit(15).all())
    failed_names = (db.session.query(AtlasLogin.name, db.func.count(AtlasLogin.id))
                    .filter(*fail_rng)
                    .group_by(AtlasLogin.name).order_by(db.func.count(AtlasLogin.id).desc()).limit(15).all())
    first = db.session.query(db.func.min(AtlasLogin.date)).scalar()
    rq = base
    if f.get("since"):
        rq = rq.filter(AtlasLogin.date >= f["since"])
    if f.get("until"):
        rq = rq.filter(AtlasLogin.date < f["until"])
    if _like(f.get("user")):
        rq = rq.filter(AtlasLogin.name.ilike(_like(f["user"])))
    if _like(f.get("ip")):
        rq = rq.filter(AtlasLogin.ip.ilike(_like(f["ip"])))
    if f.get("kind") in ("login", "failed", "register", "visit"):
        rq = rq.filter(AtlasLogin.kind == f["kind"])
    recent = rq.order_by(AtlasLogin.date.desc()).limit(300).all()
    in_range = None
    if ranged:
        rb = base.filter(*([AtlasLogin.date >= lo] if lo else []), *([AtlasLogin.date < hi] if hi else []))
        in_range = {k: rb.filter(AtlasLogin.kind == k).count() for k in ("login", "failed", "register", "visit")}
        in_range["users"] = rb.filter(AtlasLogin.kind.in_(PRESENCE), AtlasLogin.user_id.isnot(None)) \
            .with_entities(db.func.count(db.distinct(AtlasLogin.user_id))).scalar() or 0
    cal = calendar(user_id, lo, hi)
    return {
        "range_totals": in_range,
        "window": {"from": cal[0]["day"], "to": cal[-1]["day"], "days": len(cal)} if cal else None,
        "failed_window": {"from": fail_lo.date().isoformat(), "to": ((hi - timedelta(days=1)).date() if hi else now.date()).isoformat()},
        "since": _iso(first),
        "totals": {
            "logins_24h": count("login", 1), "logins_7d": count("login", 7), "logins_30d": count("login", 30),
            "failed_24h": count("failed", 1), "failed_7d": count("failed", 7),
            "registrations_30d": count("register", 30), "visits_7d": count("visit", 7),
            "online_24h": db.session.query(db.func.count(db.distinct(AtlasLogin.user_id)))
                          .join(Users, Users.id == AtlasLogin.user_id).filter(Users.type != "admin")
                          .filter(AtlasLogin.kind.in_(PRESENCE), AtlasLogin.date >= now - timedelta(days=1),
                                  *([AtlasLogin.user_id == user_id] if user_id is not None else [])).scalar() or 0,
            "users_7d": db.session.query(db.func.count(db.distinct(AtlasLogin.user_id)))
                        .filter(AtlasLogin.kind == "login", AtlasLogin.date >= now - timedelta(days=7),
                                *([AtlasLogin.user_id == user_id] if user_id is not None else [])).scalar() or 0,
        },
        "calendar": cal,
        "week_hours": week,
        "failed_ips": [{"ip": ip, "n": n, "country": (geo.lookup(ip) or {}).get("country")} for ip, n in failed_ips],
        "failed_names": [{"name": nm, "n": n} for nm, n in failed_names],
        "recent": [{"kind": r.kind, "name": r.name, "user_id": r.user_id, "ip": r.ip, "country": r.country,
                    "country_name": _cname(r.country), "city": r.city, "date": _iso(r.date),
                    "browser": (r.user_agent or "")[:120]} for r in recent],
    }


def record_login(kind, user=None, name=None):
    """Store one login / failed login / registration / visit for the current request. Never raises."""
    from flask import request
    from CTFd.utils.user import get_ip
    if kind in ("login", "register") and user is not None:
        day = utcnow().date()
        _seen_today.add((user.id, day))
        try:
            from .notify import _claim
            _claim("seen:%d:%s" % (user.id, day.strftime("%Y%m%d")))
        except Exception:  # noqa: BLE001
            db.session.rollback()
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
def _like(v):
    v = (v or "").strip()[:100].replace("%", "").replace("_", "")
    return "%" + v + "%" if v else None


def question_submissions(kind="", q="", page=1, per_page=50, filters=None):
    f = filters or {}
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
    if f.get("since"):
        query = query.filter(AtlasAnswer.date >= f["since"])
    if f.get("until"):
        query = query.filter(AtlasAnswer.date < f["until"])
    if _like(f.get("user")):
        query = query.filter(Users.name.ilike(_like(f["user"])))
    if _like(f.get("challenge")):
        query = query.filter(C.name.ilike(_like(f["challenge"])))
    if _like(f.get("ip")):
        query = query.filter(AtlasAnswer.ip.ilike(_like(f["ip"])))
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


# --------------------------------------------------------------------------
# Player lookup (Admin > Statistics > Player lookup)
# --------------------------------------------------------------------------
def _looks_like_ip(q):
    import re
    return bool(re.match(r"^[0-9a-fA-F:.]{3,45}$", q)) and ("." in q or ":" in q)


def lookup(q):
    """Players matching a name, email or IP address (an IP may be the start of one, e.g. 102.89.)."""
    q = (q or "").strip()
    if not q:
        return {"users": [], "by_ip": False}
    if _looks_like_ip(q):
        like = q.replace("%", "").replace("_", "") + "%"
        ids = set()
        for model in (Tracking, AtlasLogin, Solves, Fails, AtlasAnswer):
            ids |= {uid for (uid,) in db.session.query(model.user_id).filter(model.ip.like(like)).distinct().all() if uid}
        users = Users.query.filter(Users.id.in_(ids or {0})).order_by(Users.name).limit(100).all()
        by_ip = True
    else:
        like = "%" + q.replace("%", "").replace("_", "") + "%"
        users = Users.query.filter(db.or_(Users.name.ilike(like), Users.email.ilike(like),
                                          Users.affiliation.ilike(like))).order_by(Users.name).limit(50).all()
        by_ip = False
    return {"by_ip": by_ip, "users": [{"id": u.id, "name": u.name, "email": u.email, "country": u.country,
                                       "institution": u.affiliation, "admin": u.type == "admin",
                                       "banned": bool(u.banned), "hidden": bool(u.hidden)} for u in users]}


def player_detail(user_id, since=None, until=None):
    """Everything about one account for an investigation: who, which addresses, and what they did when.

    since / until limit addresses, activity, counts and calendars to that range (the account details stay)."""
    from CTFd.models import Awards, Hints, Unlocks
    from .models import ProxmoxEvent
    u = Users.query.get(user_id)
    if u is None:
        return None
    chal_names = dict(db.session.query(Challenges.id, Challenges.name).all())

    # addresses this account used, and who else used them
    ip_rows = _ip_rows(since, until)
    mine = {ip: r for ip, r in ip_rows.items() if user_id in r["users"]}
    for model in (Solves, Fails, AtlasAnswer):
        for (ip,) in db.session.query(model.ip).filter(model.user_id == user_id, model.ip.isnot(None),
                                                       *([model.date >= since] if since else []),
                                                       *([model.date < until] if until else [])).distinct().all():
            mine.setdefault(ip, ip_rows.get(ip) or {"users": {user_id: u.name}, "first": None, "last": None,
                                                     "logins": 0, "failed": 0, "admin": False})
    addresses = []
    for ip, r in mine.items():
        g = geo.lookup(ip)
        addresses.append({"ip": ip, "country": g["country"] if g else None, "country_name": _cname(g["country"]) if g else None,
                          "city": g["city"] if g else None, "private": geo.private(ip), "first": _iso(r["first"]),
                          "last": _iso(r["last"]), "logins": r["logins"], "failed": r["failed"],
                          "others": [{"id": k, "name": v} for k, v in r["users"].items() if k != user_id]})
    addresses.sort(key=lambda a: a["last"] or "", reverse=True)

    # what they did
    feed = []

    def add(kind, when, text, ip=None, challenge_id=None, extra=None):
        if when is None or not _in(when, since, until):
            return
        g = geo.lookup(ip) if ip else None
        feed.append({"kind": kind, "date": _iso(when), "text": text, "ip": ip,
                     "where": ((g.get("city") + ", " if g and g.get("city") else "") + (_cname(g["country"]) or "")) if g else None,
                     "challenge_id": challenge_id, "extra": extra})

    for r in AtlasLogin.query.filter_by(user_id=user_id).all():
        add({"login": "login", "register": "registered", "visit": "visit", "failed": "failed login"}.get(r.kind, r.kind),
            r.date, {"login": "Logged in", "register": "Created the account", "visit": "Came back (still logged in)",
                     "failed": "Wrong password"}.get(r.kind, r.kind), r.ip, extra=(r.user_agent or "")[:120])
    for s_ in Solves.query.filter_by(user_id=user_id).all():
        add("final flag", s_.date, "Solved " + chal_names.get(s_.challenge_id, "#%s" % s_.challenge_id), s_.ip, s_.challenge_id)
    for f in Fails.query.filter_by(user_id=user_id).all():
        add("wrong flag", f.date, "Wrong flag on " + chal_names.get(f.challenge_id, "#%s" % f.challenge_id), f.ip,
            f.challenge_id, extra=(f.provided or "")[:120])
    qnum, per_chal = {}, Counter()
    for qq in AtlasQuestion.query.order_by(AtlasQuestion.challenge_id, AtlasQuestion.position, AtlasQuestion.id).all():
        per_chal[qq.challenge_id] += 1
        qnum[qq.id] = per_chal[qq.challenge_id]
    for a in AtlasAnswer.query.filter_by(user_id=user_id).all():
        add("answer" if a.correct else "wrong answer", a.date,
            ("Answered Q%s of %s" if a.correct else "Wrong answer to Q%s of %s") % (qnum.get(a.question_id, "?"),
                                                                                  chal_names.get(a.challenge_id, "#%s" % a.challenge_id)),
            a.ip, a.challenge_id, extra=(a.provided or "")[:120])
    hints = {h.id: h for h in Hints.query.all()}
    for un in Unlocks.query.filter_by(user_id=user_id, type="hints").all():
        h = hints.get(un.target)
        add("hint", un.date, "Unlocked a hint on " + (chal_names.get(h.challenge_id, "?") if h else "?") +
            (" (-%d)" % h.cost if h and h.cost else ""), un.ip, h.challenge_id if h else None)
    for t in Tracking.query.filter_by(user_id=user_id, type="challenges.open").all():
        add("opened", t.date, "Opened " + chal_names.get(t.target, "#%s" % t.target), t.ip, t.target)
    for e in ProxmoxEvent.query.filter(ProxmoxEvent.user_id == user_id,
                                       ProxmoxEvent.action.in_(("start_requested", "running", "stopped", "expired",
                                                                "extended", "deleted", "failed"))).all():
        add("machine", e.created_at, e.message, e.actor_ip if e.actor_id == user_id else None, e.challenge_id)
    feed.sort(key=lambda x: x["date"], reverse=True)
    counts = Counter(x["kind"] for x in feed)
    team = Teams.query.get(u.team_id) if u.team_id else None
    values = dict(db.session.query(Challenges.id, Challenges.value).all())
    my_solves = Solves.query.filter_by(user_id=user_id).all()
    my_awards = Awards.query.filter_by(user_id=user_id).all()
    score = sum(int(values.get(s_.challenge_id) or 0) for s_ in my_solves) + sum(int(a.value or 0) for a in my_awards)
    ranged = bool(since or until)
    score_range = (sum(int(values.get(s_.challenge_id) or 0) for s_ in my_solves if _in(s_.date, since, until)) +
                   sum(int(a.value or 0) for a in my_awards if _in(a.date, since, until))) if ranged else None
    return {
        "user": {"id": u.id, "name": u.name, "email": u.email, "country": u.country, "country_name": _cname(u.country),
                 "institution": u.affiliation, "team": team.name if team else None, "team_id": team.id if team else None,
                 "created": _iso(u.created), "verified": bool(u.verified), "banned": bool(u.banned),
                 "hidden": bool(u.hidden), "admin": u.type == "admin", "score": score, "score_in_range": score_range},
        "window": _span(_window(since, until, default=CAL_DAYS)) if ranged else None,
        "counts": dict(counts),
        "addresses": addresses,
        "countries": sorted({a["country"] for a in addresses if a["country"]}),
        "calendar": calendar(user_id, since, until),
        "activity": activity_calendar(user_id, since, until),
        "feed": feed[:1000], "feed_total": len(feed),
        "shared_with": sorted({o["name"] for a in addresses if not a["private"] for o in a["others"]}, key=str.lower),
    }


# --------------------------------------------------------------------------
# Overview (replaces the platform's own charts on Admin > Statistics)
# --------------------------------------------------------------------------
def overview(since=None, until=None):
    from CTFd.models import Unlocks

    def rng(q, col):
        if since:
            q = q.filter(col >= since)
        if until:
            q = q.filter(col < until)
        return q
    from . import insights
    hidden = {u.id for u in Users.query.filter(db.or_(Users.hidden.is_(True), Users.banned.is_(True),
                                                      Users.type == "admin")).all()}
    users = [u for u in Users.query.filter(Users.type != "admin").all()]
    chals = Challenges.query.all()
    visible = [c for c in chals if c.state == "visible"]
    qpoints = Counter()
    for cid, pts in db.session.query(AtlasQuestion.challenge_id, AtlasQuestion.points).all():
        qpoints[cid] += pts or 0
    solves = Counter(cid for cid, uid in rng(db.session.query(Solves.challenge_id, Solves.user_id), Solves.date).all() if uid not in hidden)
    fails = Counter(cid for cid, uid in rng(db.session.query(Fails.challenge_id, Fails.user_id), Fails.date).all() if uid not in hidden)
    right = Counter(cid for cid, uid in rng(db.session.query(AtlasAnswer.challenge_id, AtlasAnswer.user_id)
                    .filter(AtlasAnswer.solved_key.isnot(None)), AtlasAnswer.date).all() if uid not in hidden)
    wrong_ans = Counter(cid for cid, uid in rng(db.session.query(AtlasAnswer.challenge_id, AtlasAnswer.user_id)
                        .filter(AtlasAnswer.correct.is_(False)), AtlasAnswer.date).all() if uid not in hidden)
    playing = len([u for u in users if u.id not in hidden]) or 1
    per = [{"id": c.id, "name": c.name, "category": c.category or "Other", "state": c.state,
            "value": int(c.value or 0) + qpoints.get(c.id, 0), "solves": solves.get(c.id, 0),
            "wrong": fails.get(c.id, 0), "answers": right.get(c.id, 0), "wrong_answers": wrong_ans.get(c.id, 0),
            "solve_pct": round(100.0 * solves.get(c.id, 0) / playing, 1)} for c in chals]
    cats = {}
    for p in per:
        if p["state"] != "visible":
            continue
        c = cats.setdefault(p["category"], {"name": p["category"], "challenges": 0, "points": 0, "solves": 0})
        c["challenges"] += 1; c["points"] += p["value"]; c["solves"] += p["solves"]
    if since or until:
        ranking = _ranking_in(since, until, hidden, users)
    else:
        ranking = insights.rankings("players")
    scores = [r["points"] for r in ranking]
    bins = []
    if scores:
        top = max(scores) or 1
        step = max(1, -(-top // 10))
        edges = list(range(0, step * 10 + 1, step))
        counts = Counter(min(9, s // step) if s >= 0 else 0 for s in scores)
        bins = [{"from": edges[i], "to": edges[i + 1] - 1, "n": counts.get(i, 0)} for i in range(10)]
    total_solves, total_fails = sum(solves.values()), sum(fails.values())
    return {
        "totals": {
            "users": len(users), "teams": Teams.query.count() if teams_mode() else None,
            "ips": rng(db.session.query(db.func.count(db.distinct(Tracking.ip))).filter(Tracking.type.is_(None)), Tracking.date).scalar() or 0,
            "active_users": len({uid for (uid,) in rng(db.session.query(Tracking.user_id).filter(Tracking.type.is_(None)), Tracking.date).distinct().all()
                                 if uid not in hidden}) if (since or until) else None,
            "challenges": len(visible), "hidden_challenges": len(chals) - len(visible),
            "points": sum(p["value"] for p in per if p["state"] == "visible"),
            "solves": total_solves, "wrong": total_fails,
            "accuracy": round(100.0 * total_solves / (total_solves + total_fails), 1) if (total_solves + total_fails) else None,
            "answers": sum(right.values()), "wrong_answers": sum(wrong_ans.values()),
            "hints": rng(Unlocks.query.filter_by(type="hints"), Unlocks.date).count(),
            "scored": len([s for s in scores if s > 0]),
        },
        "challenges": sorted(per, key=lambda p: (-p["solves"], p["name"].lower())),
        "categories": sorted(cats.values(), key=lambda c: (-c["points"], c["name"].lower())),
        "score_bins": bins,
        "top": ranking[:20],
        "ranking": _ranking_details(ranking, users, hidden, rng, since, until),
        "window": _span(_window(since, until)) if (since or until) else None,
    }


def _ranking_details(ranking, users, hidden, rng, since, until):
    """Every user (not hidden or banned), ranked, with what they did: the users with no points come last."""
    from CTFd.models import Unlocks
    byid = {u.id: u for u in users if u.id not in hidden}
    fails = Counter(uid for (uid,) in rng(db.session.query(Fails.user_id), Fails.date).all())
    hints = Counter(uid for (uid,) in rng(db.session.query(Unlocks.user_id).filter(Unlocks.type == "hints"), Unlocks.date).all())
    last_solve = dict(rng(db.session.query(Solves.user_id, db.func.max(Solves.date)), Solves.date).group_by(Solves.user_id).all())
    last_seen = dict(rng(db.session.query(Tracking.user_id, db.func.max(Tracking.date)).filter(Tracking.type.is_(None)), Tracking.date)
                     .group_by(Tracking.user_id).all())
    out, seen = [], set()
    for r in ranking:
        if r["id"] not in byid:
            continue
        seen.add(r["id"])
        out.append(dict(r))
    for u in sorted((u for uid, u in byid.items() if uid not in seen), key=lambda u: (u.name or "").lower()):
        out.append({"id": u.id, "name": u.name, "points": 0, "solved": 0, "questions": 0})
    for n, r in enumerate(out, start=1):
        u = byid[r["id"]]
        tries = r["solved"] + fails.get(u.id, 0)
        r.update({"rank": n, "country": u.country or "", "country_name": _cname(u.country) or "",
                  "institution": (u.affiliation or "").strip(), "wrong": fails.get(u.id, 0), "hints": hints.get(u.id, 0),
                  "accuracy": round(100.0 * r["solved"] / tries, 1) if tries else None,
                  "last_solve": _iso(last_solve.get(u.id)), "last_seen": _iso(last_seen.get(u.id)),
                  "created": _iso(u.created)})
        r.pop("url", None); r.pop("team_url", None); r.pop("kind", None)
    return out


def _ranking_in(since, until, hidden, users):
    """Users ranked by the points they earned between since and until (final flags + question awards)."""
    from CTFd.models import Awards
    names = {u.id: u.name for u in users if u.id not in hidden}
    value = dict(db.session.query(Challenges.id, Challenges.value).all())
    pts, solved, questions = Counter(), Counter(), Counter()
    for uid, cid, d in db.session.query(Solves.user_id, Solves.challenge_id, Solves.date).all():
        if uid in names and _in(d, since, until):
            pts[uid] += int(value.get(cid) or 0); solved[uid] += 1
    for uid, v, d in db.session.query(Awards.user_id, Awards.value, Awards.date).all():
        if uid in names and _in(d, since, until):
            pts[uid] += int(v or 0)
    for uid, d in db.session.query(AtlasAnswer.user_id, AtlasAnswer.date).filter(AtlasAnswer.solved_key.isnot(None)).all():
        if uid in names and _in(d, since, until):
            questions[uid] += 1
    ids = set(pts) | set(questions)
    rows = sorted(({"id": uid, "name": names[uid], "points": pts.get(uid, 0), "solved": solved.get(uid, 0),
                    "questions": questions.get(uid, 0)} for uid in ids), key=lambda r: (-r["points"], r["name"].lower()))
    for n, r in enumerate(rows, start=1):
        r["rank"] = n
    return rows



# --------------------------------------------------------------------------
# Filtered lists for the platform's own paginated admin pages
# --------------------------------------------------------------------------
def flag_submissions(f, page=1, per_page=50):
    """Final-flag submissions (Admin > Submissions) with date, user, challenge, IP, result and text filters."""
    from CTFd.models import Submissions
    q = (db.session.query(Submissions, Users.name, Challenges.name, Challenges.category)
         .outerjoin(Users, Users.id == Submissions.user_id).outerjoin(Challenges, Challenges.id == Submissions.challenge_id))
    if f.get("type") in ("correct", "incorrect"):
        q = q.filter(Submissions.type == f["type"])
    if f.get("since"):
        q = q.filter(Submissions.date >= f["since"])
    if f.get("until"):
        q = q.filter(Submissions.date < f["until"])
    for key, col in (("user", Users.name), ("challenge", Challenges.name), ("ip", Submissions.ip),
                     ("q", Submissions.provided), ("category", Challenges.category)):
        if _like(f.get(key)):
            q = q.filter(col.ilike(_like(f[key])))
    total = q.count()
    page = max(1, int(page or 1))
    rows = q.order_by(Submissions.date.desc()).offset((page - 1) * per_page).limit(per_page).all()
    team_names = dict(db.session.query(Teams.id, Teams.name).all()) if teams_mode() else {}
    return {"total": total, "page": page, "pages": max(1, -(-total // per_page)),
            "rows": [{"id": s.id, "date": _iso(s.date), "user": un, "user_id": s.user_id, "team": team_names.get(s.team_id),
                      "challenge": cn, "challenge_id": s.challenge_id, "category": cat, "type": s.type,
                      "provided": (s.provided or "")[:300], "ip": s.ip} for s, un, cn, cat in rows]}


def user_list(f, page=1, per_page=50):
    """Admin > Users with registration dates, country, institution, status and last-seen filters."""
    users = Users.query.all()
    last = dict(db.session.query(Tracking.user_id, db.func.max(Tracking.date)).filter(Tracking.type.is_(None))
                .group_by(Tracking.user_id).all())
    rows = _filter_users(users, f, last)
    if f.get("seen_since"):
        rows = [u for u in rows if last.get(u.id) and last[u.id] >= f["seen_since"]]
    if f.get("kind") in ("admin", "user"):
        rows = [u for u in rows if u.type == f["kind"]]
    rows.sort(key=lambda u: u.id)
    total = len(rows)
    page = max(1, int(page or 1))
    team_names = dict(db.session.query(Teams.id, Teams.name).all()) if teams_mode() else {}
    out = rows[(page - 1) * per_page: page * per_page]
    return {"total": total, "page": page, "pages": max(1, -(-total // per_page)),
            "countries": sorted({u.country for u in users if u.country}),
            "rows": [{"id": u.id, "name": u.name, "email": u.email, "type": u.type, "team": team_names.get(u.team_id),
                      "country": u.country, "country_name": _cname(u.country), "institution": u.affiliation,
                      "created": _iso(u.created), "last_seen": _iso(last.get(u.id)), "verified": bool(u.verified),
                      "banned": bool(u.banned), "hidden": bool(u.hidden)} for u in out]}


# --------------------------------------------------------------------------
# Compare the best N users side by side (Admin > Statistics > Compare top N)
# --------------------------------------------------------------------------
def compare(top=5, since=None, until=None, ids=None):
    """The top N users of the ranking (or the users in `ids`), each with category strengths, a score line,
    solve times, first bloods and activity. since / until limit everything to that range."""
    from CTFd.models import Awards, Unlocks
    ranking = overview(since, until)["ranking"]
    if ids:
        pick = [r for r in ranking if r["id"] in set(ids)]
    else:
        pick = ranking[:max(1, min(int(top or 5), 20))]
    uids = [r["id"] for r in pick]
    if not uids:
        return {"users": [], "categories": [], "window": _span(_window(since, until)) if (since or until) else None}
    chals = {c.id: c for c in Challenges.query.filter(Challenges.state == "visible").all()}
    qpts = Counter()
    for cid, pts in db.session.query(AtlasQuestion.challenge_id, AtlasQuestion.points).all():
        qpts[cid] += pts or 0
    cats = defaultdict(lambda: {"challenges": 0, "points": 0})
    for c in chals.values():
        k = c.category or "Other"
        cats[k]["challenges"] += 1
        cats[k]["points"] += int(c.value or 0) + qpts.get(c.id, 0)
    hidden = {u.id for u in Users.query.filter(db.or_(Users.hidden.is_(True), Users.banned.is_(True),
                                                      Users.type == "admin")).all()}
    # first bloods: the first user (not hidden) to solve each challenge
    first = {}
    for uid, cid, d in db.session.query(Solves.user_id, Solves.challenge_id, Solves.date).order_by(Solves.date).all():
        if uid not in hidden and cid not in first:
            first[cid] = (uid, d)
    opened = {(uid, cid): d for uid, cid, d in db.session.query(Tracking.user_id, Tracking.target, db.func.min(Tracking.date))
              .filter(Tracking.type == "challenges.open", Tracking.user_id.in_(uids)).group_by(Tracking.user_id, Tracking.target).all()}
    award_val = dict(db.session.query(Awards.id, Awards.value).filter(Awards.user_id.in_(uids)).all())
    per = {uid: {"cat_points": Counter(), "cat_solved": Counter(), "events": [], "times": [], "days": set(),
                 "first_bloods": 0, "hint_cost": 0} for uid in uids}
    for uid, cid, d in db.session.query(Solves.user_id, Solves.challenge_id, Solves.date).filter(Solves.user_id.in_(uids)).all():
        if cid not in chals or not _in(d, since, until):
            continue
        p = per[uid]; c = chals[cid]; k = c.category or "Other"
        p["cat_points"][k] += int(c.value or 0); p["cat_solved"][k] += 1
        p["events"].append((d, int(c.value or 0), c.name)); p["days"].add(d.date())
        st = opened.get((uid, cid))
        if st and d >= st:
            p["times"].append(int((d - st).total_seconds()))
        if first.get(cid, (None,))[0] == uid:
            p["first_bloods"] += 1
    for uid, cid, d, aid in db.session.query(AtlasAnswer.user_id, AtlasAnswer.challenge_id, AtlasAnswer.date, AtlasAnswer.award_id) \
            .filter(AtlasAnswer.user_id.in_(uids), AtlasAnswer.solved_key.isnot(None)).all():
        if cid not in chals or not _in(d, since, until):
            continue
        v = int(award_val.get(aid) or 0)
        per[uid]["cat_points"][chals[cid].category or "Other"] += v
        per[uid]["events"].append((d, v, "Question in " + chals[cid].name)); per[uid]["days"].add(d.date())
    for uid, d in db.session.query(Fails.user_id, Fails.date).filter(Fails.user_id.in_(uids)).all():
        if _in(d, since, until):
            per[uid]["days"].add(d.date())
    from CTFd.models import Hints
    hints = {h.id: h for h in Hints.query.all()}
    for uid, target, d in db.session.query(Unlocks.user_id, Unlocks.target, Unlocks.date) \
            .filter(Unlocks.user_id.in_(uids), Unlocks.type == "hints").all():
        if _in(d, since, until) and hints.get(target):
            per[uid]["hint_cost"] += int(hints[target].cost or 0)
    users = []
    for r in pick:
        p = per[r["id"]]
        ev = sorted(p["events"])
        total, line = 0, []
        for d, v, what in ev:
            total += v
            line.append({"date": _iso(d), "points": total, "what": what, "gain": v})
        t = sorted(p["times"])
        users.append(dict(r, **{
            "categories": {k: {"points": p["cat_points"].get(k, 0), "solved": p["cat_solved"].get(k, 0),
                               "pct": round(100.0 * p["cat_points"].get(k, 0) / v["points"], 1) if v["points"] else 0}
                           for k, v in cats.items()},
            "line": line, "first_bloods": p["first_bloods"], "active_days": len(p["days"]), "hint_cost": p["hint_cost"],
            "avg_seconds": int(sum(t) / len(t)) if t else None, "median_seconds": int(median(t)) if t else None,
            "fastest_seconds": t[0] if t else None,
            "strongest": max(cats, key=lambda k: (p["cat_points"].get(k, 0) / (cats[k]["points"] or 1), k)) if p["cat_points"] else None,
        }))
    return {"users": users,
            "categories": [{"name": k, "challenges": v["challenges"], "points": v["points"]} for k, v in sorted(cats.items())],
            "window": _span(_window(since, until)) if (since or until) else None}
