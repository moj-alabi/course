"""
Admin > ATLAS > Updates: which versions run, which are out, and asking the server to update.

  Core CTF engine   the platform ATLAS runs on (its releases are read from GitHub)
  ATLAS and theme   this plugin and the sambisa theme (read from the customizations repository)

Updating is done by a root service on the server (ctfd-updater, installed by setup-ubuntu.sh). This module
only writes a small request file into a folder shared with it, and reads the status and log it writes back.
The service checks every request again, backs up first and rolls back if the site does not come back.
"""
import json
import os
import re
import secrets

from CTFd.cache import cache

from . import __version__ as ATLAS_VERSION, TESTED_CORE

EXCHANGE = os.environ.get("ATLAS_UPDATE_DIR", "/var/lib/atlas-update")
CORE_RELEASES_API = "https://api.github.com/repos/CTFd/CTFd/releases?per_page=20"
DEFAULT_CUSTOM_REPO = "https://github.com/moj-alabi/course.git"
CACHE_SECONDS = 6 * 3600
VERSION_RE = re.compile(r"^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$")
RUNNING = ("queued", "running")


def _vkey(v):
    return tuple(int(x) for x in v.split("."))


def core_version():
    from CTFd import __version__
    return __version__


def _read_json(name, limit=65536):
    path = os.path.join(EXCHANGE, "out", name)
    try:
        if os.path.islink(path) or os.path.getsize(path) > limit:
            return None
        with open(path) as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def agent():
    """The updater's note: present when the root service is installed on this server."""
    return _read_json("agent.json")


def status():
    st = _read_json("status.json") or {}
    if os.path.exists(os.path.join(EXCHANGE, "in", "request.json")) and st.get("state") not in RUNNING:
        st = dict(st, state="queued", message="Waiting for the updater to start (within a minute)")
    return st


def log_tail(max_bytes=48000):
    path = os.path.join(EXCHANGE, "out", "log.txt")
    try:
        if os.path.islink(path):
            return ""
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _get(url, timeout=8):
    import requests
    r = requests.get(url, timeout=timeout, headers={"Accept": "application/vnd.github+json", "User-Agent": "ATLAS-updates"})
    r.raise_for_status()
    if len(r.content) > 3 * 1024 * 1024:
        raise ValueError("response too large")
    return r


def _raw_url(repo, path):
    """https://github.com/<owner>/<repo>(.git) -> the raw file on its main branch, or None for other hosts."""
    m = re.match(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", repo or "")
    return "https://raw.githubusercontent.com/%s/%s/main/%s" % (m.group(1), m.group(2), path) if m else None


def _fetch():
    out = {"core": [], "core_error": None, "atlas": None, "atlas_error": None}
    try:
        rel = []
        for r in _get(CORE_RELEASES_API).json():
            tag = str(r.get("tag_name") or "")
            if r.get("draft") or r.get("prerelease") or not VERSION_RE.match(tag):
                continue
            rel.append({"version": tag, "name": str(r.get("name") or tag)[:120], "date": str(r.get("published_at") or "")[:20],
                        "url": str(r.get("html_url") or "")[:300], "notes": str(r.get("body") or "")[:6000]})
        rel.sort(key=lambda x: _vkey(x["version"]), reverse=True)
        out["core"] = rel
    except Exception as exc:  # noqa: BLE001
        out["core_error"] = "Could not read the core engine's releases (%s)." % exc.__class__.__name__
    repo = (agent() or {}).get("custom_repo") or DEFAULT_CUSTOM_REPO
    url = _raw_url(repo, "ctfd-customizations/plugins/atlas/__init__.py")
    if url:
        try:
            text = _get(url).text
            v = re.search(r'^__version__ = "([0-9.]+)"', text, re.M)
            t = re.search(r"^TESTED_CORE = \(([^)]*)\)", text, re.M)
            out["atlas"] = {"version": v.group(1) if v else None,
                            "tested_core": re.findall(r'"([0-9.]+)"', t.group(1)) if t else [],
                            "changelog": _raw_url(repo, "ctfd-customizations/CHANGELOG.md").replace(
                                "raw.githubusercontent.com", "github.com").replace("/main/", "/blob/main/", 1)}
        except Exception as exc:  # noqa: BLE001
            out["atlas_error"] = "Could not read the newest ATLAS version (%s)." % exc.__class__.__name__
    else:
        out["atlas_error"] = "The customizations repository is not on GitHub, so its newest version cannot be checked here."
    from .models import utcnow
    out["checked_at"] = utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    return out


def overview(force=False):
    data = None if force else cache.get("atlas_updates")
    if data is None:
        data = _fetch()
        cache.set("atlas_updates", data, timeout=CACHE_SECONDS)
    core_now, ag = core_version(), agent()
    newer = [r for r in data["core"] if VERSION_RE.match(core_now) and _vkey(r["version"]) > _vkey(core_now)]
    tested = set(TESTED_CORE) | set((data.get("atlas") or {}).get("tested_core") or [])
    for r in data["core"]:
        r["tested"] = r["version"] in tested
        r["newer"] = r in newer
    atlas_new = (data.get("atlas") or {}).get("version")
    st = status()
    return {
        "installed": {"core": core_now, "atlas": ATLAS_VERSION},
        "core_releases": data["core"][:12], "core_error": data["core_error"],
        "core_update": newer[0] if newer else None, "core_newer_count": len(newer),
        "atlas_latest": data.get("atlas"), "atlas_error": data["atlas_error"],
        "atlas_update": bool(atlas_new and VERSION_RE.match(atlas_new) and _vkey(atlas_new) > _vkey(ATLAS_VERSION)),
        "checked_at": data.get("checked_at"),
        "updater": ag, "status": st, "busy": st.get("state") in RUNNING,
    }


def request(target, version, by, confirm_untested=False):
    """Ask the server's updater to run. Returns the request id. Raises ValueError with a message to show."""
    if agent() is None or not os.path.isdir(os.path.join(EXCHANGE, "in")):
        raise ValueError("The updater is not installed on this server. Run setup-ubuntu.sh again (it installs it).")
    if target not in ("custom", "core"):
        raise ValueError("Choose what to update.")
    st = status()
    if st.get("state") in RUNNING:
        raise ValueError("An update is already running.")
    if target == "core":
        version = str(version or "")
        info = overview()
        rel = next((r for r in info["core_releases"] if r["version"] == version), None)
        if rel is None:
            raise ValueError("That is not a release of the core CTF engine.")
        if not rel["newer"]:
            raise ValueError("Version %s is not newer than the one running (%s)." % (version, info["installed"]["core"]))
        if not rel["tested"] and not confirm_untested:
            raise ValueError("Version %s has not been tested with ATLAS and the theme yet. Tick the box to update anyway." % version)
    else:
        version = ""
    rid = secrets.token_hex(8)
    folder = os.path.join(EXCHANGE, "in")
    tmp = os.path.join(folder, ".request-%s.tmp" % rid)
    with open(tmp, "w") as fh:
        json.dump({"target": target, "version": version, "id": rid, "by": re.sub(r"[^A-Za-z0-9 _.@-]", "", by or "")[:64]}, fh)
    os.replace(tmp, os.path.join(folder, "request.json"))
    return rid
