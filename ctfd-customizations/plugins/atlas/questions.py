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
from .models import AtlasAnswer, AtlasQuestion, utcnow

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


def for_challenge(challenge_id):
    return (AtlasQuestion.query.filter_by(challenge_id=challenge_id)
            .order_by(AtlasQuestion.position, AtlasQuestion.id).all())


def _solved_ids(challenge_id, account_id):
    rows = AtlasAnswer.query.filter(
        AtlasAnswer.challenge_id == challenge_id, AtlasAnswer.account_id == account_id,
        AtlasAnswer.solved_key.isnot(None)).all()
    return {r.question_id for r in rows}


def student_view(challenge_id, account_id):
    """What a student may see: never the answers."""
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
