# Changelog

All changes to the ShefLabs CTF customizations (the **sambisa** theme and the **ATLAS** plugin) are listed here,
newest first. The running version is shown at the top of **Admin > ATLAS**.

Version numbers follow `MAJOR.MINOR.PATCH`. From 1.2.1 on, every set of changes gets the next patch number
(1.2.1, 1.2.2, 1.2.3, ...), so each round of work has its own version:

* **PATCH** (the last number): goes up with every release, features and fixes alike.
* **MINOR**: goes up only for a large step, chosen on purpose (the patch number then starts again at 0).
* **MAJOR**: a change that needs action when upgrading (for example a setting that must be re-entered).

Upgrading is always the usual `sudo bash setup-ubuntu.sh` unless an entry says otherwise.

Versions before 1.0.0 were numbered afterwards from the git history. Each entry names its commit so you can
see exactly what changed (`git show <commit>` in the `course` repository).

To upgrade a server to the latest version, see [docs/INSTALL.md](docs/INSTALL.md#updating).

---

## What's new in 1.2.10
* **Writeups cost points to read before solving.** Set a default cost, then a cost per challenge and per
  writeup. The score may go below 0; solving brings it back up and makes every writeup on that challenge free.
* **Updates from the admin panel.** Admin > ATLAS > Updates shows the running and newest versions of the core CTF
  engine and of ATLAS and the theme, and updates them with one click, with a backup first and an automatic
  rollback if the site does not come back.
---
## 1.2.10 (2026-12-05)
* **Added** writeup costs:
  * Admin > ATLAS > Writeups: **Cost to read a writeup before solving** (points, default 0 = free). It applies
    when "Who can read writeups" is "Every logged-in user (pays the cost before solving)".
  * On a challenge's Writeups tab, admins set a **cost for this challenge** (empty = the site default) and a
    **cost for each writeup** (empty = the challenge's). The writeups list in Admin > ATLAS also has a cost box
    per writeup.
  * A user who has not solved the challenge sees each writeup's title, author and price, and **Read it for N
    points** (after a confirmation). The points are taken once per user (per team in team mode) as a negative
    award "Writeup: <challenge>", so the score can go below 0. Solving the challenge makes every writeup on it
    free; authors and admins always read for free. Deleting a writeup does not give the points back.
  * New table `atlas_writeup_unlocks` and column `atlas_writeups.cost` (added on start).
* **Added** Admin > ATLAS > **Updates**:
  * The running version of the **core CTF engine** and of **ATLAS and the theme**, the newer releases (checked
    every 6 hours, or **Check now**), their release notes, and whether each core version was tested with ATLAS.
  * **Update the core CTF engine from X to Y** (ATLAS and the theme are updated too; an untested version needs a
    tick to confirm; going back to an older version is refused) and **Update ATLAS and theme**.
  * The status of each step, the result and the full log, and the card keeps checking while the site restarts.
* **Added** the server updater `ctfd-updater` (installed by `setup-ubuntu.sh`, started by systemd when the admin
  panel asks). It checks each request again, backs up the database, uploads, plugin and theme to
  `/var/backups/ctfd/<time>` (newest 5 kept), runs `setup-ubuntu.sh` with the new version, checks the site
  answers, and rolls back by itself if it does not. The site can only write a request file and read the status.
* **Changed** `setup-ubuntu.sh`: the core version is a release tag (default `3.8.9`, the tested one) and the
  version chosen last is remembered in `/etc/ctfd/core.env`, so a later run keeps an upgrade. It also installs
  `python3`, the updater, its systemd units and the shared folders `/var/lib/ctfd-update/in` and `out`.
Upgrade: run `sudo bash setup-ubuntu.sh` once on the server to install the updater. After that, later updates can
be started from Admin > ATLAS > Updates.
## 1.2.9 (2026-12-05), commit `2219569`
* **Added** Statistics > **Compare top N** (also linked above the Overview ranking, `/admin/statistics#compare`):
  * Pick Top 3, 5, 8, 10, 15 or 20, and optionally **Points from / to** (then the ranking and every number use
    points earned in that range).
  * **Strengths by category**: a radar with one axis per category, showing the share of that category's points
    each user earned; all users laid over each other. Point at a corner for the value.
  * **Points over time**: each user's score line (final flags and question points).
  * **Side by side**: rank, points, challenges, questions, wrong flags, flag accuracy, first bloods, hints and
    the points spent on them, average / median / fastest time to solve, days active, strongest category,
    country, institution, last solve, and the percentage for each category. The best value in each row is green
    (no colour when everyone ties).
  * **Each user**: a card with its own radar and key numbers.
  * Click a name in the legend to hide or show that user on the charts.
  * New admin endpoint `/plugins/atlas/admin/stats/compare?top=5` (or `ids=1,2,3`), with `from` / `to`.
* **Fixed** on Overview and Solves & timing, a second set of date filters appeared inside the results after the
  first search (the filter redrew itself into the results box).
Upgrade: nothing to do.
## 1.2.8 (2026-12-05), commit `360a0aa`
* **Changed** Statistics > Overview: the Top 20 card is replaced by **Ranking: every user**, full width. Every
  user who is not hidden or banned is listed (users without points come last), with rank, country,
  institution, points, challenges, questions, wrong flags, accuracy, hints, last solve and last seen.
  **Show** picks All or Top 10, 20, 50, 100 or 250; a search box finds a user, country or institution; any
  column sorts; **CSV (all rows)** exports every matching row. With From / To set it ranks by points earned in
  the range.
* **Added** pages to long tables: First / Previous / numbered pages / Next / Last, a **Page** list to jump to
  any page, and **Rows per page** (10, 25, 50, 100, 250), with "Showing 26-50 of 60". Used by the Overview
  ranking, the User lookup activity list and report previews.
* **Changed** report **Preview**: each table now holds all its rows (up to 10,000 per table, was the first 25)
  and is split into pages, with search and a CSV of all rows.
* **Added** **Activity from / to** on Statistics > User lookup (with Search and Enter). It limits the whole
  profile: IP addresses, counts, both calendars, the activity list, and the score earned in the range (shown
  next to the total). It stays set when you open another user. The separate date boxes on the activity list
  are gone.
* **Changed** a card's CSV link on a table with pages exports every row, like **CSV (all rows)**.
Upgrade: nothing to do.
## 1.2.7 (2026-12-05), commit `5db9342`
* **Added** a **Search** button (magnifier icon) and Enter-to-search to every filter: the Statistics tabs,
  Submissions (final flags and question answers), Admin > Users and the other admin tables, Notifications,
  Log stream, and the event log and writeups on Admin > ATLAS. Typing still updates the results after a short
  pause. In Logins, Enter in "Show one user" opens the first match.
* **Fixed** charts that ignored the From / To dates:
  * *Overview*: the score bands and Top 20 now use points earned in the range (they were all-time); IP
    addresses count only addresses seen in the range; "Users" shows how many were active in it.
  * *Users*: the counts, registrations chart (always the last 60 days before), countries and institutions now
    count the users matching the filters, and redraw on every change (they were drawn once).
  * *Geolocation*: profile countries count only users active in the range.
  * *IP addresses*: the dates reload the list from the server, so the counts at the top match.
  * *User lookup*: the activity dates also set the logins and activity calendars.
  * *Solves & timing*: the calendar (always the last year before), solves per day (always the last 30 days),
    opened, wrong flags and answers per challenge now cover the range.
  * *Logins*: the calendar, the week grid and the failed-login tables (always the last 30 days before) cover the
    range, and range totals replace the "today / this week" counts.
* **Fixed** reports: the Summary, Challenges, Geolocation and IP address sections now use the report period
  (they were whole-event). Rankings stay whole-event and say so in the report.
* **Changed** each chart's note names the dates it covers, e.g. "1 Nov 2026 to 30 Nov 2026".
Upgrade: nothing to do.
## 1.2.6 (2026-12-05), commit `96f5282`
* **Added** a **Release date** field (Admin > challenge > Machine tab). New challenges default to today.
  Users see it on the machine details as "Released <date>". Leave it empty to hide it.
* **Changed** the OS select into **System type and version**: free text with about 40 suggestions
  (Windows Server and desktop versions, Ubuntu, Debian, Kali, CentOS, Rocky, Alpine, SIEM such as Splunk,
  Wazuh, Elastic and Security Onion, IDS/IPS such as Suricata, Snort and Zeek, firewall and WAF, web
  application, API, database, Active Directory, Docker, Kubernetes, cloud, IoT and ICS). Several entries can be
  given, separated by commas; each one gets its own chip with a matching icon. At most 255 characters in
  total and 60 per entry; `<`, `>` and `"` are refused.
* **Changed** the machine details line: name, difficulty, then one chip per system entry; below it the
  category, topic tags (`#tag`, the difficulty tag is not repeated) and the release date. The "Challenge"
  label is removed. For lab challenges the theme no longer shows the tags again in the window header.
* **Changed** existing challenges keep working: their old OS label is shown as the system type until you edit
  it. The first system entry is still saved as the OS label for exports and older code.
* **Fixed** the release date is checked: it must be a real date (YYYY-MM-DD).
Upgrade: nothing to do. `setup-ubuntu.sh` adds the two new columns (`platform`, `release_date`) on start.
## 1.2.5 (2026-12-05), commit `3933083`

* **Added** Admin > **Log stream** (new item in the admin menu, `/plugins/atlas/admin/logs`):
  * One list, newest first, of: logins, visits and failed logins (with browser), registrations, flag
    submissions (with what was typed), question answers (with what was typed), hints unlocked, challenges opened,
    ratings and reviews, writeups, awards, notifications sent, and the ATLAS system log (machines, settings,
    reports, errors with their detail).
  * Each entry: exact time in the CTF's time zone, source, what happened, details, user (opens User lookup),
    challenge, IP address with its country (opens User lookup for that address).
  * Filters: From / To dates, user (name or email; failed logins also match the name typed), challenge, IP,
    level (warnings and errors), free-text search over everything, and a switch per source with counts.
  * **Live**: new entries appear at the top every 5 seconds (highlighted). **Load older entries** pages back.
    **Download CSV** exports the current filters (up to 50,000 entries).
  * Filters can be passed in the address, e.g. `/plugins/atlas/admin/logs?user=alice&ip=102.89.`.
* **Changed** typography across the theme: Inter with its clearer alternate glyphs, consistent line heights,
  numbers that line up in scores, tables and times, and steadier button and tab text
  (`themes/sambisa/static/css/typography.min.css`).
* **Changed** the main menu: every item has the same size, weight and icon alignment (before, sizes ranged from
  13 to 21 px), grouped under **Play** (Challenges, Ranking, Users, Teams, Notifications, pages),
  **Your account** (Profile, Your team, Settings, Admin panel, Log out / Register, Log in) and **Site**
  (Home, Title screen).

Upgrade: nothing to do.

## 1.2.4 (2026-12-05), commit `4f2c9bd`

* **Added** filters on every admin page:
  * **Admin > Users**: a "Search all users" panel across every page: registered from / to, seen since, user
    (name or email), country, institution, status (active, verified, not verified, banned, hidden) and account
    type, with results and Download CSV in place of the list until the filters are cleared.
  * **Admin > Submissions > Final flags**: "Search all final-flag submissions" across every page: from / to,
    user, challenge, category, IP, result and what was typed, with Download CSV.
  * **Every other table** in the admin pages (Challenges, Scoreboard, a user's or team's solves, fails, awards and
    IPs, and so on) gets a filter bar: text, a list for each column with few values (category, type, state...),
    and From / To dates where the table has a date column. Notifications get text and From / To filters.
  * **Admin > Statistics**: Overview (solves from / to), Users (registered from / to, user, country,
    institution, status; up to 500 matches), Geolocation (active from / to), and the Reports lists.
  * **Admin > ATLAS**: Question progress (last activity from / to) and Writeups (submitted from / to), in
    addition to the earlier event log and machine filters.
* **Changed** the challenge Activity tab: "Everyone" shows only final flags and questions answered correctly.
  In team mode teammates see each other's progress, but machine events and what someone typed are shown only to
  that person (marked with a lock). The tab says who can see what.
* **Added** setting Admin > ATLAS > **Time zone of the CTF** (for example Africa/Lagos; default UTC). Exact
  date and time with seconds and the zone are shown on the challenge tabs (Activity, Reviews, Writeups) and on the
  admin pages; the relative time ("3 hours ago") is in the tooltip.
* **Added** effects (skipped when the device asks for reduced motion): hearts burst from the heart on favorite
  (and it shrinks when removed), a wrong answer shakes its question card, a rating sends up thumbs and stars, a
  saved writeup sends off a paper plane. A right answer keeps its confetti and "+N points".

Upgrade: nothing to do. Set the time zone in Admin > ATLAS if the CTF is not on UTC.

## 1.2.3 (2026-12-05), commit `92fb040`

* **Added** report preview in Admin > Statistics > Reports:
  * **Preview** on the report form and on each saved report opens a preview panel.
  * **Tables** view: the number of tables and rows, links to each table, and each table with its first 25 rows
    (the files contain all rows).
  * **PDF** view: the PDF shown in the page exactly as it will be downloaded or sent.
  * From the panel: **Download PDF**, **Download CSV**, **Save report** (when previewing the form) and Close.
* **Added** optional **From / To** dates on the report form for Preview and Download now (they replace the
  period; saved schedules keep using the period).
* Previews are not written to the event log as exports.

Upgrade: nothing to do.

## 1.2.2 (2026-12-05), commit `94e50a3`

* **Added** tabs on the challenge page, under the machine box (lab challenges) or the title (other challenges):
  * **Play**: the challenge as before (description, questions, files); the flag box stays at the bottom.
  * **Reviews**: the platform's own challenge ratings. After solving, a user rates it (liked it / not for me) and
    can write a review; everyone sees the share who liked it and the reviews. Follows Admin > Config >
    Challenges > Challenge ratings (Public, Private: only admins see them, Disabled: the tab is hidden).
  * **Writeups**: users who solved the challenge can share a walkthrough (Markdown, optional link). An admin
    approves each one first (setting), and admins can post **official** writeups, shown first. By default only
    users who solved the challenge can read them; others see how many are waiting. Rejected writeups show the
    admin's note to the author. Markdown is cleaned of scripts before display.
  * **Activity**: "You" (or your team): opened, machine started/ready/extended/stopped, answers and wrong
    answers, wrong flags (with what was typed), hints, the solve, ratings and writeups. "Everyone": first blood,
    solves and right answers, never what anyone typed; hidden accounts left out; hidden when scores are private
    to admins.
* **Added** a **heart** (favorite) next to Share on every challenge, and a **Favorites** tab on the user's own
  profile listing them (solved or to do) with a link to each.
* **Added** filters on the admin pages:
  * Admin > ATLAS > Event log: **From / To dates**, **user or team**, **IP address** (plus level, action,
    challenge, instance and text) and **Clear filters**; the CSV download follows the filters.
  * Admin > ATLAS > User machines: started **From / To**; Question progress: filter by **user or team**.
  * Admin > ATLAS > **Writeups**: waiting / approved / not accepted, search, approve and reject.
  * Admin > Submissions > Question answers: **From / To**, **user**, **challenge**, **IP**.
  * Admin > Statistics: Logins (From / To, user, IP, what: logins, visits, registrations, failed); Solves &
    timing (From / To, challenge); IP addresses (last seen From / To); User lookup activity (From / To).
    The tab's PDF / CSV export uses the chosen dates; report downloads accept `from` and `to`.
* **Added** settings in Admin > ATLAS > Writeups: tab on/off, approval on/off, who can read (solvers or everyone).
* New tables `atlas_writeups` and `atlas_favorites` are created on start.

Upgrade: nothing to do. Ratings already given in the platform show up in the Reviews tab.

## 1.2.1 (2026-12-05), commit `c6d648e`

* **Added** reports (Admin > Statistics > **Reports**):
  * Choose any of: summary totals, rankings, institutions and countries, challenges (solves, solve rate, first
    blood, times), flag submissions, question answers, users, geolocation, IP addresses, logins and failed
    logins, lab machines, the ATLAS event log.
  * Period for dated results: last 24 hours, 7 days, 30 days or all time.
  * Formats: **PDF** (one document, A4 landscape, tables continue across pages) and/or **CSV** (one file per
    table, zipped when there are several). PDFs are made by ATLAS itself, so nothing extra is installed.
  * **Download now**, or save the report with a schedule: daily, weekly (day of week) or monthly (day 1-28) at an
    hour (UTC). Saved reports can be sent to a **Discord** channel (file attached; over 9 MB a link note is sent
    instead) and/or **emailed** to up to 20 addresses through the SMTP server in Admin > Config > Email.
  * The last 10 files per report are kept for download, with what happened on each run. Only one server worker
    runs each scheduled occurrence.
* **Added** export buttons on Admin > Statistics: **PDF** and **CSV** for the whole tab (built from the same data
  as reports), **Print** (prints the tab as shown, charts included, or saves it as PDF from the browser), and a
  **CSV** button on every table (exports it in the order it is sorted on screen).
* **Changed** the Overview tab: new charts (solves per challenge, solve rate per challenge, right and wrong flags,
  points per category, score distribution, top 20) with full labels that never overlap. The platform's original
  statistics page is kept in a closed box at the bottom.
* **Changed** Geolocation: the world map and the country, city and "profile country differs" tables are on one
  tab (the Map tab is gone; `#map` links open Geolocation). The tables sort on click.
* **Changed** wording: "student" is now "user" in all ATLAS pages, messages, the admin pages and the documents.
  The Statistics tabs say Users and User lookup. Event log entries made before this version still store
  "student" as who did it; they are shown as "user".
* **Changed** versioning: from now on every release gets the next patch number (1.2.1, 1.2.2, ...).
* New tables `atlas_reports` and `atlas_report_runs` are created on start.

Upgrade: nothing to do. To email reports, set up email in Admin > Config > Email (SMTP; the Mailgun option
cannot send attachments).

## 1.2.0 (2026-12-05), commit `eaa06fe`

* **Fixed** login calendars showing days with activity but no login. Players stay logged in for up to 7 days
  (the platform's session lifetime), so a day without a password login was counted as nothing. Now:
  * the first request of each UTC day from a player who is still logged in is stored as a **visit**
    (once per player per day, also with several server workers);
  * the calendar counts logins, registrations and visits;
  * days with activity (final flag, wrong flag, answer, challenge opened) but no login or visit recorded, for
    example before 1.1.0, count once and have a dotted outline.
* **Changed** profiles: the **Timeline** tab shows the timeline, then **Days active** (flags, wrong flags,
  answers, hints) and **Logins and visits**. Days active is shown to anyone who can see the profile (it is the
  same information as the timeline); logins and visits only to the player and admins. The separate Logins tab
  is removed (`#logins` links open Timeline). An empty timeline no longer takes up a full chart's height.
* **Added** a **Solves calendar** on Admin > Statistics > Solves & timing: final flags, questions answered, or
  both, per day for the last year.
* **Changed** Admin > Statistics > IP addresses: **By player** view (each player's addresses, countries, who
  they share a public address with, last seen) and **By address** view; every column sorts on click; filters
  for country, shared addresses and private addresses. Addresses on private networks (VPN, LAN, proxy) are no
  longer flagged as shared, because many players share them by design.
* **Added** Admin > Statistics > **Player lookup**: search by name, email, institution or IP address (or the
  start of one). Shows the account, score, addresses with location and the other accounts that used them, both
  calendars, and a sortable, filterable activity list: logins, visits, failed logins, final flags, wrong flags
  (with what was typed), answers, hints, challenges opened and lab machine events, each with its IP address and
  location. Player names and addresses anywhere in Statistics link to it.
* Admin > Statistics > Logins shows **Online today** and **Visits this week**, and lists visits.

Upgrade: nothing to do. Visits are recorded from the upgrade on; earlier days are filled in from activity.

## 1.1.0 (2026-12-05), commit `4d673e6`

* **Added** a **Question answers** tab on Admin > Submissions (all, correct, incorrect; search by player,
  challenge, question, answer or IP; pages of 50; Download CSV). CTF's own list of final flags is the first tab,
  unchanged.
* **Added** tabs on Admin > Statistics. CTF's own statistics stay as **Overview**. New tabs:
  * **Players**: players, active today/this week/30 days, solved anything, never played, verified, banned/hidden,
    registrations per day (60 days), players by profile country and by institution, newest players.
  * **Geolocation**: countries and cities players connect from (located from their IP addresses with the city
    database that ships with CTF, so no outside service is called), next to their profile country, with logins
    and failed logins per country, and players whose profile country differs from where they connect.
  * **Map**: world map shaded by players (by IP location or profile country) or logins, with city dots.
  * **IP addresses**: every address, where it is, which accounts used it (addresses shared by several accounts
    are marked), logins, failed logins, first and last seen; search and a "shared only" filter.
  * **Solves & timing**: solves per day and by hour, and per challenge: solves, players who opened it, solve
    rate, first blood, average/median/fastest time from opening to the final flag, wrong flags, question answers.
  * **Logins**: logins today/this week/30 days, failed logins, registrations, a login calendar (heatmap), a
    day-of-week by hour grid, failed logins by address and by name, latest logins with location and browser.
    Type a name to see one player.
* **Added** a **Logins** tab on players' profiles: their login calendar and a "days active" calendar (final
  flags, wrong flags, question answers). Only the player and admins see it; it is not in the rankings panel.
* **Added** the `atlas_logins` table. Every login, failed login and registration is stored with its IP address,
  country, city and browser.
* The world map outline is Natural Earth 1:110m (public domain), shipped with the plugin (`assets/world.json`).

Upgrade: nothing to do. The new table is created on start. Login history starts from the upgrade; IP addresses
and solve timings use data CTF already had.

## 1.0.0 (2026-12-05), commit `0c75e62`

First documented release.

* **Added** `docs/ATLAS.md`, the complete guide to the tool, including how it came about.
* **Added** `docs/INSTALL.md`, the step-by-step fresh install on an Ubuntu 22.04/24.04 server with one command,
  plus updating, backups and troubleshooting.
* **Added** this changelog and a version number (`__version__` in `plugins/atlas/__init__.py`), shown in
  Admin > ATLAS.
* **Changed** the README's theme notes: profiles now use tabs (they were one long page), and the test count.

No upgrade steps.

## 0.18.0 (2026-12-05), commit `7041658`

* **Profile tabs.** Profiles are split into **Insights & activity**, **Solve rate & categories** and
  **Timeline** (team pages also have **Members**). The open tab is kept in the address (`#timeline` etc.).
  The profile panel on the rankings page still shows everything at once.
* **Lab machine time is per challenge.** The Insights card said "total over 5 machines" when a player had
  started the same challenge's machine 5 times. It now reads "on 1 of 3 lab challenges"; the number of starts
  is in the tooltip.
* **N/A where a value does not apply.** Challenges without a lab machine show N/A for machine time and
  questions; times that cannot be measured yet show N/A.
* **Share button** on every challenge (X, LinkedIn, Facebook, WhatsApp, copy link, the phone's share menu).
  It links to a new public page, `/plugins/atlas/share/<id>`, with the challenge picture (or a default ShefLabs
  card), title, category, difficulty, points and description, Open Graph/Twitter tags for preview cards, and
  Register / Log in buttons. No flags, questions, hints, files or machine details. Hidden challenges and
  challenges whose name is hidden behind prerequisites are not shared. Switch: Admin > ATLAS > Sharing.
* **Discord webhooks** (Admin > ATLAS > Discord), one per channel:
  leaderboard (scheduled, default every 60 minutes, only when it changed, plus **Post now**),
  player activity (final flags with first blood, questions, hints) and
  security (logins with IP address and browser, failed logins, registrations, password reset requests,
  ATLAS settings changes). Webhook URLs are validated and stored encrypted; messages are sent in the
  background and cannot ping anyone. **Send test** per channel.

## 0.17.1 (2026-12-05), commit `dbdd98a`

* **Fixed** the tabs on the challenge edit page not working when the browser had an old copy of the editor
  script (scripts are now served from a versioned address).
* **Fixed** lab machine time: it is the time the machine was actually up (from reachable to stopped), not the
  time since the start request.
* **Fixed** profile layout and alignment; removed leftover Gravatar text; "Hall of fame (teams)" label.

## 0.17.0 (2026-12-05), commit `06115e1`

* **Rankings table** with views Hall of fame, Players, Institutions and Countries, search and sortable columns.
* **Radar** shows every category from the start and moves with question points, not only final flags.
* **Profile Insights**: rank, points, solved/started, questions, accuracy, hints, average time to solve, lab
  machine time, strongest and weakest category, and a row per challenge.

## 0.16.0 (2026-12-05), commit `896bf7c`

* **Challenge art**: a small picture per lab challenge (PNG, JPEG, GIF or WebP, up to 512 KB).
* Operating system is just **Linux** or **Windows**.
* **Tabbed challenge editor**: Basics, Description, Lab machine, Access, Questions, Art.

## 0.15.0 (2026-12-05), commit `916082c`

* **TARGET IP ADDRESS** in large bold type; identity line with art, name, difficulty and operating system.
* **How to connect** panel: VPN configuration download (uploaded by the admin) and the **SLCA Connect** attack
  box at practice.sheflabs.com.
* Questions can be answered in any order; the final flag works at any time.

## 0.14.0 (2026-12-05), commit `1c373fb`

* **White label**: no platform name on any page. "Powered by ShefLabs CTF"; other mentions read "CTF".
  Done by the plugin at run time, so it survives platform updates.

## 0.13.0 (2026-12-05), commit `cbf26d0`

* Public documentation uses generic "hypervisor" wording; product-specific steps moved to private notes.
* `HYPERVISOR_*` environment variables (the older `PROXMOX_*` names still work).
* The admin top bar shows "<event name> Admin".

## 0.12.0 (2026-12-05), commit `6ac72fa`

* Admin pages use the full screen width and the sambisa colours.

## 0.11.0 (2026-12-05), commit `2696894`

* Players never see which hypervisor runs their machine (no product name, node, VM ID or template).
* Documented private score and account visibility (scores only for logged-in users).

## 0.10.0 (2026-12-05), commit `a401ecb`

* **Hints per question**: a hint can be attached to the question it helps with.
* Labelled, colour-coded score timelines (final flag, question, hint, other award).
* Flag icon for Challenges in the menu; home page title screen with the showcase video.

## 0.9.0 (2026-12-05), commit `fe8d618`

* Icon submit buttons on the right of each answer box.
* **Question progress tracking**: "N players answering", progress bars, Admin > ATLAS > Question progress
  with CSV export.
* English only (Japanese theme text removed).

## 0.8.0 (2026-12-05), commit `37b8544`

* Sticky challenge header with the machine controls and hints.
* Challenges show their full worth (final flag plus all questions). Scoring is unchanged.

## 0.7.0 (2026-12-05), commit `8d0b988`

* Questions: bigger text, frosted panel, inline submit button, a party popper on a right answer.

## 0.6.0 (2026-12-05), commit `ff3609c`

* Extensions are **20 minutes, twice**; then a **30 minute wait** before the same challenge's machine can be
  started again. Admins never wait and can lift the wait for a user (**Allow restart**).
* Clearer start view: booting spinner and timer, buttons on one line.

## 0.5.0 (2026-12-05), commit `cb6a5f0`

* Plugin renamed to **ATLAS** (Automated Training Lab Allocation System). Existing tables and challenges are
  migrated automatically.
* Production runs several CTFd workers (sized to the server); background jobs claim each machine in the
  database so two workers never act on the same one.

## 0.4.0 (2026-12-05), commit `b76dc59`

* Plugin renamed to LabForge (an interim name).
* **Questions inside a challenge**: multiple choice, tick all that apply, typed answer; each with its own points.
* Every hint unlock is logged and named after its challenge.

## 0.3.0 (2026-12-05), commit `db74287`

* Lab challenges can show a clickable web link with a path (for example `http://<ip>/DVWA`).
* The event log scrolls inside its own box.

## 0.2.2 (2026-12-05), commits `f8dd0ef`, `9b5c75c`, `2aae820`

* Documentation of the hypervisor API token: works in the web interface, permissions go to the user as well as
  the token, and the network bridge permission is required.

## 0.2.1 (2026-12-05), commits `64255b3`, `f8e6ec7`

* `setup-ubuntu.sh` never hangs while waiting for CTFd, and keeps secrets out of the CTFd folder
  (`/etc/ctfd/secrets.env`).

## 0.2.0 (2026-12-05), commit `e1423ee`

* **One-command install** on Ubuntu (`setup-ubuntu.sh`): Docker, CTFd 3.8.9, MariaDB, Redis, nginx, the theme
  and the plugin, generated passwords, optional Cloudflare tunnel.

## 0.1.0 (2026-12-05), commit `dfe3cb6`

* First version: the sambisa theme fixed for CTFd 3.8, and the lab machine plugin (one machine or container per
  user, cloned from a hypervisor template, with a monitor, an event log and exact-match deletes).
