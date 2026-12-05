from datetime import datetime, timezone

from CTFd.models import Challenges, db

ACTIVE_STATUSES = ("provisioning", "running", "stopping")
# "attention": CTF refused to delete because the hypervisor no longer matches what it created.
NEEDS_ADMIN_STATUSES = ("attention",)


def utcnow():
    # Stored naive-UTC (SQLite/MariaDB friendly); always serialise with a "Z".
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ProxmoxChallenge(Challenges):
    __tablename__ = "atlas_challenge"
    __mapper_args__ = {"polymorphic_identity": "atlas"}
    id = db.Column(
        db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"),
        primary_key=True)

    # Which Hypervisor template to clone for each user
    guest_type = db.Column(db.String(8), default="qemu")   # qemu | lxc
    template_node = db.Column(db.String(64))
    template_vmid = db.Column(db.Integer)
    template_name = db.Column(db.String(128))

    # What the user connects to
    service_port = db.Column(db.Integer, default=22)
    service_label = db.Column(db.String(64), default="SSH")
    # Optional web address shown to users, e.g. scheme "http" + path "/DVWA"
    # gives http://<ip>/DVWA. Empty scheme = show ip:port only.
    service_scheme = db.Column(db.String(8), default="")
    service_path = db.Column(db.String(255), default="")
    connection_hint = db.Column(db.Text)  # e.g. "ssh student@<ip>, password: ..."
    os_label = db.Column(db.String(64), default="")   # first system type (kept for older code and exports)
    # What the user is up against, comma separated: "Ubuntu 22.04, Web application, SIEM (Wazuh)"
    platform = db.Column(db.String(255), default="")
    # Release date shown on the challenge, "YYYY-MM-DD" ("" = not shown)
    release_date = db.Column(db.String(10), default="")

    ttl_minutes = db.Column(db.Integer, default=120)
    max_renewals = db.Column(db.Integer, default=2)

    def __init__(self, *args, **kwargs):
        super().__init__(**kwargs)


class ProxmoxInstance(db.Model):
    __tablename__ = "atlas_instances"

    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, nullable=False, index=True)  # user or team id
    user_id = db.Column(db.Integer, nullable=False)
    challenge_id = db.Column(
        db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"),
        nullable=False, index=True)

    guest_type = db.Column(db.String(8), nullable=False)
    node = db.Column(db.String(64))
    vmid = db.Column(db.Integer, index=True)
    name = db.Column(db.String(128))
    ip = db.Column(db.String(64))
    # Random ID written into the guest's Hypervisor description at clone time
    # ("ctfd-instance: <marker>"). A guest is only ever deleted if it still carries it.
    marker = db.Column(db.String(64), index=True)

    # provisioning | running | stopping | stopped | failed
    status = db.Column(db.String(16), nullable=False, default="provisioning")
    error = db.Column(db.Text)

    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)
    expires_at = db.Column(db.DateTime)
    running_at = db.Column(db.DateTime)   # when it first became reachable
    ended_at = db.Column(db.DateTime)     # when CTF stopped tracking it (stopped, expired, failed, ...)
    renewals = db.Column(db.Integer, default=0)
    # Set when the machine ends by the user's Stop or by running out of time: the same
    # account cannot start this challenge's machine again before then. An admin can clear it.
    cooldown_until = db.Column(db.DateTime, nullable=True)

    # "<account>:<challenge>" while active, NULL afterwards. The unique index
    # makes "one live instance per account per challenge" a database guarantee.
    active_key = db.Column(db.String(64), unique=True, nullable=True)

    challenge = db.relationship("Challenges", foreign_keys=[challenge_id])

    @property
    def is_active(self):
        return self.status in ACTIVE_STATUSES


class ProxmoxEvent(db.Model):
    """Troubleshooting log. See events.py."""
    __tablename__ = "atlas_events"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=utcnow, index=True)
    level = db.Column(db.String(8), nullable=False, default="info", index=True)   # info | warning | error
    action = db.Column(db.String(32), nullable=False, index=True)
    message = db.Column(db.String(300), nullable=False)
    detail = db.Column(db.Text)

    # who triggered it
    actor_kind = db.Column(db.String(10))      # user | admin | system | anonymous
    actor_id = db.Column(db.Integer)
    actor_name = db.Column(db.String(128))
    actor_ip = db.Column(db.String(46))

    # what it is about (names copied so the log survives deletions)
    user_id = db.Column(db.Integer, index=True)
    user_name = db.Column(db.String(128))
    account_id = db.Column(db.Integer)
    team_name = db.Column(db.String(128))
    challenge_id = db.Column(db.Integer, index=True)
    challenge_name = db.Column(db.String(80))
    instance_id = db.Column(db.Integer, index=True)
    vmid = db.Column(db.Integer)
    node = db.Column(db.String(64))


class AtlasQuestion(db.Model):
    """One question inside an ATLAS challenge.

    kind:    "choice" (pick one), "multi" (tick all that apply) or "text" (type an answer/flag)
    options: JSON list of option texts (choice / multi)
    answer:  JSON. choice: index of the right option; multi: list of right indices;
             text: list of accepted answers. Never sent to users.
    """
    __tablename__ = "atlas_questions"

    id = db.Column(db.Integer, primary_key=True)
    challenge_id = db.Column(db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=0)
    kind = db.Column(db.String(10), nullable=False, default="text")
    prompt = db.Column(db.Text, nullable=False)
    options = db.Column(db.Text)
    answer = db.Column(db.Text, nullable=False)
    case_sensitive = db.Column(db.Boolean, nullable=False, default=False)
    points = db.Column(db.Integer, nullable=False, default=0)


class AtlasAnswer(db.Model):
    """Every answer a user submits to a question (right or wrong)."""
    __tablename__ = "atlas_answers"

    id = db.Column(db.Integer, primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey("atlas_questions.id", ondelete="CASCADE"),
                            nullable=False, index=True)
    challenge_id = db.Column(db.Integer, nullable=False, index=True)
    account_id = db.Column(db.Integer, nullable=False, index=True)   # user or team id
    user_id = db.Column(db.Integer, nullable=False)
    correct = db.Column(db.Boolean, nullable=False, default=False)
    provided = db.Column(db.String(400))
    ip = db.Column(db.String(46))
    date = db.Column(db.DateTime, default=utcnow)
    award_id = db.Column(db.Integer)                                 # the CTF award for the points
    # "<question>:<account>" on the one correct answer that earned the points, NULL otherwise.
    # Unique, so the points can never be given twice, even for simultaneous submissions.
    solved_key = db.Column(db.String(64), unique=True, nullable=True)


class AtlasHintLink(db.Model):
    """Shows a CTF hint inside one question instead of in the challenge header."""
    __tablename__ = "atlas_hint_links"
    hint_id = db.Column(db.Integer, db.ForeignKey("hints.id", ondelete="CASCADE"), primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey("atlas_questions.id", ondelete="CASCADE"),
                            nullable=False, index=True)


class AtlasArt(db.Model):
    """A small picture shown next to the challenge name (PNG, JPEG, GIF or WebP)."""
    __tablename__ = "atlas_art"
    challenge_id = db.Column(db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"), primary_key=True)
    mime = db.Column(db.String(32), nullable=False)
    data = db.Column(db.LargeBinary(length=2 ** 24), nullable=False)   # MEDIUMBLOB on MariaDB
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class AtlasKV(db.Model):
    """Small shared state between workers (e.g. which leaderboard post slot was already sent).

    Inserting a key that exists fails, so only one worker can claim it.
    """
    __tablename__ = "atlas_kv"
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(255))
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class AtlasLogin(db.Model):
    """Every login, failed login and registration, with the IP address and where it geolocates."""
    __tablename__ = "atlas_logins"
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(16), nullable=False, index=True)       # login | failed | register
    user_id = db.Column(db.Integer, index=True)                        # NULL for a failed login of an unknown name
    name = db.Column(db.String(128))                                   # the name used (copied, kept if the user goes)
    ip = db.Column(db.String(46), index=True)
    country = db.Column(db.String(2))
    city = db.Column(db.String(128))
    user_agent = db.Column(db.String(256))
    date = db.Column(db.DateTime, default=utcnow, index=True)


class AtlasReport(db.Model):
    """A saved report: which results to include, in which formats, when to run it and where to send it."""
    __tablename__ = "atlas_reports"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    sections = db.Column(db.Text, nullable=False, default="[]")      # JSON list of section keys
    period = db.Column(db.String(8), nullable=False, default="7d")    # 1d | 7d | 30d | all
    formats = db.Column(db.String(16), nullable=False, default="pdf")  # "pdf", "csv" or "pdf,csv"
    schedule = db.Column(db.String(8), nullable=False, default="manual")  # manual | daily | weekly | monthly
    hour = db.Column(db.Integer, nullable=False, default=8)           # UTC
    weekday = db.Column(db.Integer, nullable=False, default=0)        # 0 = Monday
    monthday = db.Column(db.Integer, nullable=False, default=1)       # 1-28
    discord_channel = db.Column(db.String(16), default="")            # "" | leaderboard | activity | security
    emails = db.Column(db.Text, default="")                           # comma separated
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    last_run_at = db.Column(db.DateTime)
    last_status = db.Column(db.String(300))


class AtlasReportRun(db.Model):
    """One generated report file (kept for download; the oldest are removed)."""
    __tablename__ = "atlas_report_runs"
    id = db.Column(db.Integer, primary_key=True)
    report_id = db.Column(db.Integer, index=True)                     # NULL for a one-off download
    name = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, default=utcnow, index=True)
    trigger = db.Column(db.String(16))                                # manual | schedule | download
    status = db.Column(db.String(300))
    filename = db.Column(db.String(160))
    mime = db.Column(db.String(64))
    size = db.Column(db.Integer)
    data = db.Column(db.LargeBinary(length=2 ** 24))


class AtlasWriteup(db.Model):
    """A walkthrough of a challenge, by a user who solved it or an official one by an admin."""
    __tablename__ = "atlas_writeups"
    id = db.Column(db.Integer, primary_key=True)
    challenge_id = db.Column(db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, index=True)
    author_name = db.Column(db.String(128))                   # copied, so it reads correctly if the user goes
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)                 # Markdown
    link = db.Column(db.String(500))                          # optional link to a blog post / video
    official = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(10), nullable=False, default="pending", index=True)   # pending | approved | rejected
    note = db.Column(db.String(500))                          # admin's note when rejecting
    cost = db.Column(db.Integer)                              # points to read it before solving; None = challenge default
    reviewed_by = db.Column(db.String(128))
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class AtlasWriteupUnlock(db.Model):
    """A user (or their team) paid to read a writeup before solving the challenge. The points are a negative award."""
    __tablename__ = "atlas_writeup_unlocks"
    __table_args__ = (db.UniqueConstraint("writeup_id", "account_id", name="uq_atlas_writeup_unlock"),)
    id = db.Column(db.Integer, primary_key=True)
    writeup_id = db.Column(db.Integer, db.ForeignKey("atlas_writeups.id", ondelete="CASCADE"), nullable=False, index=True)
    challenge_id = db.Column(db.Integer, nullable=False, index=True)
    account_id = db.Column(db.Integer, nullable=False, index=True)     # user or team id
    user_id = db.Column(db.Integer, nullable=False)
    cost = db.Column(db.Integer, nullable=False, default=0)
    award_id = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=utcnow)


class AtlasFavorite(db.Model):
    """A challenge a user marked with the heart, listed on their profile."""
    __tablename__ = "atlas_favorites"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    challenge_id = db.Column(db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"), primary_key=True)
    created_at = db.Column(db.DateTime, default=utcnow)
