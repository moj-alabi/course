"""
Questions inside an ATLAS challenge.

* Each question has its own points, given (as a CTFd award, so the scoreboard counts it)
  the first time a student / team answers it correctly. Unlimited attempts, no penalty.
* The challenge's own flag still completes the challenge. Without it the challenge is not
  solved and the student keeps only the question points.
* Right answers never leave the server; students only see "correct" / "wrong".
"""
import json

from sqlalchemy.exc import IntegrityError

from CTFd.models import Awards, db
from CTFd.utils.user import get_ip

from . import events
from .models import AtlasAnswer, AtlasHintLink, AtlasQuestion, utcnow

KINDS = ("choice", "multi", "text")
KIND_LABELS = {"choice": "Multiple choice", "multi": "Tick all that apply", "text": "Answer / flag"}
MAX_OPTIONS = 10


class QuestionError(ValueError):
    pass


# --------------------------------------------------------------------------
# Validation (admin editor)
# --------------------------------------------------------------------------
def clean(data):
    """Turn editor input into column values, or raise QuestionError with a readable message."""
    kind = str(data.get("kind") or "").strip()
    if kind not in KINDS:
        raise QuestionError("Pick a question type.")
    prompt = str(data.get("prompt") or "").strip()
    if not prompt:
        raise QuestionError("Write the question.")
    if len(prompt) > 2000:
        raise QuestionError("The question is too long (max 2000 characters).")
    try:
        points = int(data.get("points") or 0)
    except (TypeError, ValueError):
        raise QuestionError("Points must be a whole number.")
    if not 0 <= points <= 10000:
        raise QuestionError("Points must be between 0 and 10000.")

    out = {"kind": kind, "prompt": prompt, "points": points,
           "case_sensitive": bool(data.get("case_sensitive")), "options": None}
    if kind in ("choice", "multi"):
        options = [str(o).strip() for o in (data.get("options") or [])]
        options = [o for o in options if o]
        if not 2 <= len(options) <= MAX_OPTIONS:
            raise QuestionError("Give between 2 and %d options." % MAX_OPTIONS)
        if any(len(o) > 300 for o in options):
            raise QuestionError("Each option can be at most 300 characters.")
        if len(set(o.lower() for o in options)) != len(options):
            raise QuestionError("Two options have the same text.")
        try:
            right = sorted({int(i) for i in (data.get("correct") or [])})
        except (TypeError, ValueError):
            raise QuestionError("Mark the right answer.")
        if not right or any(i < 0 or i >= len(options) for i in right):
            raise QuestionError("Mark the right answer.")
        if kind == "choice" and len(right) != 1:
            raise QuestionError("A multiple-choice question has exactly one right answer.")
        out["options"] = json.dumps(options)
        out["answer"] = json.dumps(right[0] if kind == "choice" else right)
        out["case_sensitive"] = False
    else:
        accepted = [str(a).strip() for a in (data.get("accepted") or [])]
        accepted = [a for a in accepted if a]
        if not accepted:
            raise QuestionError("Give at least one accepted answer.")
        if len(accepted) > 20 or any(len(a) > 300 for a in accepted):
            raise QuestionError("Up to 20 accepted answers, each at most 300 characters.")
        out["answer"] = json.dumps(accepted)
    return out


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------
def totals(challenge_ids):
    """{challenge_id: sum of its question points} for the given challenges."""
    ids = [int(i) for i in challenge_ids]
    if not ids:
        return {}
    rows = (db.session.query(AtlasQuestion.challenge_id, db.func.sum(AtlasQuestion.points))
            .filter(AtlasQuestion.challenge_id.in_(ids)).group_by(AtlasQuestion.challenge_id).all())
    return {cid: int(total or 0) for cid, total in rows if total}


def points_for(challenge):
    """What a challenge is worth in total: the final flag plus every question."""
    flag = int(challenge.value or 0)
    q = totals([challenge.id]).get(challenge.id, 0)
    return {"flag": flag, "questions": q, "total": flag + q}


# --------------------------------------------------------------------------
# Hints that belong to a question
# --------------------------------------------------------------------------
def challenge_hints(challenge_id):
    """The challenge's CTFd hints in the order CTFd numbers them (Hint 1, Hint 2, ...)."""
    from CTFd.models import Hints
    return Hints.query.filter_by(challenge_id=challenge_id).order_by(Hints.id).all()


def hint_links(challenge_id):
    """{hint_id: question_id} for this challenge."""
    ids = [h.id for h in challenge_hints(challenge_id)]
    if not ids:
        return {}
    return {l.hint_id: l.question_id for l in AtlasHintLink.query.filter(AtlasHintLink.hint_id.in_(ids))}


def check_hint_ids(challenge_id, hint_ids):
    valid = {h.id for h in challenge_hints(challenge_id)}
    try:
        wanted = {int(h) for h in (hint_ids or [])}
    except (TypeError, ValueError):
        raise QuestionError("Hints must be hint IDs.")
    if not wanted <= valid:
        raise QuestionError("A chosen hint does not belong to this challenge.")
    return wanted


def set_hints(q, hint_ids):
    """Attach exactly these hints (of the same challenge) to question q."""
    wanted = check_hint_ids(q.challenge_id, hint_ids)
    AtlasHintLink.query.filter(AtlasHintLink.question_id == q.id,
                               ~AtlasHintLink.hint_id.in_(wanted or {0})).delete(synchronize_session=False)
    for hid in wanted:
        link = AtlasHintLink.query.get(hid)
        if link is None:
            db.session.add(AtlasHintLink(hint_id=hid, question_id=q.id))
        else:
            link.question_id = q.id          # a hint belongs to one question at most
    db.session.commit()


def hints_for_player(challenge_id, user):
    """Per question (and None = general) the hints, numbered like CTFd, with unlock state."""
    from CTFd.models import Unlocks
    from CTFd.utils import get_config
    from CTFd.utils.modes import TEAMS_MODE
    hints = challenge_hints(challenge_id)
    links = hint_links(challenge_id)
    unlocked = set()
    if user is not None and hints:
        q = Unlocks.query.filter(Unlocks.type == "hints", Unlocks.target.in_([h.id for h in hints]))
        if get_config("user_mode") == TEAMS_MODE and user.team_id:
            q = q.filter(Unlocks.team_id == user.team_id)
        else:
            q = q.filter(Unlocks.user_id == user.id)
        unlocked = {u.target for u in q.all()}
    out = {}
    for n, h in enumerate(hints, start=1):
        out.setdefault(links.get(h.id), []).append({
            "id": h.id, "number": n, "cost": h.cost or 0,
            "available": (h.cost or 0) == 0 or h.id in unlocked,
        })
    return out


def for_challenge(challenge_id):
    return (AtlasQuestion.query.filter_by(challenge_id=challenge_id)
            .order_by(AtlasQuestion.position, AtlasQuestion.id).all())


def _solved_ids(challenge_id, account_id):
    rows = AtlasAnswer.query.filter(
        AtlasAnswer.challenge_id == challenge_id, AtlasAnswer.account_id == account_id,
        AtlasAnswer.solved_key.isnot(None)).all()
    return {r.question_id for r in rows}


def student_view(challenge_id, account_id, user=None):
    """What a student may see: never the answers."""
    hints = hints_for_player(challenge_id, user)
    solved = _solved_ids(challenge_id, account_id)
    tries = dict(db.session.query(AtlasAnswer.question_id, db.func.count(AtlasAnswer.id))
                 .filter_by(challenge_id=challenge_id, account_id=account_id)
                 .group_by(AtlasAnswer.question_id).all())
    out = []
    for n, q in enumerate(for_challenge(challenge_id), start=1):
        out.append({
            "id": q.id, "number": n, "kind": q.kind, "kind_label": KIND_LABELS[q.kind],
            "prompt": q.prompt, "options": json.loads(q.options) if q.options else [],
            "points": q.points, "solved": q.id in solved, "attempts": tries.get(q.id, 0),
            "hints": hints.get(q.id, []),
        })
    return out


def admin_view(q):
    data = {"id": q.id, "position": q.position, "kind": q.kind, "prompt": q.prompt,
            "points": q.points, "case_sensitive": bool(q.case_sensitive),
            "options": json.loads(q.options) if q.options else []}
    ans = json.loads(q.answer)
    if q.kind == "choice":
        data["correct"] = [ans]
    elif q.kind == "multi":
        data["correct"] = ans
    else:
        data["accepted"] = ans
    data["solved_by"] = AtlasAnswer.query.filter(
        AtlasAnswer.question_id == q.id, AtlasAnswer.solved_key.isnot(None)).count()
    data["hint_ids"] = [l.hint_id for l in AtlasHintLink.query.filter_by(question_id=q.id)]
    return data


# --------------------------------------------------------------------------
# Answering
# --------------------------------------------------------------------------
def check(q, submitted):
    """Return (is_correct, short text of what was submitted). Raises QuestionError on bad input."""
    if q.kind == "text":
        text = str(submitted if submitted is not None else "").strip()
        if not text:
            raise QuestionError("Type an answer first.")
        accepted = json.loads(q.answer)
        if q.case_sensitive:
            ok = text in accepted
        else:
            ok = text.casefold() in {a.casefold() for a in accepted}
        return ok, text[:300]
    options = json.loads(q.options or "[]")
    if q.kind == "choice":
        try:
            pick = int(submitted)
        except (TypeError, ValueError):
            raise QuestionError("Pick one option first.")
        if not 0 <= pick < len(options):
            raise QuestionError("Pick one option first.")
        return pick == json.loads(q.answer), options[pick][:300]
    # multi
    if not isinstance(submitted, list):
        raise QuestionError("Tick at least one option.")
    try:
        picks = {int(i) for i in submitted}
    except (TypeError, ValueError):
        raise QuestionError("Tick at least one option.")
    if not picks or any(i < 0 or i >= len(options) for i in picks):
        raise QuestionError("Tick at least one option.")
    shown = " | ".join(options[i] for i in sorted(picks))[:300]
    return picks == set(json.loads(q.answer)), shown     # exact set, no partial credit


def answer(q, challenge, user, team, submitted):
    """Record one attempt. Returns {"correct", "already", "points"}."""
    account_id = team.id if team is not None else user.id
    key = "%s:%s" % (q.id, account_id)
    if AtlasAnswer.query.filter_by(solved_key=key).first():
        return {"correct": True, "already": True, "points": 0}
    ok, shown = check(q, submitted)
    number = [x.id for x in for_challenge(challenge.id)].index(q.id) + 1
    row = AtlasAnswer(question_id=q.id, challenge_id=challenge.id, account_id=account_id,
                         user_id=user.id, correct=ok, provided=shown, ip=get_ip(), date=utcnow())
    if not ok:
        db.session.add(row)
        db.session.commit()
        events.record("question_wrong", "Q%d answered wrong: %s" % (number, shown[:120]),
                      challenge=challenge, user=user)
        return {"correct": False, "already": False, "points": 0}

    row.solved_key = key
    db.session.add(row)
    try:
        db.session.flush()      # claims the key; a simultaneous duplicate fails here
    except IntegrityError:
        db.session.rollback()
        return {"correct": True, "already": True, "points": 0}
    if q.points:
        award = Awards(user_id=user.id, team_id=team.id if team is not None else None,
                       name=("Q%d · %s" % (number, challenge.name))[:80],
                       description="ATLAS question %d of \"%s\"" % (number, challenge.name),
                       value=q.points, category=challenge.category, icon="shield")
        db.session.add(award)
        db.session.flush()
        row.award_id = award.id
    db.session.commit()
    _clear_standings()
    events.record("question_correct", "Q%d answered correctly (+%d points)" % (number, q.points),
                  challenge=challenge, user=user)
    return {"correct": True, "already": False, "points": q.points}


def delete_question(q):
    """Remove a question and the points it gave (they would otherwise point at nothing)."""
    award_ids = [r.award_id for r in AtlasAnswer.query.filter(
        AtlasAnswer.question_id == q.id, AtlasAnswer.award_id.isnot(None)).all()]
    if award_ids:
        Awards.query.filter(Awards.id.in_(award_ids)).delete(synchronize_session=False)
    AtlasAnswer.query.filter_by(question_id=q.id).delete(synchronize_session=False)
    AtlasHintLink.query.filter_by(question_id=q.id).delete(synchronize_session=False)
    db.session.delete(q)
    db.session.commit()
    _clear_standings()
    return len(award_ids)


def delete_for_challenge(challenge_id):
    for q in for_challenge(challenge_id):
        delete_question(q)


def _clear_standings():
    try:
        from CTFd.cache import clear_standings
        clear_standings()
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------
# Progress: which accounts answered which questions, and who has the flag
# --------------------------------------------------------------------------
def _accounts(ids, include_hidden):
    """{account_id: (name, url)} for users or teams, depending on the CTF mode."""
    from flask import url_for
    from CTFd.models import Teams, Users
    from CTFd.utils.modes import TEAMS_MODE, get_mode_as_word
    from CTFd.utils import get_config
    teams = get_config("user_mode") == TEAMS_MODE
    model = Teams if teams else Users
    q = model.query.filter(model.id.in_(list(ids) or [0]))
    if not include_hidden:
        q = q.filter(model.hidden.is_(False), model.banned.is_(False))
    endpoint = "teams.public" if teams else "users.public"
    key = "team_id" if teams else "user_id"
    out = {}
    for a in q.all():
        try:
            url = url_for(endpoint, **{key: a.id})
        except Exception:  # noqa: BLE001
            url = None
        out[a.id] = (a.name, url)
    return out


def _flag_solves(challenge_ids):
    """{(challenge_id, account_id): solve date} for the final flags."""
    from CTFd.models import Solves
    from CTFd.utils import get_config
    from CTFd.utils.modes import TEAMS_MODE
    col = Solves.team_id if get_config("user_mode") == TEAMS_MODE else Solves.user_id
    rows = (db.session.query(Solves.challenge_id, col, Solves.date)
            .filter(Solves.challenge_id.in_(list(challenge_ids) or [0])).all())
    return {(c, a): d for c, a, d in rows if a is not None}


def progress(challenge_ids, include_hidden=False, account_id=None):
    """One row per (challenge, account) that answered a question or found the flag."""
    from .models import ProxmoxChallenge
    chals = {c.id: c for c in ProxmoxChallenge.query.filter(ProxmoxChallenge.id.in_(list(challenge_ids) or [0]))}
    qcount = dict(db.session.query(AtlasQuestion.challenge_id, db.func.count(AtlasQuestion.id))
                  .filter(AtlasQuestion.challenge_id.in_(list(chals) or [0]))
                  .group_by(AtlasQuestion.challenge_id).all())
    qpoints = totals(chals)
    q = (db.session.query(AtlasAnswer.challenge_id, AtlasAnswer.account_id,
                          db.func.count(AtlasAnswer.id), db.func.sum(AtlasQuestion.points), db.func.max(AtlasAnswer.date))
         .join(AtlasQuestion, AtlasQuestion.id == AtlasAnswer.question_id)
         .filter(AtlasAnswer.challenge_id.in_(list(chals) or [0]), AtlasAnswer.solved_key.isnot(None)))
    if account_id is not None:
        q = q.filter(AtlasAnswer.account_id == account_id)
    answered = {(c, a): (n, int(p or 0), d) for c, a, n, p, d in q.group_by(AtlasAnswer.challenge_id, AtlasAnswer.account_id).all()}
    flags = _flag_solves(chals)
    if account_id is not None:
        flags = {k: v for k, v in flags.items() if k[1] == account_id}
    keys = set(answered) | set(flags)
    names = _accounts({a for _, a in keys}, include_hidden)
    rows = []
    for cid, aid in keys:
        if aid not in names or cid not in chals:
            continue
        n, pts, last = answered.get((cid, aid), (0, 0, None))
        flag_date = flags.get((cid, aid))
        chal = chals[cid]
        earned = pts + (int(chal.value or 0) if flag_date else 0)
        total = int(chal.value or 0) + qpoints.get(cid, 0)
        dates = [d for d in (last, flag_date) if d]
        rows.append({
            "challenge_id": cid, "challenge_name": chal.name, "account_id": aid,
            "name": names[aid][0], "url": names[aid][1],
            "answered": n, "questions": qcount.get(cid, 0), "question_points": pts,
            "flag": bool(flag_date), "earned": earned, "total": total,
            "percent": int(round(100.0 * earned / total)) if total else 0,
            "last": max(dates).strftime("%Y-%m-%dT%H:%M:%SZ") if dates else None,
        })
    rows.sort(key=lambda r: (r["challenge_name"], -r["earned"], r["last"] or ""))
    return rows
