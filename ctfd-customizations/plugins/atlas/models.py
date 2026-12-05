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

    # Which Hypervisor template to clone for each student
    guest_type = db.Column(db.String(8), default="qemu")   # qemu | lxc
    template_node = db.Column(db.String(64))
    template_vmid = db.Column(db.Integer)
    template_name = db.Column(db.String(128))

    # What the student connects to
    service_port = db.Column(db.Integer, default=22)
    service_label = db.Column(db.String(64), default="SSH")
    # Optional web address shown to students, e.g. scheme "http" + path "/DVWA"
    # gives http://<ip>/DVWA. Empty scheme = show ip:port only.
    service_scheme = db.Column(db.String(8), default="")
    service_path = db.Column(db.String(255), default="")
    connection_hint = db.Column(db.Text)  # e.g. "ssh student@<ip>, password: ..."
    os_label = db.Column(db.String(64), default="")   # shown to students, e.g. "Ubuntu Linux 22.04"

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
    # Set when the machine ends by the student's Stop or by running out of time: the same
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
    actor_kind = db.Column(db.String(10))      # student | admin | system | anonymous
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
             text: list of accepted answers. Never sent to students.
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
    """Every answer a student submits to a question (right or wrong)."""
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
