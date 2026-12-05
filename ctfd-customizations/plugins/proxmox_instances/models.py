from datetime import datetime, timezone

from CTFd.models import Challenges, db

ACTIVE_STATUSES = ("provisioning", "running", "stopping")
# "attention": CTFd refused to delete because Proxmox no longer matches what it created.
NEEDS_ADMIN_STATUSES = ("attention",)


def utcnow():
    # Stored naive-UTC (SQLite/MariaDB friendly); always serialise with a "Z".
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ProxmoxChallenge(Challenges):
    __mapper_args__ = {"polymorphic_identity": "proxmox"}
    id = db.Column(
        db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"),
        primary_key=True)

    # Which Proxmox template to clone for each student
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

    ttl_minutes = db.Column(db.Integer, default=120)
    max_renewals = db.Column(db.Integer, default=3)

    def __init__(self, *args, **kwargs):
        super().__init__(**kwargs)


class ProxmoxInstance(db.Model):
    __tablename__ = "proxmox_instances"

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
    # Random ID written into the guest's Proxmox description at clone time
    # ("ctfd-instance: <marker>"). A guest is only ever deleted if it still carries it.
    marker = db.Column(db.String(64), index=True)

    # provisioning | running | stopping | stopped | failed
    status = db.Column(db.String(16), nullable=False, default="provisioning")
    error = db.Column(db.Text)

    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)
    expires_at = db.Column(db.DateTime)
    renewals = db.Column(db.Integer, default=0)

    # "<account>:<challenge>" while active, NULL afterwards. The unique index
    # makes "one live instance per account per challenge" a database guarantee.
    active_key = db.Column(db.String(64), unique=True, nullable=True)

    challenge = db.relationship("Challenges", foreign_keys=[challenge_id])

    @property
    def is_active(self):
        return self.status in ACTIVE_STATUSES


class ProxmoxEvent(db.Model):
    """Troubleshooting log. See events.py."""
    __tablename__ = "proxmox_events"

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
