# ShefLabs CTF and ATLAS: the complete guide

**ATLAS** (Automated Training Lab Allocation System) turns a CTF platform into a hands-on training lab. Each
user presses **Start machine** on a challenge and gets their own virtual machine or container, cloned from a
template on the academy's own hypervisor, for a limited time. Challenges can hold several questions as well as
the final flag, so a lab can walk a user through an investigation step by step. Together with the
**sambisa** theme it runs as **ShefLabs CTF**.

It is built on CTFd 3.8 without changing any CTFd files: the theme and the plugin are added on top, so CTFd can
be updated underneath them.

| Document | For |
|---|---|
| This guide | What the tool is, how it came about, how it works, every feature |
| [INSTALL.md](INSTALL.md) | Fresh install on an Ubuntu server with one command, updating, backups |
| [README.md](../README.md) | Reference: hypervisor preparation, every setting, safety rules, theme changes |
| [CHANGELOG.md](../CHANGELOG.md) | What changed in each version |

---

## 1. How ATLAS came about

ATLAS was conceived and directed by **Sefunmi Alabi** for **Shef Labs Cyber Academy (SLCA)** and Shef Labs
Technology ("We secure I.T. better").

<!-- Sefunmi: add your own words here, for example what made you start it and who it is for. -->

### The problem

SLCA teaches defensive and offensive security through practice. Its course (in the `course` repository) runs
from how a packet travels, through Wireshark, HTTP and HTTPS, log reading and anomaly detection, to Wazuh,
SafeLine, Sophos forensics, Grafana, Kali reconnaissance, Bettercap, incident response triage and a capstone.
Every module ends with something to do on a real machine.

A standard CTF platform is good at handing out a challenge, checking a flag and keeping score, but every player
gets the same static challenge. A lab course needs more:

* **A machine of your own.** A user investigating a web server or running an attack must not trip over
  another user's changes, and a broken machine must be replaceable in seconds.
* **The academy's own hardware.** The labs run on SLCA's hypervisor, not on a cloud service and not in Docker
  containers, so the lab machines are real VMs and containers built from the academy's templates.
* **Guided learning, not only a final flag.** A lab is a sequence of findings ("which port does SSH use?",
  "which user owns the web root?"), each worth points, before the final flag.
* **Fair use of limited capacity.** A class shares one hypervisor, so machines must expire, extensions must be
  limited, and nobody may hold a machine forever by restarting it.
* **Something the academy can put its name on.** The platform should look like ShefLabs, not like a third-party
  product, and should never expose the infrastructure behind it to users.

### How it was built

Sefunmi set the direction and the rules, and the tool was built in short rounds, each one tried in the browser
and adjusted. Software development was done with an AI coding assistant (Kiro) working to his specifications;
every behaviour described here is a decision he made or approved. The [changelog](../CHANGELOG.md) records each
round. The main steps:

1. **A theme that works.** The sambisa theme did not work with CTFd 3.8 as delivered. It was repaired first,
   then extended (rankings, insights, timelines, home page with the showcase video).
2. **One machine per user.** A plugin that clones a template on the hypervisor when a user presses Start,
   shows the address, and deletes the machine when it is stopped or expires. From the start it was designed to
   be safe on a shared hypervisor: it only ever deletes the exact machine it created (section 6).
3. **One-command install**, so a fresh Ubuntu server becomes a production CTF in minutes.
4. **Questions inside a challenge**, scored separately from the final flag, answered in any order.
5. **The name ATLAS.** The plugin was first called after the hypervisor, then "LabForge", and finally ATLAS,
   Automated Training Lab Allocation System, which says what it does.
6. **Fair time limits**: extensions of 20 minutes, at most twice, then a 30 minute wait before restarting the
   same lab; organisers can override.
7. **White label and no infrastructure on show**: users see "hypervisor" nowhere, never a product name, VM ID
   or node, and the pages say "Powered by ShefLabs CTF".
8. **Teaching feedback**: progress bars, question tracking for teachers, rankings by player, institution and
   country, a radar of strengths, and per-user insights.
9. **Reaching people**: share pages for social media and Discord channels for the leaderboard, activity and
   security events.
10. **Seeing the whole event**: question answers next to final flags in Submissions, and statistics tabs for
   players, geolocation, a world map, IP addresses, solve timings and logins, with a login calendar for every
   player.
11. **Reporting**: every result exportable as PDF or CSV, and scheduled reports sent to Discord or by email;
   clearer Overview charts.
12. **Community and finding things**: tabs on every challenge (play, reviews, writeups, activity), favorites, and
   date / user / challenge / IP filters across the admin pages.
13. **Comparing users**: a ranking of every user with Top N, search and pages, and Compare top N with a radar of
   category strengths, score lines and every measure side by side.
14. **Running it for years**: writeups that cost points to read before solving, and updates of the core CTF
   engine, ATLAS and the theme from the admin panel, with a backup first and an automatic rollback.

---

## 2. How it fits together

```
 Users' browsers                         Organisers
        |                                       |
        v                                       v
  Cloudflare tunnel or your proxy  --->  nginx (port 80)
                                            |
                                            v
                                CTFd 3.8.9 (2-4 gunicorn gevent workers)
                                 |-- sambisa theme (pages players see)
                                 |-- ATLAS plugin (labs, questions, insights,
                                 |                 sharing, Discord, white label)
                                 |-- MariaDB (all data)   |-- Redis (cache, sessions)
                                 |
                                 |  hypervisor API (token, one pool only)
                                 v
                          Hypervisor: templates --clone--> user machines
                                                     (isolated lab network)
                                                              ^
                    Users reach their machine over the VPN, |
                    or from the SLCA Connect attack box -------+
```

* Everything runs in Docker on one Ubuntu server: CTFd, MariaDB, Redis and nginx (set up by `setup-ubuntu.sh`).
  User machines are never Docker containers; they are VMs or containers on the hypervisor.
* ATLAS talks to the hypervisor through its API with a token that can only touch one pool, the listed
  templates and their storage.
* Several CTFd worker processes share the database and Redis. ATLAS's background jobs (starting machines,
  expiring them, posting the leaderboard) claim their work in the database, so two workers never act on the
  same machine or post the same message.

---

## 3. What players see

### Challenges

* **Lab challenges** show an identity line: the challenge picture, name, difficulty and one chip per system
  type (for example *Splunk SIEM 9.2*, *Suricata IDS*, *Ubuntu 22.04*, each with a matching icon), and below
  it the category, the topic tags (`#tag`) and the release date ("Released 5 Dec 2026"). Then a
  **Start machine** button. While the machine boots there is a spinner and a timer. When it is ready:
  **TARGET IP ADDRESS** in large type, the service and port, a clickable link for web labs, **Copy**, the time
  left, **Extend** and **Stop**.
* **How to connect**: download the VPN configuration, or open the **SLCA Connect** attack box in the browser.
* **Questions** (multiple choice, tick all that apply, typed answer) each have their own points and their own
  submit button. They can be answered in any order and the final flag works at any time. A right answer shows
  a party popper and the points straight away. Hints can belong to a question.
* **Progress**: points earned out of the challenge's full worth, questions answered, a progress bar in the
  challenge list, and "N players answering" next to "N solves".
* **Share**: a button on every challenge to post it to X, LinkedIn, Facebook or WhatsApp, copy the link, or use
  the phone's share menu. The link opens a public page (section 4.5).

### Challenge tabs

Under the machine box (or the title, for other challenge types) each challenge has four tabs:

| Tab | What users find there |
|---|---|
| Play | The challenge: description, questions, files. The flag box stays at the bottom of the page. |
| Reviews | Share of users who liked it and written reviews. After solving, a user rates it and can write a review. |
| Writeups | Walkthroughs by users who solved it, and official ones by admins (shown first). By default only users who solved it can read them; others see how many are waiting. When an admin lets every logged-in user read them, a user who has not solved the challenge sees each writeup's title, author and **cost in points**, and can pay to read it (once, per user or per team). The score may go below 0; solving brings it back up, and after solving every writeup on that challenge is free. Authors and admins always read for free. |
| Activity | **You**: everything you did on this challenge, with what you typed; in a team, teammates' progress too, but each person's machine and typed answers stay private to them. **Everyone**: only final flags and questions answered correctly. Exact times in the CTF's time zone. |

The **heart** next to Share adds the challenge to the user's **Favorites** tab on their profile (with a burst of
hearts). A right answer gets confetti, a wrong one shakes the question, a rating sends up thumbs and a writeup a
paper plane.

### Time limits

A machine lasts the challenge's lifetime (for example 60 minutes), can be extended by 20 minutes twice, and is
deleted when stopped or expired. After that, the user waits 30 minutes before starting the same challenge's
machine again. Other challenges are not affected. All of these are settings.

### Rankings and profiles

* **Rankings**: rank, player (and team), country, institution, points, challenges solved and questions answered.
  Views: Hall of fame, Players, Institutions, Countries. Search and sort. Clicking a player opens a compact
  panel with their activity, charts and timeline.
* **Profiles** have tabs:
  * **Insights & activity**: rank, points, challenges solved and started, questions answered, accuracy, hints
    used, average time to solve, lab machine time (per challenge), strongest and weakest category, and one row
    per challenge touched. Values that do not apply show N/A. Below it, the activity list: every final flag,
    question and hint with its time and points.
  * **Solve rate & categories**: solve percentage, a radar of every category (with a key) and where the points
    came from.
  * **Timeline**: the score over time, each point labelled and coloured (flag, question, hint, award).
    Below the timeline: **Days active** (a GitHub-style calendar of final flags, wrong flags, answers and hints)
    and **Logins and visits** (only the player themself and admins see this one).
* Scores and accounts can be limited to logged-in users (Admin > Config > Visibility: Private).

---

## 4. What organisers do

### 4.1 Admin > ATLAS

* **Connection and settings**: hypervisor URL and token, pool, name prefix, VM ID range, clone type, storage,
  allowed IP ranges, limits (machines per user and in total, minutes per extension, start timeout, waiting
  period, log retention), how users connect (attack box name and address, VPN file, notes), sharing and
  Discord. Secrets are stored encrypted and never shown again.
* **User machines**: every machine with its owner, challenge, address, what the hypervisor currently reports,
  time left and extensions. Edit the time left, give back extensions, delete one or many, lift a user's
  waiting period (**Allow restart**), and clean up leftovers after a crash.
* **Question progress**: per user and challenge, with CSV export.
* **Event log**: every start, stop, extension, answer, hint, setting change and error, with who did it and
  their IP, filterable and exportable.

### 4.1b Admin > Log stream

Every log and user action in one searchable list, newest first: logins, visits and failed logins,
registrations, flag submissions and question answers (with what was typed), hints, challenges opened, ratings,
writeups, awards, notifications and the ATLAS system log. Filter by dates, user, challenge, IP, level and any
text, switch sources on and off, keep it **Live** (new entries every 5 seconds), page back with **Load older
entries**, and download the result as CSV. Users and IP addresses link to User lookup.

### 4.1a Admin > Submissions and Admin > Statistics

* **Submissions** has two tabs: **Final flags** (CTF's own list) and **Question answers** (every answer to a
  question with the answer given, result, points and IP; filter, search, CSV).
* **Statistics** has tabs:

| Tab | Shows |
|---|---|
| Overview | Totals, solves per challenge, solve rate per challenge, right and wrong flags, points per category, score distribution, and **Ranking: every user** (rank, country, institution, points, challenges, questions, wrong flags, accuracy, hints, last solve, last seen; choose All or Top 10 / 20 / 50 / 100 / 250, search, sort any column, pages, CSV of all rows). The platform's original page is kept, closed, at the bottom |
| Users | Totals (active today / week / 30 days, never played, verified, banned), registrations per day, users by country and institution, newest users |
| Geolocation | World map shaded by users or logins with city dots, then countries and cities users connect from (from IP addresses, using the city database bundled with CTF), compared with their profile country |
| IP addresses | By player (each player's addresses, countries, who they share a public address with) or by address (location, accounts, logins, failed logins); sortable columns, country / shared / private filters |
| User lookup | Search a name, email or IP: the account, its addresses and who else used them, its calendars, and every action (logins, visits, flags, wrong flags, answers, hints, challenges opened, lab machines) with IP and location. **Activity from / to** limits the whole profile (addresses, counts, score earned, calendars, activity) to those dates; the activity list has pages |
| Compare top N | The best 3, 5, 8, 10, 15 or 20 users side by side (Points from / to for a range): a radar of category strengths (share of each category's points earned) with every user laid over each other, points over time, a side-by-side table (rank, points, challenges, questions, wrong flags, accuracy, first bloods, hints and points spent on them, average / median / fastest solve, days active, strongest category, country, institution, last solve, each category) with the best in each row in green, and a card per user with its own radar. Click a name to hide or show it. Opened from the tab or from the link above the Overview ranking |
| Solves & timing | Solves calendar (flags, answers or both); solves per day and hour; per challenge: solves, solve rate, first blood, average/median/fastest time to solve, wrong flags, answers |
| Reports | Export results as PDF or CSV now, or save reports that run daily, weekly or monthly and go to Discord and/or email (see 4.7) |
| Logins | Online today, login totals, visits, a calendar of logins and visits (GitHub-style heatmap), day-and-hour grid, failed logins by address and name, latest logins; one player at a time if you type a name |

Every tab has **PDF**, **CSV** and **Print** buttons at the top right, and every table has its own **CSV**
button. Addresses on private networks (VPN, LAN) cannot be located and are not flagged as shared. All times are UTC.

**How logins are counted.** Players stay logged in for up to 7 days, so many days have no password login.
ATLAS stores each login, registration and failed login, and one **visit** for the first time each day a player
uses the site while still logged in. Calendars count logins, registrations and visits. Days with activity
(flags, answers, challenges opened) but nothing recorded, such as days before version 1.1.0, count once and
are drawn with a dotted outline.

**Filters.** Every admin page can be filtered. ATLAS's own lists (event log, user machines, question progress,
writeups, question answers, every Statistics tab, reports) have From / To date pickers and the filters that fit
them (user, challenge, IP, country, institution, status...). The platform's own pages get them too: Users and
Final flags have a search across all pages (with CSV), and every other table has a filter bar with text, a list
per column and dates. Exports from a filtered tab use the same dates.
**Pages.** Long tables (the Overview ranking, User lookup activity, report previews) are split into pages: First / Previous / numbered pages / Next / Last, a Page list to jump to any page, and Rows per page (10, 25, 50, 100, 250). Their CSV buttons export every matching row, not only the page shown.
Filters update the results as you type (after a short pause). Every filter bar also has a **Search** button, and
Enter in any filter box searches at once.
**Charts follow the dates.** When From / To are set on a Statistics tab, every chart and count on it covers that
range, and a blue note says which dates are shown:
* *Overview*: flags, answers, hints, IP addresses, the score bands and the ranking (points earned in the range).
  Users, challenges and points available stay whole-event figures.
* *Users*: counts, registrations per day (one column per day of the range), countries and institutions are for
  the users who match the filters.
* *Geolocation*: the map, countries and cities count activity in the range; profile countries count only users
  active in it.
* *IP addresses*: the dates reload the list and its counts from the server.
* *User lookup*: Activity from / to limits addresses, counts, score earned, both calendars and the activity list.
* *Solves & timing*: the calendar, solves per day and per hour, opened, wrong flags and answers per challenge.
* *Logins*: range totals replace the "today / this week" counts; the calendar, week grid and failed-login tables
  cover the range.
Without dates, charts keep their usual spans (last year, last 60 or 30 days). Reports use the same rules for
their period; rankings stay whole-event and say so.

**Times.** Exact times (with seconds and the zone) are shown in the CTF's time zone, set in Admin > ATLAS.

**Writeups.** Admin > ATLAS > Writeups lists writeups waiting for approval (and all others) with Approve and
Reject (with a note to the author) and a **Cost to read** box per writeup. Settings: Writeups tab on/off, approval on/off,
readable by solvers only or by every logged-in user, and the **cost to read a writeup before solving** (points,
0 = free). The cost of a writeup is its own cost if set, else its challenge's cost (set by an admin on the
challenge's Writeups tab), else that site default. Paying adds a negative award "Writeup: <challenge>", so it shows
in the score, the score line and the Log stream like a hint. Deleting a writeup does not give the points back.
Reviews use the platform's own ratings setting (Admin > Config > Challenges).

**Updates.** Admin > ATLAS > **Updates** shows the running version of the core CTF engine and of ATLAS and the
theme, the newer releases (checked on GitHub every 6 hours, or with **Check now**), their release notes, and
whether each core version has been tested with ATLAS (the list `TESTED_CORE` in the plugin, plus the newest
ATLAS on GitHub). Buttons: **Update the core CTF engine from X to Y** (ATLAS and the theme are updated at the
same time; an untested version needs a tick to confirm), and **Update ATLAS and theme** (the core stays).
Going back to an older core version is refused.
The update itself is done by a root service on the server, `ctfd-updater` (installed by `setup-ubuntu.sh`,
started by `ctfd-updater.path` when a request file appears). The site only writes a small request into
`/var/lib/ctfd-update/in` and reads the status and log from `/var/lib/ctfd-update/out` (mounted read-only). The
updater checks the request again (target, a real release tag, not older), backs up the database, uploads,
plugin and theme into `/var/backups/ctfd/<time>` (the newest 5 are kept), runs `setup-ubuntu.sh` with the new
version and checks the site answers. If it does not, it puts back the previous core version, plugin, theme and
database by itself. The card shows each step, the result and the full log, and keeps checking while the site
restarts.

### 4.2 Creating a lab challenge

Admin > Challenges > Create > **atlas**. The editor has tabs: **Basics**, **Description**, **Lab machine**
(template, system type and version, release date, lifetime, extensions), **Access** (port, label, web path, connection
instructions with `{ip}`, `{port}`, `{url}`), **Questions** and **Art**. Add the final flag as usual and make the
challenge visible.

### 4.3 Scoring

* The final flag scores the challenge's value, as in any CTF.
* Each question scores its own points as an award named `Q<n> · <challenge>`, so it counts on the scoreboard.
* A hint with a cost deducts its points, recorded as `Hint <n> · <challenge>`.
* Players see a challenge's full worth (flag plus questions); the stored value and the scoring do not change.
* No partial credit for tick-all-that-apply questions, no attempt limits, wrong answers cost nothing.

### 4.4 White label

Pages never show the platform's own name: "Powered by ShefLabs CTF", other mentions read "CTF", and the admin
bar shows "<event name> Admin". This is done by the plugin while pages are sent, so it survives CTFd updates.
The admin pages also use the theme's colours and the full screen width.

### 4.5 Share pages

`/plugins/atlas/share/<id>` is a public page for one challenge: picture (or a default ShefLabs card), title,
category, difficulty, points, description, and **Create a free account** / **Log in** buttons that bring the
visitor back to that challenge. Social sites read its preview tags. It never shows flags, questions, hints,
files or machines; hidden challenges are not shared. Switch it off in Admin > ATLAS > Sharing.

### 4.6 Discord

Three optional channels, each with its own webhook:

| Channel | Posts |
|---|---|
| Leaderboard | The top players or teams, on a schedule (only when it changed) or on demand |
| Player activity | Final flags (first blood marked), questions answered, hints unlocked |
| Security | Logins with IP address and browser, failed logins, registrations, password reset requests, ATLAS settings changes |

Messages are sent in the background and can never ping anyone. Admin and hidden accounts are left out of the
activity channel.

### 4.7 Reports

Admin > Statistics > Reports. Pick the results (summary, rankings, institutions and countries, challenges, flag
submissions, question answers, users, geolocation, IP addresses, logins, lab machines, event log), a period for
dated results and the formats (PDF and/or CSV). Then either **Download now**, or save the report with a
schedule (daily, weekly or monthly at an hour, UTC) and where to send it: a Discord channel (the file is
attached) and/or email addresses (through the SMTP server in Admin > Config > Email). Each run is kept for
download (the last 10 per report) with its result. **Preview** (on the form or on a saved report) shows the
tables on the page, each split into pages (page numbers, a Page list, rows per page, search), or the PDF exactly as it will be produced, before you download or save.
Optional From / To dates on the form apply to Preview and Download now. PDFs are produced by ATLAS itself (`pdf.py`), with no extra
software on the server.

---

## 5. Data ATLAS keeps

All in CTFd's database, in tables starting with `atlas_`:

| Table | Holds |
|---|---|
| `atlas_challenge` | Lab settings per challenge (template, lifetime, port, system type `platform`, `release_date`, ...) |
| `atlas_instances` | Every machine: owner, VM ID, address, status, start/running/end times, waiting period |
| `atlas_events` | The event log |
| `atlas_questions`, `atlas_answers`, `atlas_hint_links` | Questions, every answer given, hints attached to questions |
| `atlas_art` | Challenge pictures |
| `atlas_kv` | Small shared state between workers (leaderboard schedule) |
| `atlas_logins` | Every login, failed login, registration and daily visit: account, name used, IP address, country, city, browser, time |
| `atlas_writeups` | Writeups: challenge, author, title, Markdown text, link, official, status, admin note, cost (empty = the challenge's or the site default) |
| `atlas_writeup_unlocks` | Who paid to read which writeup (per user, or per team in team mode), the cost and the award that took the points |
| `atlas_favorites` | Which challenges each user marked with the heart |
| `atlas_reports`, `atlas_report_runs` | Saved reports (results, period, formats, schedule, where to send) and the files they produced |

Settings are in CTFd's `config` table with keys starting `proxmox_` (kept from the first version so upgrades
need no migration). Points are CTFd's own solves and awards.

---

## 6. Safety rules

The pool may hold other machines; ATLAS only ever stops or deletes the exact machine it created.

* Each clone carries a random instance ID in its description. Before any delete, ATLAS re-reads the machine and
  checks the VM ID, exact name, node, pool, that it is not a template, and the instance ID. If anything differs,
  nothing is touched and the row is flagged for an admin.
* VM IDs are recorded only after the hypervisor accepts the clone. One live machine per user per challenge is
  enforced by the database, plus per-user and total caps.
* Users never see VM IDs, nodes, templates or hypervisor errors. Right answers are never sent to the browser.
* Secrets (hypervisor token, Discord webhooks) are encrypted with a key derived from `SECRET_KEY` and never
  sent back to the browser; the token is scrubbed from logs.
* Share pages and Discord messages contain nothing that helps solve a challenge.

Full list: [README section 5](../README.md#5-safety-rules-built-in).

---

## 7. Where the code is

```
ctfd-customizations/
  setup-ubuntu.sh        one-command install and update
  install.sh             copies the theme and plugin into a CTFd folder
  env.example            optional HYPERVISOR_* settings
  CHANGELOG.md           what changed in each version
  docs/                  this guide and the install guide
  plugins/atlas/
    __init__.py          plugin start-up, version, table migrations, challenge type
    client.py            hypervisor API client (and the in-memory mock used by tests)
    service.py           start, stop, extend, expire, leftovers, exact-match deletes
    questions.py         questions, answers, question points, hint links
    insights.py          rankings and profile insights
    notify.py            Discord messages
    stats.py             Admin > Statistics tabs, player lookup, calendars, visits, question submissions
    geo.py               IP address -> country, city, coordinates (bundled city database)
    community.py         challenge tabs: reviews, writeups (and their costs), activity; favorites
    updates.py           Admin > ATLAS > Updates: versions, releases, update requests to the server's updater
    logstream.py         Admin > Log stream (all logs and user actions in one list)
    reports.py           report sections, PDF/CSV files, schedule, Discord and email delivery
    pdf.py               small PDF writer for reports (no extra software)
    branding.py          white label
    config.py            settings (environment > admin page > default), secret encryption
    events.py            event log
    routes.py            pages and API endpoints
    models.py            database tables
    templates/           admin page, editor tabs, share page
    assets/              player view and scripts, admin stylesheet, default share card,
                         admin-extra.js (Submissions/Statistics tabs), heatmap.js (login calendar),
                         world.json (map outline, Natural Earth, public domain)
    tests/test_atlas.py  automated tests (run against the mock hypervisor)
  updater/ctfd-updater.sh  the root updater on the server (installed by setup-ubuntu.sh as /usr/local/sbin/ctfd-updater)
  themes/sambisa/        the theme (templates, built scripts and styles, images, video;
                         static/css/typography.min.css: fonts and the main menu)
```

Run the tests from the CTFd folder: `PYTHONPATH=. pytest CTFd/plugins/atlas/tests -q`.

---

## 8. Known limits and plans

* Flags are the same for every user. Per-user flags would need ATLAS to write a flag into each clone.
* ATLAS is tested against a built-in mock hypervisor and in the browser; check it once against the real
  hypervisor before a class (README section 2.3).
* Network isolation of user machines is the hypervisor's and the network's job, not ATLAS's.
* Planned: a browser connection (Guacamole) to each user's own attack machine, created automatically.

---

## 9. Versions

The running version is shown at the top of Admin > ATLAS. Every change is recorded in
[CHANGELOG.md](../CHANGELOG.md) with its version, date and commit; the "What's new" section at the top
summarises the latest release.
