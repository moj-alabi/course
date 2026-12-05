# CTFd customizations: sambisa theme + ATLAS

ATLAS = **Automated Training Lab Allocation System**: Proxmox lab machines for CTFd challenges.

This folder holds everything added on top of stock CTFd 3.8.x:

| Item | Path | What it does |
|---|---|---|
| Theme | `themes/sambisa` | The sambisa look. Template fixes are listed at the bottom. |
| Plugin | `plugins/atlas` | **ATLAS**, an "atlas" challenge type. Students press **Start** and get their own QEMU VM or LXC container, cloned from a Proxmox template you pick on the challenge. A challenge can also hold several questions (multiple choice, tick-all-that-apply, typed answer), each worth its own points. |

No Docker images are used for student machines. Everything goes through the Proxmox API.

## Quick install on a new Ubuntu server or Proxmox LXC

One command sets up CTFd 3.8.9 with Docker (gevent workers, MariaDB, Redis, nginx), installs the theme and
plugin, generates real passwords and a fixed `SECRET_KEY`, and optionally installs a Cloudflare tunnel:

```bash
curl -fsSL https://raw.githubusercontent.com/moj-alabi/course/main/ctfd-customizations/setup-ubuntu.sh -o setup-ubuntu.sh
sudo bash setup-ubuntu.sh
```

* It asks for a Cloudflare tunnel token. Press Enter to skip, for example if your tunnel runs elsewhere.
* **Proxmox LXC:** Docker inside the container needs two container options. On the Proxmox host run
  `pct set <CTID> --features nesting=1,keyctl=1` and reboot the container. The script tells you if this is missing.
* Installs to `/opt/ctfd`. Secrets are in `/etc/ctfd/secrets.env` (root only, deliberately not in the CTFd folder,
  because Flask loads any `.env` there) and data in `/opt/ctfd/.data` (back it up).
* nginx listens on `127.0.0.1:80` when the tunnel runs on this server, otherwise on `0.0.0.0:80`.
  Override with `CTFD_BIND` and `CTFD_PORT`. CTFd's port 8000 is not published.
* Put the Proxmox CA at `/etc/ctfd/ca/pve-root-ca.pem` and enter that path in Admin > ATLAS.
* Run the same two commands again later to update CTFd, the theme and the plugin. Data and secrets are kept.
* **Workers:** CTFd runs one gunicorn worker per CPU core (at least 2, at most 4), fewer if RAM is short
  (about 250 MB per worker plus about 1 GB for MariaDB, Redis and nginx). Each gevent worker serves many
  students at once; more workers let CTFd use more cores. Choose your own number with
  `sudo CTFD_WORKERS=6 bash setup-ubuntu.sh`; it is saved and reused on later runs. Several workers are
  safe: they share the database, Redis and the fixed `SECRET_KEY`, and ATLAS's background jobs claim each
  machine in the database so two workers never act on the same one.
* Sizing: 2 vCPU, 2 GB RAM and 10 GB disk is enough for a class (2 workers). For 50+ students at once,
  4 vCPU and 4 GB (4 workers).

After it finishes: complete the CTFd setup page with the default theme, then pick **sambisa** under
Admin > Config > Theme, and continue with section 3 below.

## 1. Install into a CTFd checkout

```bash
git clone https://github.com/CTFd/CTFd.git          # on the CTFd VM (or reuse your checkout)
./install.sh /path/to/CTFd                            # copies theme + plugin into CTFd/CTFd/...
```

If CTFd runs from Docker Compose (the stock `docker-compose.yml` builds from the checkout),
rebuild so the files are inside the image: `docker compose up -d --build`.

Then, in the admin panel, pick **Config > Theme > sambisa**.
Do this after the first-time setup, not during it.

## 2. Prepare Proxmox

Everything below is run on a Proxmox node as root. Replace the names to suit you.

### 2.1 Templates

* **QEMU templates:** install and enable the *QEMU guest agent* in the guest and tick
  "QEMU Guest Agent" in the VM options. The plugin reads the VM's IP from the agent.
* **LXC templates:** the container must get an IPv4 address by DHCP (or a static one baked in).
* Convert each to a template (right-click > Convert to template). Only templates show up in the picker.
* Put the student machines on an isolated network (own VLAN or SDN VNet) that your VPN can reach.
  Students must not be able to reach CTFd, the Proxmox management network, or each other.
  Use the Proxmox firewall or your switch for that. The plugin does not do network isolation.

### 2.2 Pool, role, user and API token

```bash
pveum pool add ctf-students --comment "CTFd student machines"

# Starting-point role. Check it against your Proxmox version (see 2.3).
# Proxmox VE 9: VM.GuestAgent.Audit lets CTFd read a VM's IP through the QEMU guest agent.
# Proxmox VE 8: use VM.Monitor instead (VE 9 removed it).
pveum role add CTFdStudents --privs "VM.Allocate VM.Clone VM.Audit VM.PowerMgmt VM.Config.Disk VM.Config.CPU VM.Config.Memory VM.Config.Network VM.Config.Options VM.Config.HWType VM.Config.Cloudinit Datastore.AllocateSpace Datastore.Audit Pool.Audit SDN.Use VM.GuestAgent.Audit"

pveum user add ctfd@pve --comment "CTFd service account"
pveum user token add ctfd@pve students --privsep 1     # prints the secret ONCE. Save it.

# Permissions. A privilege-separated token only gets what BOTH the token and its user have,
# so every line is given to the user and to the token.
pveum acl modify /pool/ctf-students --users ctfd@pve --tokens 'ctfd@pve!students' --roles CTFdStudents
pveum acl modify /vms/9001 --users ctfd@pve --tokens 'ctfd@pve!students' --roles PVETemplateUser   # one line per template (built-in role: view + clone)
pveum acl modify /storage/local-lvm --users ctfd@pve --tokens 'ctfd@pve!students' --roles PVEDatastoreUser
# Required: permission to put clones on the bridge the template uses. Plain Linux bridges (vmbr0, vmbr1, ...)
# are checked under the built-in 'localnetwork' zone; without this, cloning fails with
# "Permission check failed (/sdn/zones/localnetwork/vmbr1, SDN.Use)".
pveum acl modify /sdn/zones/localnetwork --users ctfd@pve --tokens 'ctfd@pve!students' --roles PVESDNUser   # all bridges
# (for an SDN VNet instead: /sdn/zones/<zone>/<vnet>)
```

The token can only touch the pool, the listed templates and the storage. It cannot reach other VMs.

In the web interface the same steps are under **Datacenter > Permissions**: Pools > Create, Roles > Create,
Users > Add (realm *Proxmox VE authentication server*), API Tokens > Add (user `ctfd@pve`, token ID `students`,
keep *Privilege Separation* ticked; the secret is shown once), then for each path above add the role twice: Permissions > Add > User Permission (`ctfd@pve`)
and Permissions > Add > API Token Permission (`ctfd@pve!students`). With privilege separation the token only
gets what both have; if "Test connection" finds no pools, the user permission is the usual missing piece.
Check with `pveum user token permissions ctfd@pve students`. The token ID to enter in CTFd is `ctfd@pve!students`.
If the token leaks, delete it: `pveum user token remove ctfd@pve students`.

### 2.3 Check it works before a class

Proxmox privilege names differ a little between versions, and I could only test the plugin against a
built-in mock, not a real Proxmox. So test once, by hand:

1. Fill in Admin > ATLAS (section 3) and press **Test connection and load pools**.
2. Save. The page should say the settings look complete.
3. Create an "atlas" challenge. The **Proxmox template** dropdown must list your templates. If it is
   empty, the token lacks `VM.Audit` on the templates.
4. Log in as a test student, press **Start machine**. If it fails, the admin page shows the exact
   Proxmox error in the *Detail* column (students only see a generic message).

## 3. Configure CTFd

Open **Admin > ATLAS** and fill in **Connection and settings**:

1. Proxmox URL, API token ID and API token secret.
2. Press **Test connection and load pools**. It shows the Proxmox version and fills the **Pool**
   dropdown with the pools the token can see. If the list is empty, give the token `Pool.Audit`.
3. Pick the pool, adjust the limits if you like, and press **Save settings**.
   The green "Settings look complete" banner means students can start machines.

How settings are stored:

* Saved in CTFd's database. The API token secret is encrypted with a key derived from CTFd's
  `SECRET_KEY` and is never sent back to the browser. The field shows "Saved. Leave blank to keep it."
  If you change `SECRET_KEY`, enter the secret again.
* Any `PROXMOX_*` environment variable (see `env.example`) overrides the panel. Those fields
  show as read-only with the variable's name, which is useful for pinning the secret outside the database.
* Pool and name prefix cannot be changed while machines are running, because machines are only ever deleted
  when they match both. Stop them first.

| Setting | Meaning |
|---|---|
| Proxmox URL | `https://host:8006` |
| API token ID / secret | The token from section 2.2. |
| Verify TLS, CA bundle | Keep verification on. Point the CA bundle at your lab CA if Proxmox uses one. |
| Pool | Every clone goes in this pool. Only machines in it are ever deleted. |
| Name prefix | Clone names start with this (default `ctfd`). Only machines with this prefix are ever deleted. |
| VM ID from / to | Optional range of VM IDs for students. |
| Full clones, storage | Linked clones are the default (fast, small). They need storage that supports them, such as ZFS, LVM-thin or Ceph. |
| Only hand out IPs in | Optional CIDRs. Addresses outside them are ignored. |
| Running per student/team | Default 2. |
| Running in total | Default 50. Sized to protect your cluster. |
| Minutes per extension | Default 60. |
| Start timeout | Seconds to wait for clone, boot and an IP (default 300). |

`PROXMOX_PROVIDER=mock` (environment only) swaps Proxmox for an in-memory fake, for testing.

CTFd behind a Cloudflare tunnel:

* Set `REVERSE_PROXY=true` (already in the stock compose file) so CTFd sees the real client IP.
  Rate limits and logs depend on it. Check Admin > Submissions or the logs show real IPs, not the tunnel's.
* Set a fixed `SECRET_KEY` if you run more than one worker.
* Run CTFd with gunicorn (the stock Docker setup does), not `python serve.py`.
* The page `/register` is public. Turn on email verification and, if your students share an email
  domain, restrict registration to it (Admin > Config > Accounts). The machines are only reachable
  over your VPN, but anyone who registers could otherwise start machines and use up capacity.
  The per-account and total limits are your safety net.

### Admin pages
All CTFd admin pages use the full screen width and the theme's colours (navy bar, orange buttons and accents,
peach table headers). This is one stylesheet, `plugins/atlas/assets/admin-theme.css`, added to every admin page;
CTFd's own admin files are not changed, so CTFd updates keep working.

### Who can see scores
In **Admin > Config > Visibility** set **Score Visibility** and **Account Visibility** to **Private**. Then the
scoreboard, player/team pages, their solves and the timeline graphs are only shown to people who are logged in;
anyone else is sent to the login page. (Challenges are already private by default.)

### What players see of the lab
Players never see which hypervisor runs their machine: the challenge page, its scripts and the API answers
contain no hypervisor name, template, node, VM ID or guest type. The admin pages call it "the hypervisor" too.

## 4. Use it

1. **Admin > Challenges > Create > "atlas"**.
2. Pick the **Proxmox template** (listed live from Proxmox). Set the service port, lifetime and how
   many extensions are allowed. For a web challenge, set **Link type** (`http` or `https`) and
   **Path** (for example `/DVWA`): students then get a clickable `http://<ip>/DVWA` (the port is added
   when it is not the default 80/443). Instructions can use `{ip}`, `{port}`, `{path}` and `{url}`,
   for example `ssh student@{ip} -p {port}` or `Log in at {url} as admin / password`.
3. Add a flag the usual way, then set the challenge to visible.
4. Students open the challenge and press **Start machine**. While it boots they see a spinner, a running
   timer and "This can take a few minutes". When it is ready they get one line: the address, **Copy**, the
   time left, **Extend** and **Stop**. Machines are destroyed on stop or expiry.
### Time limits and the waiting period
* **Extensions:** by default each extension adds **20 minutes** and a machine can be extended **2 times**.
  Minutes per extension is in Admin > ATLAS (Limits); the number of extensions is set per challenge.
* **Waiting period:** when a student presses **Stop**, or the time runs out, that student (or team) waits
  **30 minutes** before starting a new machine for the same challenge. Other challenges are not affected.
  The widget shows a countdown and the Start button is disabled until then. This stops students from
  getting unlimited time by stopping and restarting.
* There is no wait when an admin deleted the machine, when it failed to start, or when Proxmox did not match
  and nothing was deleted. Admin accounts never wait.
* **Admin override:** Admin > ATLAS > Student machines lists students who are waiting ("N waiting"); press
  **Allow restart** on the row to let them start again now. Change the length under Limits
  (**Wait before starting again**), or set it to 0 to turn the wait off.
* Upgrading: these defaults only apply where nothing was saved before. If Admin > ATLAS still shows 60 minutes
  per extension, or a challenge still allows 3 extensions, change them there.

### Questions inside a challenge
Open an ATLAS challenge in **Admin > Challenges** and use the **Questions** box under the challenge form.
**Add question** offers three types:
* **Multiple choice**: one right option.
* **Tick all that apply**: the student must tick exactly the right set. No partial credit.
* **Answer / flag**: typed answer. List every accepted answer, one per line. Matching ignores case unless
  you tick **Case-sensitive**.
Each question has its own points. Use the arrows to reorder, **Edit** to change, **Delete** to remove
(this also takes back the points already given for it). "solved by N" shows how many accounts got it.
For students, the machine box stays at the top, then the description, then the questions, each with its own
small **Submit** button. Attempts are unlimited and wrong answers cost nothing. A right answer gives the
question's points straight away, as a CTFd award named `Q<n> · <challenge>`, so it counts on the scoreboard.
The challenge only counts as solved, with its own points, when the student submits the final flag in the
normal flag box. Right answers are never sent to the browser. Every answer, right or wrong, is in the event log.
### Tracking progress
* **"N solves"** (bottom of the challenge) still counts only players who found the **final flag**.
  Next to it, **"N players answering"** lists everyone who answered questions in that challenge: how many
  questions, whether they have the final flag, their points for this challenge and a completion bar.
* **Your progress** in the challenge header shows the player's points out of the full total (flag + questions),
  how many questions they answered and whether they have the flag. It updates as they answer.
* In the **challenge list**, each ATLAS challenge with questions has a small completion bar (0-100%).
* **Admin > ATLAS > Question progress**: a table of every student/team per challenge (questions answered,
  final flag, points, completion, last activity), filter by challenge, **Download CSV**.
* The profile **Solves** list shows each question's points and each hint deduction with the time.
* Hidden or banned accounts are left out of what players see (admins see everyone).
### Hints
Hints are CTFd's normal hints: add them in the challenge's **Hints** tab. Unlocking a hint with a cost deducts
those points from the student's (or team's) total; ATLAS logs each unlock ("Hint 2 unlocked (-5 points)") and
names the deduction `Hint <n> · <challenge>`.
* **Hints on a question:** in the question editor, tick the hints that belong to that question under
  **Hints shown with this question**. They then appear as a small hint button inside that question
  ("Hint 2 (-5 pts)"). A hint belongs to at most one question; ticking it on another question moves it.
* Hints not attached to a question stay in the challenge header as **General hints**.
### Upgrading from an older version
The plugin used to be called `proxmox_instances` (and briefly `labforge`). On first start, ATLAS renames the
old tables and turns existing "proxmox" challenges into "atlas" challenges, keeping machines, questions,
settings and the event log. `install.sh` removes the old plugin folders so two versions do not load at once.
The admin page is now `/plugins/atlas/admin` (Admin > ATLAS).
### Monitoring (Admin > ATLAS > Student machines)

* Counts of running, starting, stopping and needs-attention machines, refreshed every 10 seconds.
* One row per machine: who started it (and their team), challenge, VM ID, name, node, IP, CTFd's status,
  **what Proxmox currently reports** for that VM, start time, time left and extensions used.
  A red **MISMATCH** means the VM in Proxmox no longer looks like the one CTFd created.
* Filter (running and needing attention, or all) and search by user, team, challenge, VM ID or IP.
* **Edit** a running machine: set the time left (1 minute to 7 days) and/or give back its extensions.
* **Delete** one machine, or tick several and **Delete selected**. The confirmation names each exact VM.
* **Remove from CTFd** (for needs-attention, failed or stuck rows) drops CTFd's record only and never touches Proxmox.
  Use it after you have dealt with the VM in Proxmox yourself.
* **Leftover CTFd machines**: **Scan** lists machines that carry a CTFd instance ID but that CTFd no longer
  tracks (for example after a crash). Tick the ones to delete, then **Delete selected leftovers**.

### Event log (Admin > ATLAS > Event log)

Every step is recorded for troubleshooting:

* **Starts:** requested, refused (limits, not configured), cloned, VM ID taken, running, failed, timed out.
* **Stops:** requested, denied (teammate), deleted, expired, delete retried, delete refused.
* **Changes:** extended, admin edit, admin delete, removed from CTFd, leftover deleted or refused,
  settings changed, connection test failed.

Each row shows the time, the level (info, warning or error) and what happened. It also shows the **student
and team** the machine belongs to, the **challenge**, the machine (instance #, VM ID, node), and **who
triggered it**: the student, an admin, or the system (expiry, background start), with their IP. Names are copied into the log, so it
still reads correctly after a user or challenge is deleted.

* Errors carry the full detail. Click a row to expand it. The log scrolls inside its own box
  (header stays visible) and shows 25, 50 or 100 events per page.
* Filter by level, action, challenge, instance or free text (user, team, IP, message).
  The **Log** button on a machine row shows only that machine's events.
* **Download CSV** exports the current filter (cells that look like spreadsheet formulas are escaped).
* The API token secret is scrubbed from every message. Settings changes log *which* fields changed,
  never the secret.
* Events older than **Keep event log (days)** (default 90) are deleted automatically.
* The same lines also go to CTFd's normal log output (`docker compose logs ctfd`).

## 5. Safety rules built in

Your pool can safely hold other VMs. CTFd only ever stops or deletes the exact VM it created:

* Every clone gets a random **CTFd instance ID**, written into its Proxmox description
  (`ctfd-instance: 3f9c...`) and stored in CTFd. Don't edit that line in Proxmox.
* Before any stop or delete (student Stop, expiry, admin Delete, leftover cleanup, challenge deletion),
  CTFd re-reads the VM from Proxmox and checks **all** of: VM ID, exact name, node, the configured pool,
  not a template, and the instance ID in the description. It checks again right before the delete call.
* If anything differs (renamed, moved, VM ID reused by someone else, description edited), **nothing is
  touched**. The row turns red ("needs attention") with the exact reason, and it is never retried
  automatically. The student can start a fresh machine.
* Leftover cleanup never lists a VM without a CTFd instance ID, so other VMs in the pool are invisible to it.
  It deletes only the rows you tick, re-checking each.
* VM IDs are recorded only after Proxmox accepts the clone, so a failed start never points at someone else's VM.
* Pool and name prefix cannot be changed while machines are running.
* One live machine per account per challenge is enforced by the database. Per-account and global caps apply.
* In team mode a machine belongs to the team. Any teammate sees it and can extend it, but only the
  teammate who started it, or an admin, can stop and delete it.
* Students never see the VM ID, node or Proxmox error text.

The token still needs `VM.Audit` (to read the description) on the pool.

## 6. Known limits

* **Flags are the same for everyone.** Use the normal static flag on the challenge. Per-student flags
  would need the plugin to write a flag into each clone, for example through the guest agent. Not built.
* Not tested against a real Proxmox server. It is tested against a mock (62 automated tests, plus a
  browser run of the whole flow in this theme). Do the check in section 2.3 first.
* Provisioning runs in a background thread inside the CTFd process. If CTFd restarts mid-start, the
  stuck row is marked failed and cleaned up by the reaper within a few minutes.
* The theme loads avatar images from `api.dicebear.com`. Students' browsers need internet access for those.
* Run the tests: `PYTHONPATH=. pytest CTFd/plugins/atlas/tests -q` from the CTFd folder
  (needs `pip install pytest`).

## 7. What was changed in the sambisa theme

The uploaded theme did not work with CTFd 3.8 as delivered. Fixes made:

1. The real theme was nested inside a full CTFd copy. It now sits directly at `CTFd/themes/sambisa`.
2. `{% extends "templates/plain.html" %}` and similar paths fixed to `"plain.html"` etc.
3. `base.html` was a placeholder (Bootstrap navbar, red "SAMBISA THEME ACTIVE" text). It now loads
   `base.js`, which powers the menu. The stylesheet key is `assets/scss/main.scss`.
4. `window.strings` is defined so the challenge page script no longer crashes before loading challenges.
5. Removed `gravatar` calls (gone in CTFd 3.8), and `%(x)d` placeholders became `%(x)s` (MarkupSafe 3).
6. The scoreboard no longer prints a solve count. CTFd does not provide one.
7. The radar chart only shows with 3 or more challenge categories. That is by design in the theme.
8. `setup.html` needs `assets/js/setup.js`, which is not built, so do not set this theme before first-time setup.
9. Profile pages (user and team, private and public):
   * **One page, no tabs.** Solves, Breakdown and Timeline (and Members for teams) are shown one after another.
   * **Solves** keeps the theme's original look and is listed oldest first, so it reads as the history of when
     each flag was captured (date and time to the second).
   * **Key beside the radar**: one row per category with points, solved/total and a bar. Click a row to
     open that category's challenge list. On narrow screens it sits under the radar. The radar keeps
     the theme's original tooltip (category totals only). With exactly 2 categories the theme's bar
     chart now shows (before, neither chart showed).
   * The "Where the points came from" sections start collapsed, so long histories stay short.
10. **Scoreboard**: the ranking is unchanged. A note at the top tells users they can click a player or team.
   Clicking a row opens a **compact panel** under it that fits on one screen (about 540px tall on a desktop),
   using the full page width, laid out in two rows:
   **Solves | Solve percentages** on top, **Timeline | Category breakdown** (radar plus key) below.
   Long solve lists scroll inside their own box. Clicking a category in the key filters the Solves column to that category.
   The panel leaves out the profile header (the row shows name, rank and score), the per-challenge breakdown
   list and team members. **Open full profile** has everything. **Close**, or clicking the row again, closes it, and
   only one panel is open at a time. Ctrl/Cmd-click or middle-click opens the full profile page directly.
   The 2 x 2 layout holds down to a 600px-wide panel (the key moves under the radar); phones get one column.
   The panel shows the public profile URL with `?embed=1`, laid out by `templates/embed.html`.
   Radar labels: long two-word category names wrap onto two lines so names at the sides are not cut off.
   Speed: the panel shows as soon as its content is in the page (it does not wait for fonts or avatar images),
   starts loading while the pointer rests on a row, and draws its charts without the intro animation.
   On both the panel and full profiles, the four data requests (solves, fails, awards, challenges) now run
   at the same time instead of one after another, which matters behind a tunnel.
12. **One live-notification connection per browser** (`templates/components/shared_events.html`). The theme
   opened its own `/events` connection in every tab. Browsers allow only 6 connections to one server over
   plain HTTP (for example `http://127.0.0.1:4000`), so after 3 or 4 tabs every page hung. Now one tab keeps the
   connection and passes notifications to the others, the scoreboard panel opens none, and notifications
   still reach every tab. The admin pages (CTFd's own admin theme) still open their own connection.
   Also fixed: the notification sound pointed at a non-existent `luna-vite` theme folder.
13. **Run CTFd with gevent in production.** With gunicorn's default "sync" workers, every open page holds a
   worker through its live connection, and pages took up to 28 s in testing (0.2 s with gevent). CTFd's
   Docker setup already uses gevent. If you start gunicorn yourself, add `--worker-class gevent`.
14. **Admin accounts don't count.** Admins are hidden by default, so an admin's solves are stored and show on
   the admin's own profile, but not in public solve counts or on the scoreboard. Test with a student account.
15. **Smaller sizing.** The base font size is 14px instead of 16px (set in `base.html`), so everything is a
   little smaller and more of a challenge fits on screen. The challenge list is narrower, so the challenge pane is wider.
16. **Collapsible challenge list.** On the challenges page a small tab on the edge of the list (« / ») hides the
   category tabs and the challenge list, giving the challenge pane the whole width. The browser remembers the choice.
17. **Solves list includes question points and hint deductions** (profiles, all four pages). They are listed in time
   order with the solves: `+10 P` for a question, `-5 P` in red for a hint.
19. **Clearer score timelines.** On profiles and in the scoreboard panel every point on the line is labelled
   (`Q1 +10`, `Hint -5`, `Flag +100`) and coloured: green = final flag (challenge solved), blue = question,
   red = hint, purple = other award. A key sits above each timeline, and pointing at a dot names the challenge or
   question. The scoreboard's Top 10 graph uses the same colours and tooltips. The profile list is now called
   **Activity** and tags each row (FINAL FLAG, QUESTION, HINT).
20. **Home page.** `/` now uses the theme's title screen (it showed the plain framed "Info" page before) with the
   moving stripes background, like play.sheflabs.com. After "Click to start", the home screen shows the logo
   and countdown beside an autoplaying, muted, looping showcase video (`static/media/preview.mp4`, the Shef Labs
   overview). To use another video, upload it in Admin > Config > Files and set the theme setting
   `"home_video": "/files/<path>/your.mp4"`; `"home_video": "none"` hides it. Also fixed: the countdown crashed
   when no start time is set, and the Challenges icon is a flag instead of a music note.
18. **English only.** The theme's Japanese text (an alternative "song selection" mode with Japanese labels,
   Japanese song lyrics shown as tooltips on the home page, and Japanese subtitles on the list-style picker)
   is replaced or switched off. The hidden key sequence that turned that mode on, and its download of song
   data from an outside site, no longer does anything.
11. Fixed an original theme bug: with challenges set to private (the default) and scores public, anyone
   **not logged in** got a script error on profile pages, and Breakdown and Timeline never appeared. The
   profile now falls back to the categories of the solved challenges. When there are fewer than 3, the theme's
   bar chart shows instead of the radar.

   The key lives in the profile templates and `templates/macros/profile_extras.html`, not in the built JS.
   Theme JS is cached by browsers for an hour, so changed built files get new names in `static/manifest.json`.
   If you edit a built file by hand, rename it too, or students' browsers keep the old copy.
