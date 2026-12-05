"""
Reports: pick results (sections), a period and formats (PDF and/or CSV); download now, or send on a schedule
to a Discord channel and/or email addresses. Every generated file is kept for download (the last few per report).
"""
import csv
import io
import json
import logging
import re
import threading
import time
import zipfile
from datetime import timedelta

from CTFd.models import Challenges, Submissions, Teams, Tracking, Users, db

from . import insights, stats
from .models import AtlasLogin, AtlasReport, AtlasReportRun, ProxmoxEvent, ProxmoxInstance, utcnow

log = logging.getLogger("CTFd.plugins.atlas")

PERIODS = {"1d": ("last 24 hours", 1), "7d": ("last 7 days", 7), "30d": ("last 30 days", 30), "all": ("all time", None)}
FORMATS = ("pdf", "csv")
SCHEDULES = ("manual", "daily", "weekly", "monthly")
DISCORD_CHANNELS = ("", "leaderboard", "activity", "security")
KEEP_RUNS = 10
MAX_FILE = 16 * 1024 * 1024
EMAIL_RE = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+$")


def _d(dt):
    return dt.strftime("%Y-%m-%d %H:%M") if dt else ""


def _since(period):
    days = PERIODS.get(period, PERIODS["7d"])[1]
    return utcnow() - timedelta(days=days) if days else None


def _cn(code):
    return stats._cname(code) or ""


# --------------------------------------------------------------------------
# Sections. Each returns a list of tables: {"title", "headers", "rows", "numeric", "note"}
# --------------------------------------------------------------------------
def s_summary(since, until=None):
    o = stats.overview(since, until)["totals"]
    rows = [["Users", o["users"]], ["Teams", o["teams"] if o["teams"] is not None else "-"],
            ["IP addresses seen", o["ips"]], ["Visible challenges", o["challenges"]],
            ["Hidden challenges", o["hidden_challenges"]], ["Points available", o["points"]],
            ["Users with points" + (" in the period" if since or until else ""), o["scored"]], ["Final flags (right)", o["solves"]], ["Wrong flags", o["wrong"]],
            ["Flag accuracy", "%s%%" % o["accuracy"] if o["accuracy"] is not None else "-"],
            ["Questions answered", o["answers"]], ["Wrong answers", o["wrong_answers"]], ["Hints unlocked", o["hints"]]]
    if o.get("active_users") is not None:
        rows.insert(1, ["Users active in the period", o["active_users"]])
    lgd = stats.logins(filters={"since": since, "until": until})
    lg, rt = lgd["totals"], lgd["range_totals"]
    if rt:
        rows += [["Logins", rt["login"]], ["Visits", rt["visit"]], ["Failed logins", rt["failed"]],
                 ["Registrations", rt["register"]], ["Different users who logged in or visited", rt["users"]]]
    else:
        rows += [["Online in the last 24 hours", lg["online_24h"]], ["Logins (7 days)", lg["logins_7d"]],
                 ["Failed logins (7 days)", lg["failed_7d"]], ["Registrations (30 days)", lg["registrations_30d"]]]
    return [{"title": "Summary", "headers": ["Measure", "Value"], "rows": rows, "numeric": [1],
             "note": "Flags, answers, hints, IP addresses and logins count the period only. Users, challenges and points "
                     "available are for the whole event." if since or until else "Totals for the whole event."}]


def s_rankings(since, until=None):
    rows = insights.rankings("global")
    team = insights.teams_mode()
    out = [{"title": "Rankings" + (" (teams)" if team else ""),
            "headers": ["Rank", "Name", "Country", "Institution", "Points", "Challenges", "Questions"],
            "rows": [[r["rank"], r["name"], (r.get("country") or {}).get("name", ""), r.get("institution") or "",
                      r["points"], r["solved"], r["questions"]] for r in rows], "numeric": [0, 4, 5, 6],
            "note": "Rankings are for the whole event, whatever the period." if since or until else None}]
    if team:
        p = insights.rankings("players")
        out.append({"title": "Rankings (users)", "headers": ["Rank", "User", "Team", "Country", "Points", "Challenges", "Questions"],
                    "rows": [[r["rank"], r["name"], r.get("team") or "", (r.get("country") or {}).get("name", ""),
                              r["points"], r["solved"], r["questions"]] for r in p], "numeric": [0, 4, 5, 6]})
    return out


def s_institutions(since, until=None):
    out = []
    for view, label in (("institutions", "Institutions"), ("countries", "Countries")):
        rows = insights.rankings(view)
        out.append({"title": label, "headers": ["Rank", label[:-1] if label != "Countries" else "Country", "Users",
                                                "Points", "Challenges", "Questions", "Best user"],
                    "rows": [[r["rank"], r["name"], r["players"], r["points"], r["solved"], r["questions"], r["best"] or ""]
                             for r in rows], "numeric": [0, 2, 3, 4, 5],
                    "note": "Rankings are for the whole event, whatever the period." if since or until else None})
    return out


def s_challenges(since, until=None):
    d = stats.solves(since, until)

    def dur(s):
        if s is None:
            return "N/A"
        return "%d min" % round(s / 60) if s >= 60 else "%d s" % s
    return [{"title": "Challenges", "headers": ["Challenge", "Category", "State", "Solves", "Opened", "Solve rate",
                                                "First blood", "Average time", "Median time", "Wrong flags", "Answers right/wrong"],
             "rows": [[c["name"], c["category"] or "", c["state"], c["solves"], c["opened"],
                       "%s%%" % c["solve_rate"] if c["solve_rate"] is not None else "N/A",
                       ("%s (%s)" % (c["first_blood"]["user"], c["first_blood"]["date"][:16].replace("T", " "))) if c["first_blood"] else "",
                       dur(c["avg_seconds"]), dur(c["median_seconds"]), c["wrong_flags"],
                       "%d/%d" % (c["answers_right"], c["answers_wrong"]) if c["questions"] else "N/A"] for c in d["challenges"]],
             "numeric": [3, 4, 5, 9]}]


def s_submissions(since, until=None):
    q = db.session.query(Submissions, Users.name, Challenges.name).outerjoin(Users, Users.id == Submissions.user_id) \
        .outerjoin(Challenges, Challenges.id == Submissions.challenge_id)
    if since:
        q = q.filter(Submissions.date >= since)
    if until:
        q = q.filter(Submissions.date < until)
    rows = [[_d(s.date), un or "", cn or "", s.type, (s.provided or "")[:200], s.ip or ""]
            for s, un, cn in q.order_by(Submissions.date.desc()).limit(20000).all()]
    return [{"title": "Flag submissions", "headers": ["Date (UTC)", "User", "Challenge", "Result", "Submitted", "IP"],
             "rows": rows}]


def s_answers(since, until=None):
    data = stats.question_submissions("", "", 1, per_page=100000)
    rows = [[r["date"][:16].replace("T", " "), r["user"] or "", r["team"] or "", r["challenge"], "Q%s" % (r["number"] or "?"),
             (r["provided"] or "")[:200], "correct" if r["correct"] else "incorrect", r["points"], r["ip"] or ""]
            for r in data["rows"] if (not since or r["date"] >= since.strftime("%Y-%m-%dT%H:%M:%SZ"))
            and (not until or r["date"] < until.strftime("%Y-%m-%dT%H:%M:%SZ"))]
    return [{"title": "Question answers", "headers": ["Date (UTC)", "User", "Team", "Challenge", "Question", "Answer",
                                                      "Result", "Points", "IP"], "rows": rows, "numeric": [7]}]


def s_users(since, until=None):
    last = dict(db.session.query(Tracking.user_id, db.func.max(Tracking.date)).filter(Tracking.type.is_(None))
                .group_by(Tracking.user_id).all())
    teams = dict(db.session.query(Teams.id, Teams.name).all()) if insights.teams_mode() else {}
    rows = [[u.name, u.email or "", teams.get(u.team_id, "") if teams else "", _cn(u.country), u.affiliation or "",
             _d(u.created), _d(last.get(u.id)), "yes" if u.verified else "no",
             "banned" if u.banned else ("hidden" if u.hidden else "")]
            for u in Users.query.filter(Users.type != "admin").order_by(Users.name).all()]
    return [{"title": "Users", "headers": ["Name", "Email", "Team", "Country", "Institution", "Registered (UTC)",
                                           "Last seen (UTC)", "Verified", "Status"], "rows": rows}]


def s_geolocation(since, until=None):
    g = stats.geography(since, until)
    return [{"title": "Countries", "headers": ["Country", "Users (by IP)", "Users (profile)", "IP addresses", "Logins", "Failed logins"],
             "rows": [[c["name"] or c["code"], c["ip_players"], c["profile_players"], c["ips"], c["logins"], c["failed"]]
                      for c in g["countries"]], "numeric": [1, 2, 3, 4, 5]},
            {"title": "Cities", "headers": ["City", "Country", "Users", "IP addresses", "Logins"],
             "rows": [[c["city"], c["country_name"] or c["country"], c["players"], c["ips"], c["logins"]] for c in g["cities"]],
             "numeric": [2, 3, 4]},
            {"title": "Profile country differs from where they connect", "headers": ["User", "Profile", "Seen from"],
             "rows": [[m["name"], m["profile_name"] or m["profile"], ", ".join(_cn(c) for c in m["seen"])] for m in g["mismatch"]]}]


def s_ips(since, until=None):
    d = stats.ips(since=since, until=until)
    return [{"title": "IP addresses", "headers": ["IP address", "Location", "Accounts", "Logins", "Failed", "First seen", "Last seen"],
             "rows": [[r["ip"], "private network" if r["private"] else ", ".join(x for x in (r["city"], r["country_name"]) if x),
                       ", ".join(a["name"] for a in r["accounts"]), r["logins"], r["failed"],
                       (r["first"] or "")[:16].replace("T", " "), (r["last"] or "")[:16].replace("T", " ")] for r in d["rows"]],
             "numeric": [3, 4]},
            {"title": "Users sharing a public address", "headers": ["User", "Addresses", "Shares with"],
             "rows": [[p["name"], ", ".join(p["ips"]), ", ".join(x["name"] for x in p["shared_with"])]
                      for p in d["players"] if p["shared_with"]]}]


def s_logins(since, until=None):
    q = AtlasLogin.query
    if since:
        q = q.filter(AtlasLogin.date >= since)
    if until:
        q = q.filter(AtlasLogin.date < until)
    rows = [[_d(r.date), r.kind, r.name or "", r.ip or "", ", ".join(x for x in (r.city, _cn(r.country)) if x),
             (r.user_agent or "")[:90]] for r in q.order_by(AtlasLogin.date.desc()).limit(20000).all()]
    failed = [r for r in rows if r[1] == "failed"]
    return [{"title": "Logins, visits and registrations", "headers": ["Date (UTC)", "What", "User", "IP", "Location", "Browser"],
             "rows": [r for r in rows if r[1] != "failed"]},
            {"title": "Failed logins", "headers": ["Date (UTC)", "What", "Name tried", "IP", "Location", "Browser"], "rows": failed}]


def s_machines(since, until=None):
    q = db.session.query(ProxmoxInstance, Users.name, Challenges.name).outerjoin(Users, Users.id == ProxmoxInstance.user_id) \
        .outerjoin(Challenges, Challenges.id == ProxmoxInstance.challenge_id)
    if since:
        q = q.filter(ProxmoxInstance.created_at >= since)
    if until:
        q = q.filter(ProxmoxInstance.created_at < until)
    from .insights import machine_seconds
    now = utcnow()
    rows = [[_d(i.created_at), un or "", cn or "", i.status, i.ip or "", _d(i.ended_at),
             round(machine_seconds(i, now) / 60), i.renewals or 0]
            for i, un, cn in q.order_by(ProxmoxInstance.created_at.desc()).limit(20000).all()]
    return [{"title": "Lab machines", "headers": ["Started (UTC)", "User", "Challenge", "Status", "Address", "Ended (UTC)",
                                                  "Minutes up", "Extensions"], "rows": rows, "numeric": [6, 7]}]


def s_events(since, until=None):
    q = ProxmoxEvent.query
    if since:
        q = q.filter(ProxmoxEvent.created_at >= since)
    if until:
        q = q.filter(ProxmoxEvent.created_at < until)
    rows = [[_d(e.created_at), e.level, e.action, e.message, e.user_name or "", e.challenge_name or "",
             ("user" if e.actor_kind == "student" else e.actor_kind or "") + (": " + e.actor_name if e.actor_name else ""), e.actor_ip or ""]
            for e in q.order_by(ProxmoxEvent.created_at.desc()).limit(20000).all()]
    return [{"title": "ATLAS event log", "headers": ["Date (UTC)", "Level", "Action", "What happened", "User", "Challenge",
                                                     "Triggered by", "IP"], "rows": rows}]


SECTIONS = [
    ("summary", "Summary (totals)", s_summary),
    ("rankings", "Rankings", s_rankings),
    ("institutions", "Institutions and countries", s_institutions),
    ("challenges", "Challenges: solves, solve rate, first blood, times", s_challenges),
    ("submissions", "Flag submissions (right and wrong)", s_submissions),
    ("answers", "Question answers", s_answers),
    ("users", "Users", s_users),
    ("geolocation", "Geolocation (countries, cities)", s_geolocation),
    ("ips", "IP addresses", s_ips),
    ("logins", "Logins and failed logins", s_logins),
    ("machines", "Lab machines", s_machines),
    ("events", "ATLAS event log", s_events),
]
SECTION_KEYS = [k for k, _, _ in SECTIONS]
TIMED = {"submissions", "answers", "logins", "machines", "events"}


# --------------------------------------------------------------------------
# Building files
# --------------------------------------------------------------------------
def build_tables(section_keys, period, since=None, until=None):
    if since is None and until is None:
        since = _since(period)
    tables = []
    for key, label, fn in SECTIONS:
        if key in section_keys:
            for t in (fn(since, until) if key in TIMED else fn(None, None)):
                t.setdefault("section", label)
                tables.append(t)
    return tables


def _slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()[:60] or "report"


def to_csv(table):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(table["headers"])
    for r in table["rows"]:
        w.writerow([("'" + str(v)) if str(v)[:1] in ("=", "+", "-", "@", "\t", "\r") and not isinstance(v, (int, float)) else v
                    for v in r])
    return buf.getvalue().encode("utf-8-sig")


def _period_text(period, since=None, until=None):
    if since or until:
        return "%s to %s" % (since.strftime("%Y-%m-%d") if since else "the start",
                             (until - timedelta(days=1)).strftime("%Y-%m-%d") if until else "now")
    return PERIODS.get(period, PERIODS["7d"])[0]


def to_pdf(name, tables, period, since=None, until=None):
    from CTFd.utils import get_config
    from .pdf import Report
    ctf = (get_config("ctf_name") or "CTF").replace("CTFd", "CTF")
    rep = Report("%s: %s" % (ctf, name), "Generated %s UTC. Period for dated results: %s." % (
        utcnow().strftime("%Y-%m-%d %H:%M"), _period_text(period, since, until)))
    for t in tables:
        rep.heading(t["title"])
        if t.get("note"):
            rep.paragraph(t["note"])
        rows = t["rows"]
        if len(rows) > 3000:
            rep.paragraph("Showing the first 3000 of %d rows. The CSV export has all of them." % len(rows))
            rows = rows[:3000]
        rep.table(t["headers"], rows, numeric=t.get("numeric"))
    return rep.output()


def build_file(name, section_keys, period, formats, since=None, until=None):
    """Returns (filename, mime, bytes). since/until (datetimes) override the period."""
    tables = build_tables(section_keys, period, since, until)
    stamp = utcnow().strftime("%Y%m%d-%H%M")
    base = "%s-%s" % (_slug(name), stamp)
    files = []
    if "pdf" in formats:
        files.append((base + ".pdf", to_pdf(name, tables, period, since, until)))
    if "csv" in formats:
        for t in tables:
            files.append(("%s-%s.csv" % (base, _slug(t["title"])), to_csv(t)))
    if len(files) == 1:
        fn, data = files[0]
        return fn, "application/pdf" if fn.endswith(".pdf") else "text/csv", data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for fn, data in files:
            z.writestr(fn, data)
    return base + ".zip", "application/zip", buf.getvalue()


# --------------------------------------------------------------------------
# Delivery
# --------------------------------------------------------------------------
def send_discord(channel, title, filename, mime, data):
    import requests
    from . import notify
    url = notify.url_for_channel(channel)
    if not url:
        return False, "no %s webhook is set" % channel
    payload = notify._payload({"title": title, "description": "Report attached: %s (%d KB)." % (filename, len(data) // 1024),
                               "color": notify.COLORS["info"]})
    if len(data) > 9 * 1024 * 1024:
        payload["embeds"][0]["description"] = "The report is too large for Discord (%d MB); download it in Admin > Statistics > Reports." % (len(data) // (1024 * 1024))
        files = None
    else:
        files = {"files[0]": (filename, data, mime)}
    try:
        r = requests.post(url, data={"payload_json": json.dumps(payload)}, files=files, timeout=30)
    except Exception as exc:  # noqa: BLE001
        return False, "Discord could not be reached (%s)" % type(exc).__name__
    if r.status_code in (200, 204):
        return True, None
    return False, "Discord answered HTTP %d" % r.status_code


def send_email(addresses, subject, text, filename, mime, data):
    from email.message import EmailMessage
    from email.utils import formataddr
    from CTFd.utils import get_app_config, get_config
    from CTFd.utils.email.providers.smtp import get_smtp
    custom = bool(get_config("mail_server"))
    src = (lambda k: get_config(k.lower())) if custom else (lambda k: get_app_config(k))
    host = src("MAIL_SERVER")
    if not host:
        return False, "email is not set up (Admin > Config > Email)"
    conf = {"host": host, "port": int(src("MAIL_PORT") or 25)}
    for k, name in (("username", "MAIL_USERNAME"), ("password", "MAIL_PASSWORD"), ("TLS", "MAIL_TLS"),
                    ("SSL", "MAIL_SSL"), ("auth", "MAIL_USEAUTH")):
        v = src(name)
        if v:
            conf[k] = v
    sender = get_config("mailfrom_addr") or get_app_config("MAILFROM_ADDR")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((get_config("ctf_name") or "CTF", sender))
    msg["To"] = ", ".join(addresses)
    msg.set_content(text)
    maintype, subtype = mime.split("/", 1)
    msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    try:
        smtp = get_smtp(**conf)
        smtp.send_message(msg)
        smtp.quit()
        return True, None
    except Exception as exc:  # noqa: BLE001
        return False, "email failed: %s" % exc


def run(report, trigger="manual"):
    """Build a saved report, keep the file, and send it where the report says. Returns the run row."""
    from CTFd.utils import get_config
    keys = [k for k in json.loads(report.sections or "[]") if k in SECTION_KEYS]
    formats = [f for f in (report.formats or "pdf").split(",") if f in FORMATS] or ["pdf"]
    started = time.time()
    try:
        filename, mime, data = build_file(report.name, keys, report.period, formats)
    except Exception as exc:  # noqa: BLE001
        log.exception("report %s failed", report.id)
        status = "failed to build: %s" % exc
        report.last_run_at, report.last_status = utcnow(), status[:300]
        db.session.commit()
        return None
    notes = ["built %s (%d KB) in %.1f s" % (filename, len(data) // 1024, time.time() - started)]
    title = "%s report: %s" % ((get_config("ctf_name") or "CTF").replace("CTFd", "CTF"), report.name)
    if report.discord_channel:
        ok, err = send_discord(report.discord_channel, title, filename, mime, data)
        notes.append("sent to Discord (%s)" % report.discord_channel if ok else "Discord: %s" % err)
    emails = [e.strip() for e in (report.emails or "").split(",") if e.strip()]
    if emails:
        ok, err = send_email(emails, title, "The %s report is attached (%s, period: %s).\n\nPowered by ShefLabs CTF" % (
            report.name, filename, PERIODS.get(report.period, PERIODS["7d"])[0]), filename, mime, data)
        notes.append("emailed to %d address(es)" % len(emails) if ok else err)
    status = "; ".join(notes)
    row = AtlasReportRun(report_id=report.id, name=report.name, trigger=trigger, status=status[:300], filename=filename,
                         mime=mime, size=len(data), data=data if len(data) <= MAX_FILE else None)
    db.session.add(row)
    report.last_run_at, report.last_status = utcnow(), status[:300]
    db.session.commit()
    old = AtlasReportRun.query.filter_by(report_id=report.id).order_by(AtlasReportRun.created_at.desc()).offset(KEEP_RUNS).all()
    for o in old:
        db.session.delete(o)
    db.session.commit()
    from . import events
    events.record("report_run", "Report '%s' run (%s): %s" % (report.name, trigger, status[:200]))
    return row


# --------------------------------------------------------------------------
# Schedule
# --------------------------------------------------------------------------
def last_due(report, now=None):
    """The most recent scheduled time at or before now (UTC), or None for manual reports."""
    now = now or utcnow()
    if report.schedule == "daily":
        t = now.replace(hour=report.hour, minute=0, second=0, microsecond=0)
        return t if t <= now else t - timedelta(days=1)
    if report.schedule == "weekly":
        t = (now - timedelta(days=(now.weekday() - report.weekday) % 7)).replace(hour=report.hour, minute=0, second=0, microsecond=0)
        return t if t <= now else t - timedelta(days=7)
    if report.schedule == "monthly":
        t = now.replace(day=report.monthday, hour=report.hour, minute=0, second=0, microsecond=0)
        if t > now:
            prev = (now.replace(day=1) - timedelta(days=1))
            t = prev.replace(day=report.monthday, hour=report.hour, minute=0, second=0, microsecond=0)
        return t
    return None


def next_due(report, now=None):
    now = now or utcnow()
    last = last_due(report, now)
    if last is None:
        return None
    if report.schedule == "daily":
        return last + timedelta(days=1)
    if report.schedule == "weekly":
        return last + timedelta(days=7)
    month = (last.month % 12) + 1
    return last.replace(year=last.year + (1 if month == 1 else 0), month=month)


def tick(now=None):
    """Run every report whose scheduled time has passed since its last run. One worker per occurrence."""
    from .notify import _claim
    now = now or utcnow()
    ran = []
    for r in AtlasReport.query.filter(AtlasReport.enabled.is_(True), AtlasReport.schedule != "manual").all():
        due = last_due(r, now)
        if due is None or due < (r.created_at or now) or (r.last_run_at and r.last_run_at >= due):
            continue
        if not _claim("report:%d:%s" % (r.id, due.strftime("%Y%m%d%H"))):
            continue
        run(r, "schedule")
        ran.append(r.id)
    return ran


_started = False


def start_thread(app):
    global _started
    from .config import settings
    if _started or not settings.reaper_enabled:
        return
    _started = True

    def loop():
        while True:
            time.sleep(60)
            try:
                with app.app_context():
                    tick()
                    db.session.remove()
            except Exception as exc:  # noqa: BLE001
                log.warning("scheduled reports pass failed: %s", exc)

    threading.Thread(target=loop, name="atlas-reports", daemon=True).start()


def clean(data):
    """Validate a report form. Returns (values, errors)."""
    errors, v = {}, {}
    v["name"] = str(data.get("name") or "").strip()[:120]
    if not v["name"]:
        errors["name"] = "give the report a name"
    keys = [k for k in (data.get("sections") or []) if k in SECTION_KEYS]
    if not keys:
        errors["sections"] = "choose at least one kind of result"
    v["sections"] = json.dumps(keys)
    v["period"] = data.get("period") if data.get("period") in PERIODS else "7d"
    fmts = [f for f in (data.get("formats") or []) if f in FORMATS]
    if not fmts:
        errors["formats"] = "choose PDF, CSV or both"
    v["formats"] = ",".join(fmts)
    v["schedule"] = data.get("schedule") if data.get("schedule") in SCHEDULES else "manual"
    try:
        v["hour"] = min(23, max(0, int(data.get("hour", 8))))
        v["weekday"] = min(6, max(0, int(data.get("weekday", 0))))
        v["monthday"] = min(28, max(1, int(data.get("monthday", 1))))
    except (TypeError, ValueError):
        errors["hour"] = "hour, weekday and day must be numbers"
    v["discord_channel"] = data.get("discord_channel") if data.get("discord_channel") in DISCORD_CHANNELS else ""
    emails = [e.strip() for e in re.split(r"[,;\s]+", str(data.get("emails") or "")) if e.strip()]
    bad = [e for e in emails if not EMAIL_RE.match(e)]
    if bad:
        errors["emails"] = "not an email address: %s" % ", ".join(bad[:3])
    if len(emails) > 20:
        errors["emails"] = "at most 20 addresses"
    v["emails"] = ", ".join(emails)
    v["enabled"] = bool(data.get("enabled", True))
    return v, errors


def as_dict(r):
    return {"id": r.id, "name": r.name, "sections": json.loads(r.sections or "[]"), "period": r.period,
            "formats": (r.formats or "").split(","), "schedule": r.schedule, "hour": r.hour, "weekday": r.weekday,
            "monthday": r.monthday, "discord_channel": r.discord_channel or "", "emails": r.emails or "",
            "enabled": bool(r.enabled), "last_run_at": stats._iso(r.last_run_at), "last_status": r.last_status,
            "next_run_at": stats._iso(next_due(r)) if r.enabled else None}


def run_dict(x):
    return {"id": x.id, "report_id": x.report_id, "name": x.name, "created_at": stats._iso(x.created_at),
            "trigger": x.trigger, "status": x.status, "filename": x.filename, "size": x.size, "stored": x.data is not None}
