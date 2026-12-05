"""
Rankings (hall of fame, players, teams, institutions, countries) and per-player insights
(what they solved, where they struggled, how long they took). Read-only: nothing here changes data.
"""
from collections import defaultdict

from CTFd.models import Awards, Challenges, Fails, Hints, Solves, Teams, Tracking, Unlocks, Users, db
from CTFd.utils import get_config
from CTFd.utils.countries import lookup_country_code
from CTFd.utils.modes import TEAMS_MODE

from .models import AtlasAnswer, AtlasQuestion, ProxmoxInstance, utcnow


def teams_mode():
    return get_config("user_mode") == TEAMS_MODE


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _country(code):
    code = (code or "").strip()
    return {"code": code, "name": lookup_country_code(code) or code} if code else None


def _account_url(kind, account_id):
    from flask import url_for
    try:
        return url_for("teams.public" if kind == "team" else "users.public", **{
            ("team_id" if kind == "team" else "user_id"): account_id})
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------
# Rankings
# --------------------------------------------------------------------------
def _visible_challenge_ids(admin=False):
    q = db.session.query(Challenges.id)
    if not admin:
        q = q.filter(Challenges.state == "visible")
    return {cid for (cid,) in q.all()}


def _counts(column, visible):
    """{account: number of final flags solved} grouped by Solves.<column>."""
    rows = (db.session.query(column, db.func.count(Solves.id))
            .filter(Solves.challenge_id.in_(visible or {0})).group_by(column).all())
    return {a: n for a, n in rows if a is not None}


def _question_counts(column):
    rows = (db.session.query(column, db.func.count(AtlasAnswer.id))
            .filter(AtlasAnswer.solved_key.isnot(None)).group_by(column).all())
    return dict(rows)


def _player_rows(visible):
    """Every visible player with points: name, team, country, institution, points, solves, questions."""
    from CTFd.utils.scores import get_user_standings
    standings = get_user_standings(fields=[Users.country, Users.affiliation])
    solves = _counts(Solves.user_id, visible)
    questions = _question_counts(AtlasAnswer.user_id)
    teams = {}
    if teams_mode():
        ids = {s.team_id for s in standings if s.team_id}
        teams = {t.id: t for t in Teams.query.filter(Teams.id.in_(ids or {0}))}
    out = []
    for s in standings:
        t = teams.get(s.team_id)
        out.append({
            "kind": "user", "id": s.user_id, "name": s.name, "url": _account_url("user", s.user_id),
            "team": t.name if t else None, "team_url": _account_url("team", t.id) if t else None,
            "country": _country(s.country or (t.country if t else None)),
            "institution": (s.affiliation or (t.affiliation if t else None) or "").strip() or None,
            "points": int(s.score or 0), "solved": solves.get(s.user_id, 0),
            "questions": questions.get(s.user_id, 0),
        })
    return out


def _team_rows(visible):
    from CTFd.utils.scores import get_team_standings
    standings = get_team_standings(fields=[Teams.country, Teams.affiliation])
    solves = _counts(Solves.team_id, visible)
    questions = _question_counts(AtlasAnswer.account_id)
    members = dict(db.session.query(Users.team_id, db.func.count(Users.id))
                   .filter(Users.team_id.isnot(None), Users.hidden.is_(False), Users.banned.is_(False))
                   .group_by(Users.team_id).all())
    return [{
        "kind": "team", "id": s.team_id, "name": s.name, "url": _account_url("team", s.team_id),
        "country": _country(s.country), "institution": (s.affiliation or "").strip() or None,
        "members": members.get(s.team_id, 0),
        "points": int(s.score or 0), "solved": solves.get(s.team_id, 0), "questions": questions.get(s.team_id, 0),
    } for s in standings]


def _group(players, key):
    groups = {}
    for p in players:
        k = key(p)
        if not k:
            continue
        g = groups.setdefault(k[0], {"name": k[1], "code": k[0], "points": 0, "players": 0, "solved": 0,
                                     "questions": 0, "best": None, "best_points": -1})
        g["points"] += p["points"]; g["players"] += 1
        g["solved"] += p["solved"]; g["questions"] += p["questions"]
        if p["points"] > g["best_points"]:
            g["best"], g["best_points"] = p["name"], p["points"]
    rows = sorted(groups.values(), key=lambda g: (-g["points"], g["name"].lower()))
    for g in rows:
        g.pop("best_points")
    return rows


def rankings(view, admin=False):
    """Ranked rows for one view. Accounts ranked by points (CTFd's own tie-break order)."""
    visible = _visible_challenge_ids(admin)
    if view == "teams" and teams_mode():
        rows = _team_rows(visible)
    elif view in ("institutions", "countries"):
        players = _player_rows(visible)
        if view == "institutions":
            rows = _group(players, lambda p: (p["institution"].lower(), p["institution"]) if p["institution"] else None)
        else:
            rows = _group(players, lambda p: (p["country"]["code"], p["country"]["name"]) if p["country"] else None)
    elif view == "global" and teams_mode():
        rows = _team_rows(visible)
    else:
        rows = _player_rows(visible)
    for n, r in enumerate(rows, start=1):
        r["rank"] = n
    return rows


# --------------------------------------------------------------------------
# Insights for one player or team
# --------------------------------------------------------------------------
def machine_seconds(inst, now=None):
    """How long a machine was up: from becoming reachable to being stopped, expired or failed.

    Starts that never became reachable count 0. Older rows without these times fall back to
    created_at / expires_at so a machine is never counted past its own lifetime.
    """
    now = now or utcnow()
    if inst.status == "provisioning":
        return 0
    start = inst.running_at or (inst.created_at if inst.status != "failed" else None)
    if start is None:
        return 0
    if inst.ended_at:
        end = inst.ended_at
    elif inst.status in ("running", "stopping"):
        end = now
    else:   # ended before ended_at existed: never longer than its lifetime
        end = min(x for x in (inst.updated_at, inst.expires_at, now) if x is not None)
    return max(0, int((end - start).total_seconds()))


def _rank_of(kind, account_id):
    from CTFd.utils.scores import get_standings, get_team_standings, get_user_standings
    if kind == "team":
        standings, col = get_team_standings(), "team_id"
    elif teams_mode():
        standings, col = get_user_standings(), "user_id"
    else:
        standings, col = get_standings(), "account_id"
    for n, s in enumerate(standings, start=1):
        if getattr(s, col) == account_id:
            return n, len(standings)
    return None, len(standings)


def account_insights(kind, account_id, admin=False):
    """Everything the profile 'Insights' section shows. kind is 'user' or 'team'."""
    is_team = kind == "team"
    if is_team:
        user_ids = [u.id for u in Users.query.filter_by(team_id=account_id).all()]
        solve_f, fail_f = Solves.team_id == account_id, Fails.team_id == account_id
        award_f, unlock_f = Awards.team_id == account_id, Unlocks.team_id == account_id
        ans_f = AtlasAnswer.account_id == account_id
    else:
        user_ids = [account_id]
        solve_f, fail_f = Solves.user_id == account_id, Fails.user_id == account_id
        award_f, unlock_f = Awards.user_id == account_id, Unlocks.user_id == account_id
        ans_f = AtlasAnswer.user_id == account_id
    inst_f = ProxmoxInstance.user_id.in_(user_ids or [0]) if not is_team else ProxmoxInstance.account_id == account_id

    cq = Challenges.query
    if not admin:
        cq = cq.filter(Challenges.state == "visible")
    chals = {c.id: c for c in cq.all()}
    qtotal = dict(db.session.query(AtlasQuestion.challenge_id, db.func.sum(AtlasQuestion.points))
                  .group_by(AtlasQuestion.challenge_id).all())
    qcount = dict(db.session.query(AtlasQuestion.challenge_id, db.func.count(AtlasQuestion.id))
                  .group_by(AtlasQuestion.challenge_id).all())

    per = defaultdict(lambda: {"first": None, "last": None, "solved_at": None, "wrong_flags": 0, "wrong_answers": 0,
                               "answered": 0, "q_points": 0, "hints": 0, "hint_cost": 0, "machine_seconds": 0})

    def touch(cid, when):
        if cid not in chals or when is None:
            return
        p = per[cid]
        p["first"] = when if p["first"] is None or when < p["first"] else p["first"]
        p["last"] = when if p["last"] is None or when > p["last"] else p["last"]

    for s in Solves.query.filter(solve_f).all():
        if s.challenge_id in chals:
            per[s.challenge_id]["solved_at"] = s.date
            touch(s.challenge_id, s.date)
    for f in Fails.query.filter(fail_f).all():
        if f.challenge_id in chals:
            per[f.challenge_id]["wrong_flags"] += 1
            touch(f.challenge_id, f.date)
    if user_ids:
        for t in Tracking.query.filter(Tracking.type == "challenges.open", Tracking.user_id.in_(user_ids)).all():
            touch(t.target, t.date)
    for a in (AtlasAnswer.query.filter(ans_f).all()):
        if a.challenge_id not in chals:
            continue
        if a.solved_key:
            per[a.challenge_id]["answered"] += 1
        elif not a.correct:
            per[a.challenge_id]["wrong_answers"] += 1
        touch(a.challenge_id, a.date)
    qpts = dict(db.session.query(AtlasAnswer.question_id, AtlasQuestion.points)
                .join(AtlasQuestion, AtlasQuestion.id == AtlasAnswer.question_id)
                .filter(ans_f, AtlasAnswer.solved_key.isnot(None)).all())
    for a in AtlasAnswer.query.filter(ans_f, AtlasAnswer.solved_key.isnot(None)).all():
        if a.challenge_id in chals:
            per[a.challenge_id]["q_points"] += qpts.get(a.question_id, 0)
    hint_map = {h.id: h for h in Hints.query.all()}
    for u in Unlocks.query.filter(unlock_f, Unlocks.type == "hints").all():
        h = hint_map.get(u.target)
        if h and h.challenge_id in chals:
            per[h.challenge_id]["hints"] += 1
            per[h.challenge_id]["hint_cost"] += h.cost or 0
            touch(h.challenge_id, u.date)
    now = utcnow()
    for i in ProxmoxInstance.query.filter(inst_f).all():
        if i.challenge_id not in chals or not i.created_at:
            continue
        p = per[i.challenge_id]
        if i.status in ("running", "stopping") and not i.ended_at:
            p["running_now"] = p.get("running_now") or i.status == "running"
        p["machines"] = p.get("machines", 0) + 1
        p["machine_seconds"] += machine_seconds(i, now)
        touch(i.challenge_id, i.created_at)
        touch(i.challenge_id, i.ended_at or (now if i.status in ("running", "stopping") else None))

    rows, cats = [], {}
    for cid, c in chals.items():
        total = int(c.value or 0) + int(qtotal.get(cid, 0) or 0)
        cat = cats.setdefault(c.category or "Other", {"name": c.category or "Other", "earned": 0, "total": 0,
                                                      "solved": 0, "challenges": 0, "started": 0})
        cat["total"] += total
        cat["challenges"] += 1
        if cid not in per:
            continue
        p = per[cid]
        earned = (int(c.value or 0) if p["solved_at"] else 0) + p["q_points"]
        cat["earned"] += earned
        cat["started"] += 1
        cat["solved"] += 1 if p["solved_at"] else 0
        start = p["first"]
        rows.append({
            "id": cid, "name": c.name, "category": c.category, "type": c.type,
            "status": "solved" if p["solved_at"] else ("progress" if (p["answered"] or p["wrong_flags"] or p["wrong_answers"]
                                                                        or p["machine_seconds"] or p["hints"]) else "opened"),
            "earned": earned, "total": total, "percent": int(round(100.0 * earned / total)) if total else 0,
            "questions": int(qcount.get(cid, 0) or 0), "answered": p["answered"],
            "wrong_flags": p["wrong_flags"], "wrong_answers": p["wrong_answers"],
            "hints": p["hints"], "hint_cost": p["hint_cost"], "machine_minutes": round(p["machine_seconds"] / 60),
            "machine_seconds": p["machine_seconds"], "machines": p.get("machines", 0), "running_now": bool(p.get("running_now")),
            "has_machine": c.type == "atlas",
            "first_seen": _iso(start), "solved_at": _iso(p["solved_at"]),
            "time_to_solve": int((p["solved_at"] - start).total_seconds()) if p["solved_at"] and start else None,
            "time_spent": int(((p["solved_at"] or p["last"]) - start).total_seconds()) if start else None,
        })
    rows.sort(key=lambda r: (0 if r["status"] == "solved" else 1, r["solved_at"] or "", r["first_seen"] or ""))
    for cat in cats.values():
        cat["percent"] = int(round(100.0 * cat["earned"] / cat["total"])) if cat["total"] else 0
    categories = sorted(cats.values(), key=lambda c: c["name"].lower())

    flags_ok = sum(1 for r in rows if r["status"] == "solved")
    answers_ok = sum(r["answered"] for r in rows)
    wrong = sum(r["wrong_flags"] + r["wrong_answers"] for r in rows)
    solve_times = [r["time_to_solve"] for r in rows if r["time_to_solve"] is not None]
    rank, of = _rank_of(kind, account_id)
    points = sum(int(a.value or 0) for a in Awards.query.filter(award_f).all()) + \
        sum(int(chals[s.challenge_id].value or 0) for s in Solves.query.filter(solve_f).all() if s.challenge_id in chals)
    started = [c for c in categories if c["started"]]
    return {
        "kpis": {
            "points": points, "rank": rank, "of": of,
            "solved": flags_ok, "challenges": len(chals), "started": len(rows),
            "questions": answers_ok, "questions_total": int(sum(qcount.values()) or 0),
            "accuracy": int(round(100.0 * (flags_ok + answers_ok) / (flags_ok + answers_ok + wrong))) if (flags_ok + answers_ok + wrong) else None,
            "wrong": wrong, "hints": sum(r["hints"] for r in rows), "hint_cost": sum(r["hint_cost"] for r in rows),
            "machine_minutes": round(sum(r["machine_seconds"] for r in rows) / 60),
            "machine_seconds": sum(r["machine_seconds"] for r in rows),
            "machines": sum(r["machines"] for r in rows), "running_now": sum(1 for r in rows if r["running_now"]),
            # Challenges (not machine starts) the time was spent on, and whether any lab challenges exist at all.
            "machine_challenges": sum(1 for r in rows if r["machines"]),
            "lab_challenges": sum(1 for c in chals.values() if c.type == "atlas"),
            "avg_solve_seconds": int(sum(solve_times) / len(solve_times)) if solve_times else None,
        },
        "strongest": max(started, key=lambda c: c["percent"])["name"] if started else None,
        "weakest": min(started, key=lambda c: c["percent"])["name"] if len(started) > 1 else None,
        "categories": categories,
        "challenges": rows,
    }
