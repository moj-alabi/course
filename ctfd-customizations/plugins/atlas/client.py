"""
Thin Hypervisor API client (QEMU VMs and LXC containers) plus an in-memory mock.

Only the calls this plugin needs are implemented. All requests use an API token
(`Authorization: PVEAPIToken=USER@REALM!TOKENID=SECRET`), never a password.
"""
import ipaddress
import random
import threading
import time

import requests

from .config import settings

GUEST_TYPES = ("qemu", "lxc")


class ProxmoxError(Exception):
    pass


def pick_ipv4(addresses, allowlist=None):
    """Choose the address students should use from a list of IP strings."""
    nets = []
    for cidr in allowlist or []:
        try:
            nets.append(ipaddress.ip_network(cidr, strict=False))
        except ValueError:
            continue
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(raw.split("/")[0])
        except ValueError:
            continue
        if ip.version != 4 or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            continue
        if nets and not any(ip in n for n in nets):
            continue
        return str(ip)
    return None


class ProxmoxClient:
    def __init__(self, base_url, token_id, token_secret, verify_tls=True,
                 ca_bundle=None, timeout=20):
        self.base = base_url.rstrip("/") + "/api2/json"
        self.session = requests.Session()
        self.session.headers["Authorization"] = "PVEAPIToken=%s=%s" % (
            token_id, token_secret)
        self.verify = ca_bundle or verify_tls
        self.timeout = timeout

    # -- plumbing ----------------------------------------------------------
    def _req(self, method, path, **kwargs):
        try:
            resp = self.session.request(
                method, self.base + path, timeout=self.timeout,
                verify=self.verify, **kwargs)
        except requests.RequestException as exc:
            raise ProxmoxError("Cannot reach the hypervisor: %s" % exc.__class__.__name__)
        if not resp.ok:
            # Hypervisor puts the reason in the HTTP status line / body.
            raise ProxmoxError("Hypervisor %s %s failed: %s %s" % (
                method, path, resp.status_code, resp.text[:200]))
        return resp.json().get("data")

    # -- discovery ---------------------------------------------------------
    def list_guests(self):
        """Every QEMU/LXC guest in the cluster (templates included)."""
        rows = self._req("GET", "/cluster/resources", params={"type": "vm"}) or []
        return [
            {
                "type": r.get("type"),
                "node": r.get("node"),
                "vmid": int(r.get("vmid")),
                "name": r.get("name") or "",
                "template": int(r.get("template") or 0),
                "status": r.get("status"),
                "pool": r.get("pool"),
            }
            for r in rows if r.get("type") in GUEST_TYPES
        ]

    def list_templates(self):
        return sorted(
            (g for g in self.list_guests() if g["template"]),
            key=lambda g: (g["type"], g["name"], g["vmid"]))

    def get_guest(self, vmid):
        for g in self.list_guests():
            if g["vmid"] == int(vmid):
                return g
        return None

    def next_id(self):
        return int(self._req("GET", "/cluster/nextid"))

    def get_guest_config(self, guest_type, node, vmid):
        return self._req("GET", "/nodes/%s/%s/%s/config" % (node, guest_type, vmid)) or {}

    def version(self):
        data = self._req("GET", "/version") or {}
        return data.get("version") or "unknown"

    def list_pools(self):
        """Pool names the token can see (needs Pool.Audit on them)."""
        rows = self._req("GET", "/pools") or []
        return sorted(r.get("poolid") for r in rows if r.get("poolid"))

    # -- lifecycle ---------------------------------------------------------
    def clone(self, guest_type, node, template_vmid, new_vmid, name, pool,
              full=False, storage=None, description=""):
        params = {"newid": new_vmid, "pool": pool, "full": 1 if full else 0,
                  "description": description}
        params["hostname" if guest_type == "lxc" else "name"] = name
        if full and storage:
            params["storage"] = storage
        return self._req(
            "POST", "/nodes/%s/%s/%s/clone" % (node, guest_type, template_vmid),
            data=params)

    def start(self, guest_type, node, vmid):
        return self._req("POST", "/nodes/%s/%s/%s/status/start" % (
            node, guest_type, vmid))

    def stop(self, guest_type, node, vmid):
        return self._req("POST", "/nodes/%s/%s/%s/status/stop" % (
            node, guest_type, vmid))

    def delete(self, guest_type, node, vmid):
        params = {"purge": 1}
        if guest_type == "qemu":
            params["destroy-unreferenced-disks"] = 1
        return self._req("DELETE", "/nodes/%s/%s/%s" % (node, guest_type, vmid),
                         params=params)

    def status(self, guest_type, node, vmid):
        data = self._req("GET", "/nodes/%s/%s/%s/status/current" % (
            node, guest_type, vmid))
        return (data or {}).get("status")

    def wait_task(self, node, upid, timeout=300, interval=2):
        deadline = time.time() + timeout
        while time.time() < deadline:
            data = self._req("GET", "/nodes/%s/tasks/%s/status" % (node, upid)) or {}
            if data.get("status") == "stopped":
                if data.get("exitstatus") != "OK":
                    raise ProxmoxError("Hypervisor task failed: %s" % data.get("exitstatus"))
                return
            time.sleep(interval)
        raise ProxmoxError("Timed out waiting for a hypervisor task")

    def get_ips(self, guest_type, node, vmid):
        """IPv4 addresses reported by the guest (empty list until it is up)."""
        try:
            if guest_type == "lxc":
                rows = self._req("GET", "/nodes/%s/lxc/%s/interfaces" % (node, vmid)) or []
                return [r["inet"] for r in rows if r.get("inet")]
            data = self._req(
                "GET", "/nodes/%s/qemu/%s/agent/network-get-interfaces" % (node, vmid))
            out = []
            for iface in (data or {}).get("result", []):
                for a in iface.get("ip-addresses", []):
                    if a.get("ip-address-type") == "ipv4":
                        out.append(a["ip-address"])
            return out
        except ProxmoxError:
            # The guest agent / interfaces endpoint errors until the guest is up.
            return []


class MockClient:
    """In-memory stand-in so the whole flow can be tested without Hypervisor."""

    _lock = threading.Lock()

    def __init__(self, delay=0.0):
        self.delay = delay
        self.fail_on = set()          # e.g. {"clone"} to simulate a failure
        self.no_ip = False
        self.calls = []
        self._guests = {
            9001: {"type": "qemu", "node": "pve1", "vmid": 9001,
                   "name": "ubuntu-web-template", "template": 1,
                   "status": "stopped", "pool": None},
            9002: {"type": "lxc", "node": "pve1", "vmid": 9002,
                   "name": "debian-lxc-template", "template": 1,
                   "status": "stopped", "pool": None},
            100: {"type": "qemu", "node": "pve1", "vmid": 100,
                  "name": "someone-elses-vm", "template": 0,
                  "status": "running", "pool": "production"},
        }

    def _do(self, op):
        self.calls.append(op)
        if self.delay:
            time.sleep(self.delay)
        if op in self.fail_on:
            raise ProxmoxError("mock failure in %s" % op)

    def list_guests(self):
        # like /cluster/resources: no description in the listing
        with self._lock:
            return [{k: v for k, v in g.items() if k != "description"} for g in self._guests.values()]

    def list_templates(self):
        return sorted((g for g in self.list_guests() if g["template"]),
                      key=lambda g: (g["type"], g["name"], g["vmid"]))

    def get_guest(self, vmid):
        g = self._guests.get(int(vmid))
        return {k: v for k, v in g.items() if k != "description"} if g else None

    def next_id(self):
        with self._lock:
            return max(self._guests) + 1 if self._guests else 100

    def version(self):
        return "mock-8.2"

    def get_guest_config(self, guest_type, node, vmid):
        g = self._guests.get(int(vmid))
        return {"description": g.get("description", "")} if g else {}

    def list_pools(self):
        return ["ctf-students", "lab-teaching", "production"]

    def clone(self, guest_type, node, template_vmid, new_vmid, name, pool,
              full=False, storage=None, description=""):
        self._do("clone")
        with self._lock:
            if new_vmid in self._guests:
                raise ProxmoxError("VM %s already exists" % new_vmid)
            if template_vmid not in self._guests:
                raise ProxmoxError("template %s not found" % template_vmid)
            self._guests[new_vmid] = {
                "type": guest_type, "node": node, "vmid": new_vmid, "name": name,
                "template": 0, "status": "stopped", "pool": pool, "description": description}
        return "UPID:mock:clone:%s" % new_vmid

    def start(self, guest_type, node, vmid):
        self._do("start")
        self._guests[int(vmid)]["status"] = "running"
        return "UPID:mock:start:%s" % vmid

    def stop(self, guest_type, node, vmid):
        self._do("stop")
        self._guests[int(vmid)]["status"] = "stopped"
        return "UPID:mock:stop:%s" % vmid

    def delete(self, guest_type, node, vmid):
        self._do("delete")
        with self._lock:
            self._guests.pop(int(vmid), None)
        return "UPID:mock:delete:%s" % vmid

    def status(self, guest_type, node, vmid):
        g = self._guests.get(int(vmid))
        return g["status"] if g else None

    def wait_task(self, node, upid, timeout=300, interval=2):
        return

    def get_ips(self, guest_type, node, vmid):
        if self.no_ip or self._guests.get(int(vmid), {}).get("status") != "running":
            return []
        return ["127.0.0.1/8", "10.99.0.%d" % (int(vmid) % 250 + 1)]


_mock_singleton = None
_mock_lock = threading.Lock()


def get_client():
    """Return the configured client (a fresh real client, or the shared mock)."""
    global _mock_singleton
    if settings.provider == "mock":
        with _mock_lock:
            if _mock_singleton is None:
                _mock_singleton = MockClient()
            return _mock_singleton
    problems = settings.problems()
    if problems:
        raise ProxmoxError("; ".join(problems))
    return ProxmoxClient(
        settings.url, settings.token_id, settings.token_secret,
        verify_tls=settings.verify_tls, ca_bundle=settings.ca_bundle)


def client_from(url, token_id, token_secret, verify_tls=True, ca_bundle=None):
    """Client for explicit values (used by the admin 'Test connection' button)."""
    if settings.provider == "mock":
        return get_client()
    missing = [n for n, v in (("Hypervisor URL", url), ("API token ID", token_id),
                              ("API token secret", token_secret)) if not v]
    if missing:
        raise ProxmoxError("Fill in: " + ", ".join(missing))
    return ProxmoxClient(url, token_id, token_secret, verify_tls=verify_tls,
                         ca_bundle=ca_bundle, timeout=10)


def reset_mock():
    global _mock_singleton
    with _mock_lock:
        _mock_singleton = None


def random_suffix(n=4):
    return "".join(random.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(n))
