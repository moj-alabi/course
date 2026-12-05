# CTFd customizations: sambisa theme + ATLAS

**Start here:** [docs/ATLAS.md](docs/ATLAS.md) (the complete guide and how ATLAS came about),
[docs/INSTALL.md](docs/INSTALL.md) (fresh install on Ubuntu with one command) and
[CHANGELOG.md](CHANGELOG.md) (what changed in each version). This README is the detailed reference.

ATLAS = **Automated Training Lab Allocation System**: lab machines on your own hypervisor for CTFd challenges.

This folder holds everything added on top of stock CTFd 3.8.x:

| Item | Path | What it does |
|---|---|---|
| Theme | `themes/sambisa` | The sambisa look. Template fixes are listed at the bottom. |
| Plugin | `plugins/atlas` | **ATLAS**, an "atlas" challenge type. Users press **Start** and get their own virtual machine or container, cloned from a hypervisor template you pick on the challenge. A challenge can also hold several questions (multiple choice, tick-all-that-apply, typed answer), each worth its own points. |

No Docker images are used for user machines. Everything goes through the hypervisor's API.

## Quick install on a new Ubuntu server or container

One command sets up CTFd 3.8.9 with Docker (gevent workers, MariaDB, Redis, nginx), installs the theme and
plugin, generates real passwords and a fixed `SECRET_KEY`, and optionally installs a Cloudflare tunnel:

```bash
curl -fsSL https://raw.githubusercontent.com/moj-alabi/course/main/ctfd-customizations/setup-ubuntu.sh -o setup-ubuntu.sh
sudo bash setup-ubuntu.sh
```

* It asks for a Cloudflare tunnel token. Press Enter to skip, for example if your tunnel runs elsewhere.
* **CTFd in a container:** Docker inside a container needs the container features *nesting* and *keyctl*
  turned on (how: private setup notes). The script tells you if they are missing.
* Installs to `/opt/ctfd`. Secrets are in `/etc/ctfd/secrets.env` (root only, deliberately not in the CTFd folder,
  because Flask loads any `.env` there) and data in `/opt/ctfd/.data` (back it up).
* nginx listens on `127.0.0.1:80` when the tunnel runs on this server, otherwise on `0.0.0.0:80`.
  Override with `CTFD_BIND` and `CTFD_PORT`. CTFd's port 8000 is not published.
* Put the hypervisor's CA certificate at `/etc/ctfd/ca/hypervisor-ca.pem` and enter that path in Admin > ATLAS.
* Run the same two commands again later to update CTFd, the theme and the plugin. Data and secrets are kept.
* **Workers:** CTFd runs one gunicorn worker per CPU core (at least 2, at most 4), fewer if RAM is short
  (about 250 MB per worker plus about 1 GB for MariaDB, Redis and nginx). Each gevent worker serves many
  users at once; more workers let CTFd use more cores. Choose your own number with
  `sudo CTFD_WORKERS=6 bash setup-ubuntu.sh`; it is saved and reused on later runs. Several workers are
  safe: they share the database, Redis and the fixed `SECRET_KEY`, and ATLAS's background jobs claim each
  machine in the database so two workers never act on the same one.
* Sizing: 2 vCPU, 2 GB RAM and 10 GB disk is enough for a class (2 workers). For 50+ users at once,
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

## 2. Prepare the hypervisor

Exact commands for our hypervisor are in the **private setup notes** (not in this repository). In general:

### 2.1 Templates

* **VM templates:** install and enable the guest agent inside the VM and turn it on in the VM's options.
  ATLAS reads the VM's IP address through the agent.
* **Container templates:** the container must get an IPv4 address by DHCP (or a static one baked in).
* Convert each one to a template. Only templates show up in the challenge's template picker.
* Put the user machines on an isolated network (own VLAN or virtual network) that your VPN can reach.
  Users must not be able to reach CTFd, the hypervisor's management network, or each other.
  Use the hypervisor's firewall or your switch for that. ATLAS does not do network isolation.

### 2.2 Pool, service account and API token

Create on the hypervisor:

1. A **pool** for user machines (for example `ctf-students`). Every clone goes in it.
2. A **service account** for CTFd and an **API token** for it. Save the token secret; it is shown once.
3. **Permissions**, as narrow as possible, given to the account and to the token:
   * on the pool: create, clone, start/stop, delete, change hardware and options, read status;
   * on each template: read and clone;
   * on the storage the clones use: allocate space;
   * on the network bridge the template uses: use it (without this, cloning fails with a permission error
     naming the bridge);
   * reading the VM's IP through the guest agent.

The token can then only touch the pool, the listed templates and the storage. It cannot reach other machines.
If the token leaks, delete it on the hypervisor and create a new one.

### 2.3 Check it works before a class

ATLAS is tested against a built-in mock, so test once, by hand, against the real hypervisor:

1. Fill in Admin > ATLAS (section 3) and press **Test connection and load pools**.
2. Save. The page should say the settings look complete.
3. Create an "atlas" challenge. The **template** dropdown must list your templates. If it is
   empty, the token cannot read the templates.
4. Log in as a test user, press **Start machine**. If it fails, the admin page shows the exact
   hypervisor error in the *Detail* column (users only see a generic message).

## 3. Configure CTFd

Open **Admin > ATLAS** and fill in **Connection and settings**:

1. Hypervisor URL, API token ID and API token secret.
2. Press **Test connection and load pools**. It shows the hypervisor version and fills the **Pool**
   dropdown with the pools the token can see. If the list is empty, the token cannot read pools.
3. Pick the pool, adjust the limits if you like, and press **Save settings**.
   The green "Settings look complete" banner means users can start machines.

How settings are stored:

* Saved in CTFd's database. The API token secret is encrypted with a key derived from CTFd's
  `SECRET_KEY` and is never sent back to the browser. The field shows "Saved. Leave blank to keep it."
  If you change `SECRET_KEY`, enter the secret again.
* Any `HYPERVISOR_*` environment variable (see `env.example`) overrides the panel. Those fields
  show as read-only with the variable's name, which is useful for pinning the secret outside the database.
* Pool and name prefix cannot be changed while machines are running, because machines are only ever deleted
  when they match both. Stop them first.

| Setting | Meaning |
|---|---|
| Hypervisor URL | `https://host:port` of the hypervisor's API |
| API token ID / secret | The token from section 2.2. |
| Verify TLS, CA bundle | Keep verification on. Point the CA bundle at your lab CA if the hypervisor uses one. |
| Pool | Every clone goes in this pool. Only machines in it are ever deleted. |
| Name prefix | Clone names start with this (default `ctfd`). Only machines with this prefix are ever deleted. |
| VM ID from / to | Optional range of VM IDs for users. |
| Full clones, storage | Linked clones are the default (fast, small). They need storage that supports them, such as ZFS, LVM-thin or Ceph. |
| Only hand out IPs in | Optional CIDRs. Addresses outside them are ignored. |
| Running per user/team | Default 2. |
| Running in total | Default 50. Sized to protect your hypervisor. |
| Minutes per extension | Default 20. |
| Start timeout | Seconds to wait for clone, boot and an IP (default 300). |

`HYPERVISOR_PROVIDER=mock` (environment only) swaps the hypervisor for an in-memory fake, for testing.

CTFd behind a Cloudflare tunnel:

* Set `REVERSE_PROXY=true` (already in the stock compose file) so CTFd sees the real client IP.
  Rate limits and logs depend on it. Check Admin > Submissions or the logs show real IPs, not the tunnel's.
* Set a fixed `SECRET_KEY` if you run more than one worker.
* Run CTFd with gunicorn (the stock Docker setup does), not `python serve.py`.
* The page `/register` is public. Turn on email verification and, if your users share an email
  domain, restrict registration to it (Admin > Config > Accounts). The machines are only reachable
  over your VPN, but anyone who registers could otherwise start machines and use up capacity.
  The per-account and total limits are your safety net.

### Admin pages
All CTFd admin pages use the full screen width and the theme's colours (navy bar, orange buttons and accents,
peach table headers). This is one stylesheet, `plugins/atlas/assets/admin-theme.css`, added to every admin page;
CTFd's own admin files are not changed, so CTFd updates keep working.

### White label
Pages never show the platform's own name. "Powered by …" reads **Powered by ShefLabs CTF**, the version
number and the vendor's links (home page, docs icon) are removed, HTML comments naming it are dropped, and any
other visible mention reads "CTF". The admin top bar shows "<event name> Admin". This is done by ATLAS
(`plugins/atlas/branding.py` on the server, `assets/branding.js` for text added by scripts), not by editing the
platform's files, so it keeps working after updating CTFd or rebuilding the server. Form fields and text areas
are never changed, so what admins type is saved as typed. The platform's default home page text is not shown;
write your own in Admin > Pages > index. (Browser developer tools can still show the platform's script names.)

### Rankings, radar and insights
* **Ranking page**: one table with rank, player (and team), country (flag), institution, points, challenges fully
  solved (final flags) and questions answered. Views: **Hall of fame** (the official ranking), **Players**
  (individuals, in team mode), **Institutions** and **Countries** (members' points added up, with the top
  player). Search by name, team, institution or country; click a column to sort; click an institution or country
  to see its players. Clicking a player still opens their panel. Countries and institutions come from each
  player's profile (Country, Affiliation); in team mode a player without them uses the team's.
* **Radar ("Category breakdown")**: every category is an axis from the start, so players see all the areas being
  tracked even before they solve anything. Each axis is the share of that category's available points they have
  earned (final flags plus question points, hints not subtracted), so answering questions moves the radar before
  a challenge is finished. The key beside it lists points, % and challenges solved per category.
* **Profile Insights** (own and other players' full profiles): rank, points, challenges solved/started,
  questions answered, accuracy (right vs. wrong flags and answers), hints used and points spent, average time
  to solve (first opening to final flag), lab machine time, strongest and weakest category, a bar per category,
  and one row per challenge touched: status, points earned of available, questions, wrong tries, hints, time and
  machine time. Lab machine time is the time machines were actually up, shown per challenge ("on 1 of 3 lab
  challenges"); the number of starts is in the tooltip. Challenges without a lab machine show **N/A**, as does any
  time that cannot be measured yet.
* **Profile tabs**: profiles are split into **Insights & activity**, **Solve rate & categories** and
  **Timeline** (team pages also have **Members**). The open tab is kept in the address (`#insights`, `#progress`,
  `#timeline`), so a link can open a given tab. The panel inside the ranking page still shows everything at once.

### Sharing a challenge
Every visible challenge has a **Share** button (X, LinkedIn, Facebook, WhatsApp, copy link, or the phone's share
menu). It links to a public page, `/plugins/atlas/share/<id>`, that anyone can open without logging in. The page
shows the challenge picture (or a default ShefLabs card), title, category, difficulty, points and description,
plus **Create a free account** / **Log in** buttons that bring the visitor back to that challenge. It has the
Open Graph and Twitter tags social sites use for the preview card. It never shows flags, questions, hints, files
or machine details. Hidden challenges are not shared; a challenge behind prerequisites shows only "Unlocks after
earlier challenges" (or nothing at all if its name is hidden too). Turn sharing off in
**Admin > ATLAS > Sharing**. For the preview images to work the CTF must be reachable on its public address and,
behind a reverse proxy, CTF must see the real host name (`REVERSE_PROXY=true`).

### Discord
In **Admin > ATLAS > Discord** paste a webhook URL for each channel you want (in Discord: channel settings >
Integrations > Webhooks > New webhook > Copy webhook URL):

| Channel | What is posted |
|---|---|
| Leaderboard | Top 10 (1-25) players or teams with points, solves and questions. Posted every 60 minutes by default (0 = never automatically), only when it changed, or with **Post leaderboard now**. Only one server worker posts each time. |
| Player activity | Final flags (first blood is marked), questions answered, hints unlocked. Admin, hidden and banned accounts are left out. |
| Security | Logins with IP address and browser (admin logins marked), failed logins with the name tried, new registrations, password reset requests, and changes to the ATLAS settings. |

Use **Send test** after saving to check a channel. Webhook URLs are stored encrypted and never shown again; tick
**Remove the saved webhook** to stop a channel. Messages are sent in the background, so Discord being slow or
down never slows the CTF. Messages cannot ping anyone (`@everyone` and mentions are disabled). The IP address is
the one CTF sees; behind a reverse proxy set `REVERSE_PROXY=true` (or `TRUSTED_PROXIES`) so it is the player's
and not the proxy's. You can also set the webhooks as environment variables
(`HYPERVISOR_DISCORD_LEADERBOARD_URL`, `HYPERVISOR_DISCORD_ACTIVITY_URL`, `HYPERVISOR_DISCORD_SECURITY_URL`).

### Challenge tabs, writeups and favorites
* Every challenge has tabs **Play | Reviews | Writeups | Activity** under the machine box (or the title).
  Reviews are the platform's ratings (only after solving; follows Admin > Config > Challenges > Challenge
  ratings). Writeups are shared by users who solved the challenge and approved by an admin (Admin > ATLAS >
  Writeups), plus official writeups by admins; by default only solvers can read them. If every logged-in user may
  read them, reading one before solving **costs points** (site default in Admin > ATLAS, per challenge and per
  writeup on the Writeups tab; 0 = free). The score may go below 0; solving brings it back up and makes every
  writeup on that challenge free. Activity shows what the
  user did (with what they typed) and everyone's solves and right answers (never what others typed).
* A **heart** next to Share marks a favorite; the user's profile has a **Favorites** tab.

### Updates (Admin > ATLAS > Updates)
* Shows the running **core CTF engine** and **ATLAS and theme** versions, newer releases with their notes, and
  whether each core version was tested with ATLAS. **Update the core CTF engine from X to Y** or **Update ATLAS
  and theme** with one click; an untested core version needs a tick to confirm, and going back is refused.
* A root service on the server (`ctfd-updater`, installed by `setup-ubuntu.sh`) does the work: backup of the
  database, uploads, plugin and theme (`/var/backups/ctfd`, newest 5 kept), install, check the site answers, and
  automatic rollback if it does not. The card shows each step and the log. The site is down for a few minutes.
### Log stream
Admin > **Log stream** lists every log and user action in one place (logins, registrations, flags, answers,
hints, challenges opened, ratings, writeups, awards, notifications, system log), newest first and live, with
date, user, challenge, IP, level and text filters, a switch per source, and CSV download.

### Submissions and statistics
* **Admin > Submissions** has a **Question answers** tab next to the final flags (answers to questions inside
  ATLAS challenges: answer given, result, points, IP; All / Correct / Incorrect; search; Download CSV).
* **Admin > Statistics** has tabs: Overview (new charts and a ranking of every user with Top N, search, sorting and
  pages; the platform's own page is kept, closed, at the bottom),
  Users, Geolocation (world map plus country and city tables), IP addresses (by user or by address, sortable,
  filters), User lookup (search a name, email or IP and see every action with its IP and location; Activity from / to
  limits the whole profile), Compare top N (the best N users side by side: radar of category strengths, points
  over time, a table of every measure, a card per user), Solves &
  timing (with a solves calendar), Logins and Reports.
* **Exports:** every Statistics tab has PDF, CSV and Print buttons; every table has a CSV button.
* **Filters on every admin page:** From / To dates plus the filters that fit each list (user, challenge, IP,
  country, institution, status, result...). Admin > Users and Submissions > Final flags search across all pages;
  every other admin table gets a filter bar (text, a list per column, dates). Results update as you type; a
  **Search** button and Enter run the search at once. With From / To set, every chart and count on a Statistics
  tab covers that range (a blue note names the dates); reports use the same period.
* **Time zone:** Admin > ATLAS > Time zone of the CTF; exact times are shown in it.
* **Reports** (Statistics > Reports): choose results, a period and PDF and/or CSV; download now, or save with a
  daily, weekly or monthly schedule and send to a Discord channel and/or email. **Preview** shows the tables
  (split into pages you can pick, with rows per page) or the PDF in the page first (SMTP set in Admin > Config >
  Email; Mailgun cannot send attachments). The last 10 files per report are kept. Locations come from IP addresses and the city database bundled with the platform
  (no outside service). Private addresses (VPN, LAN) cannot be located. Times are UTC.
* Every login, failed login and registration is stored (table `atlas_logins`) with IP, country, city and browser,
  from the day version 1.1.0 is installed, plus one **visit** per player per day when they use the site while
  still logged in (sessions last 7 days). Days with activity but nothing recorded are filled in (dotted outline).
* A player's **Timeline** tab shows the timeline, a **Days active** calendar, and (for the player and admins only)
  a **Logins and visits** calendar.

### Who can see scores
In **Admin > Config > Visibility** set **Score Visibility** and **Account Visibility** to **Private**. Then the
scoreboard, player/team pages, their solves and the timeline graphs are only shown to people who are logged in;
anyone else is sent to the login page. (Challenges are already private by default.)

### What players see of the lab
Players never see which hypervisor runs their machine: the challenge page, its scripts and the API answers
contain no hypervisor name, template, node, VM ID or guest type. The admin pages call it "the hypervisor" too.

## 4. Use it

1. **Admin > Challenges > Create > "atlas"**.
2. Pick the **The hypervisor template** (listed live from the hypervisor). Set the service port, lifetime and how
   many extensions are allowed. For a web challenge, set **Link type** (`http` or `https`) and
   **Path** (for example `/DVWA`): users then get a clickable `http://<ip>/DVWA` (the port is added
   when it is not the default 80/443). Instructions can use `{ip}`, `{port}`, `{path}` and `{url}`,
   for example `ssh student@{ip} -p {port}` or `Log in at {url} as admin / password`.
3. Add a flag the usual way, then set the challenge to visible.
4. Users open the challenge and press **Start machine**. While it boots they see a spinner, a running
   timer and "This can take a few minutes". When it is ready they get one line: the address, **Copy**, the
   time left, **Extend** and **Stop**. Machines are destroyed on stop or expiry.
### What users see on a lab challenge
* A line with the **challenge art** (a small picture; upload it in the challenge's **Art** tab, PNG/JPEG/GIF/WebP
  up to 512 KB, square works best; without one a default tile is shown), the **challenge name**, its
  **difficulty** (the challenge tag that matches a difficulty, e.g. EASY, coloured green to purple) and one chip
  per **system type** (the *System type and version* setting: free text, several entries separated by commas,
  e.g. `Windows Server 2019`, `Splunk SIEM 9.2, Suricata IDS` or `Web application (PHP)`; suggestions are offered
  and it is filled from the template name when empty).
* A second line with the **category**, the **topic tags** (`#tag`; the difficulty tag is not repeated, and the
  window header no longer shows the tags again) and the **release date** (the *Release date* setting; new
  challenges default to today, leave it empty to hide it).
* Once the machine runs: **TARGET IP ADDRESS** in large bold type, the service and port, Copy, time left,
  Extend and Stop.
* **How to connect** (click to show the steps):
  1. *Own computer over the VPN*: a **VPN config** download button. Upload the file in **Admin > ATLAS > How
     users connect** (one shared `.ovpn`, WireGuard `.conf` or `.zip`, up to 256 KB; only logged-in players
     can download it, and each download is in the event log).
  2. *Or the attack box*: **Open SLCA Connect** goes to `https://practice.sheflabs.com` (name and address are
     settings; type `none` to hide it), a browser box with the tools installed, no VPN needed.
  Optional extra notes appear under the steps. The panel only shows the options you have set up.
* Questions can be answered in any order, and the final flag can be submitted at any time, before or after
  the questions.
* Planned: generate a browser connection (Guacamole) to the user's own attack machine automatically and
  show it on the challenge. Not built yet.

### Editing a lab challenge
The edit page is split into tabs so it stays short: **Basics** (name, category, value, state and the platform's
own options, in two columns), **Description**, **Lab machine** (template, system type and version, release
date, lifetime, extensions), **Access** (port, label, web link, instructions), **Questions** (with a count) and **Art**.
The tabs only show and hide parts of one form: **Update** (always visible at the bottom) saves every tab, and if a
required field in another tab is empty, that tab opens. The browser remembers the last tab you used.

### Time limits and the waiting period
* **Extensions:** by default each extension adds **20 minutes** and a machine can be extended **2 times**.
  Minutes per extension is in Admin > ATLAS (Limits); the number of extensions is set per challenge.
* **Waiting period:** when a user presses **Stop**, or the time runs out, that user (or team) waits
  **30 minutes** before starting a new machine for the same challenge. Other challenges are not affected.
  The widget shows a countdown and the Start button is disabled until then. This stops users from
  getting unlimited time by stopping and restarting.
* There is no wait when an admin deleted the machine, when it failed to start, or when the hypervisor did not match
  and nothing was deleted. Admin accounts never wait.
* **Admin override:** Admin > ATLAS > User machines lists users who are waiting ("N waiting"); press
  **Allow restart** on the row to let them start again now. Change the length under Limits
  (**Wait before starting again**), or set it to 0 to turn the wait off.
* Upgrading: these defaults only apply where nothing was saved before. If Admin > ATLAS still shows 60 minutes
  per extension, or a challenge still allows 3 extensions, change them there.

### Questions inside a challenge
Open an ATLAS challenge in **Admin > Challenges** and use the **Questions** box under the challenge form.
**Add question** offers three types:
* **Multiple choice**: one right option.
* **Tick all that apply**: the user must tick exactly the right set. No partial credit.
* **Answer / flag**: typed answer. List every accepted answer, one per line. Matching ignores case unless
  you tick **Case-sensitive**.
Each question has its own points. Use the arrows to reorder, **Edit** to change, **Delete** to remove
(this also takes back the points already given for it). "solved by N" shows how many accounts got it.
For users, the machine box stays at the top, then the description, then the questions, each with its own
small **Submit** button. Attempts are unlimited and wrong answers cost nothing. A right answer gives the
question's points straight away, as a CTFd award named `Q<n> · <challenge>`, so it counts on the scoreboard.
The challenge only counts as solved, with its own points, when the user submits the final flag in the
normal flag box. Right answers are never sent to the browser. Every answer, right or wrong, is in the event log.
### Tracking progress
* **"N solves"** (bottom of the challenge) still counts only players who found the **final flag**.
  Next to it, **"N players answering"** lists everyone who answered questions in that challenge: how many
  questions, whether they have the final flag, their points for this challenge and a completion bar.
* **Your progress** in the challenge header shows the player's points out of the full total (flag + questions),
  how many questions they answered and whether they have the flag. It updates as they answer.
* In the **challenge list**, each ATLAS challenge with questions has a small completion bar (0-100%).
* **Admin > ATLAS > Question progress**: a table of every user/team per challenge (questions answered,
  final flag, points, completion, last activity), filter by challenge, **Download CSV**.
* The profile **Solves** list shows each question's points and each hint deduction with the time.
* Hidden or banned accounts are left out of what players see (admins see everyone).
### Hints
Hints are CTFd's normal hints: add them in the challenge's **Hints** tab. Unlocking a hint with a cost deducts
those points from the user's (or team's) total; ATLAS logs each unlock ("Hint 2 unlocked (-5 points)") and
names the deduction `Hint <n> · <challenge>`.
* **Hints on a question:** in the question editor, tick the hints that belong to that question under
  **Hints shown with this question**. They then appear as a small hint button inside that question
  ("Hint 2 (-5 pts)"). A hint belongs to at most one question; ticking it on another question moves it.
* Hints not attached to a question stay in the challenge header as **General hints**.
### Upgrading from an older version
The plugin had other names in earlier versions. On first start, ATLAS renames the
old tables and turns existing challenges of the old type into "atlas" challenges, keeping machines, questions,
settings and the event log. `install.sh` removes the old plugin folders so two versions do not load at once.
The admin page is now `/plugins/atlas/admin` (Admin > ATLAS).
### Monitoring (Admin > ATLAS > User machines)

* Counts of running, starting, stopping and needs-attention machines, refreshed every 10 seconds.
* One row per machine: who started it (and their team), challenge, VM ID, name, node, IP, CTFd's status,
  **what the hypervisor currently reports** for that VM, start time, time left and extensions used.
  A red **MISMATCH** means the VM in the hypervisor no longer looks like the one CTFd created.
* Filter (running and needing attention, or all) and search by user, team, challenge, VM ID or IP.
* **Edit** a running machine: set the time left (1 minute to 7 days) and/or give back its extensions.
* **Delete** one machine, or tick several and **Delete selected**. The confirmation names each exact VM.
* **Remove from CTFd** (for needs-attention, failed or stuck rows) drops CTFd's record only and never touches the hypervisor.
  Use it after you have dealt with the VM in the hypervisor yourself.
* **Leftover CTFd machines**: **Scan** lists machines that carry a CTFd instance ID but that CTFd no longer
  tracks (for example after a crash). Tick the ones to delete, then **Delete selected leftovers**.

### Event log (Admin > ATLAS > Event log)

Every step is recorded for troubleshooting:

* **Starts:** requested, refused (limits, not configured), cloned, VM ID taken, running, failed, timed out.
* **Stops:** requested, denied (teammate), deleted, expired, delete retried, delete refused.
* **Changes:** extended, admin edit, admin delete, removed from CTFd, leftover deleted or refused,
  settings changed, connection test failed.

Each row shows the time, the level (info, warning or error) and what happened. It also shows the **user
and team** the machine belongs to, the **challenge**, the machine (instance #, VM ID, node), and **who
triggered it**: the user, an admin, or the system (expiry, background start), with their IP. Names are copied into the log, so it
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

* Every clone gets a random **CTFd instance ID**, written into its description on the hypervisor
  (`ctfd-instance: 3f9c...`) and stored in CTFd. Don't edit that line in the hypervisor.
* Before any stop or delete (user Stop, expiry, admin Delete, leftover cleanup, challenge deletion),
  CTFd re-reads the VM from the hypervisor and checks **all** of: VM ID, exact name, node, the configured pool,
  not a template, and the instance ID in the description. It checks again right before the delete call.
* If anything differs (renamed, moved, VM ID reused by someone else, description edited), **nothing is
  touched**. The row turns red ("needs attention") with the exact reason, and it is never retried
  automatically. The user can start a fresh machine.
* Leftover cleanup never lists a VM without a CTFd instance ID, so other VMs in the pool are invisible to it.
  It deletes only the rows you tick, re-checking each.
* VM IDs are recorded only after the hypervisor accepts the clone, so a failed start never points at someone else's VM.
* Pool and name prefix cannot be changed while machines are running.
* One live machine per account per challenge is enforced by the database. Per-account and global caps apply.
* In team mode a machine belongs to the team. Any teammate sees it and can extend it, but only the
  teammate who started it, or an admin, can stop and delete it.
* Users never see the VM ID, node or hypervisor error text.
* Updates from the admin panel: the site can only drop a small request file for the root updater and read its
  status. The updater re-checks every request (only real core releases, never an older one), backs up first and
  rolls back by itself if the site does not come back.

The token still needs read access to the machines in the pool (to read that description).

## 6. Known limits

* **Flags are the same for everyone.** Use the normal static flag on the challenge. Per-user flags
  would need the plugin to write a flag into each clone, for example through the guest agent. Not built.
* Not tested against a real hypervisor. It is tested against a mock (102 automated tests, plus a
  browser run of the whole flow in this theme). Do the check in section 2.3 first.
* Provisioning runs in a background thread inside the CTFd process. If CTFd restarts mid-start, the
  stuck row is marked failed and cleaned up by the reaper within a few minutes.
* The theme loads avatar images from `api.dicebear.com`. Users' browsers need internet access for those.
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
   * **Tabs:** Insights & activity, Solve rate & categories, Timeline (and Members for teams), with the activity
     and login calendars under the timeline. The open tab is kept in the address (`#insights`, `#progress`,
     `#timeline`). (Earlier versions showed one long page.)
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
   the admin's own profile, but not in public solve counts or on the scoreboard. Test with a user account.
15. **Smaller sizing.** The base font size is 14px instead of 16px (set in `base.html`), so everything is a
   little smaller and more of a challenge fits on screen. The challenge list is narrower, so the challenge pane is wider.
21. **Typography and menu.** `static/css/typography.min.css` (loaded by `base.html`) sets Inter with clearer
   alternate glyphs and lined-up numbers, and gives every main-menu item the same size and weight, grouped into
   Play, Your account and Site (`templates/components/menu.html`).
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
   If you edit a built file by hand, rename it too, or users' browsers keep the old copy.
