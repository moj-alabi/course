# Installing ShefLabs CTF on a fresh Ubuntu server

This guide takes a new, empty Ubuntu server to a running CTF with the sambisa theme and ATLAS, using one
command. The server can be a virtual machine on your own hypervisor, a container, or a VPS from a provider.

Time needed: about 15 minutes, most of it waiting for the first build.

## 1. What you need

* **A server** running Ubuntu **22.04** or **24.04** (64-bit), freshly installed, with internet access.
  * For a class of up to about 30 users at once: 2 vCPU, 2 GB RAM, 20 GB disk.
  * For 50 or more users at once: 4 vCPU, 4 GB RAM, 30 GB disk.
  * A virtual machine is the simplest choice. A container also works, but Docker inside a container needs the
    container features *nesting* and *keyctl* turned on (the script tells you if they are missing).
  * Give it a fixed address (static IP or a DHCP reservation).
* **Network reach** from this server to the hypervisor's API, so ATLAS can create user machines.
  Keep the CTF server off the user machines' network: users reach the CTF over the web and their lab
  machines over the VPN (or the SLCA Connect attack box), and must not reach the hypervisor itself.
* **A user with sudo** on the server, and SSH access to it.
* Optional: a **Cloudflare tunnel token** if the CTF should be reachable on a public name through Cloudflare.
  Without one, the CTF listens on port 80 of the server and you put your own proxy or tunnel in front of it.
* On the hypervisor, before users use ATLAS: a pool, an API token and machine templates. See section 2 of the
  [README](../README.md#2-prepare-the-hypervisor).

## 2. Create the server

On your hypervisor (or VPS provider), create a VM with the size above from the Ubuntu 22.04/24.04 server image,
with a user that can `sudo`, and start it. If the hypervisor supports a guest agent, install it in the VM
(`sudo apt install qemu-guest-agent`) so the hypervisor can show the VM's address.

Then log in to it over SSH.

## 3. Install with one command

```bash
curl -fsSL https://raw.githubusercontent.com/moj-alabi/course/main/ctfd-customizations/setup-ubuntu.sh -o setup-ubuntu.sh && sudo bash setup-ubuntu.sh
```

The script:

1. asks for a Cloudflare tunnel token (press Enter to skip);
2. installs Docker from Docker's official repository and checks that it can run containers;
3. downloads CTFd 3.8.9 to `/opt/ctfd` and copies the sambisa theme and the ATLAS plugin into it;
4. generates the `SECRET_KEY` and database passwords into `/etc/ctfd/secrets.env` (root only);
5. picks the number of CTF worker processes from the CPU cores and RAM (2 to 4);
6. builds and starts CTFd, MariaDB, Redis and nginx, and waits until the site answers;
7. installs the Cloudflare tunnel if you gave a token;
8. prints the address to open and the next steps.

If anything fails it shows the relevant logs and stops. Fix the cause and run the same command again: it is safe
to repeat, and data and secrets are kept.

### Without questions (for automation)

Set the tunnel token in advance, or set it empty to skip the question:

```bash
curl -fsSL https://raw.githubusercontent.com/moj-alabi/course/main/ctfd-customizations/setup-ubuntu.sh -o setup-ubuntu.sh
sudo CLOUDFLARE_TUNNEL_TOKEN= bash setup-ubuntu.sh                  # no tunnel
sudo CLOUDFLARE_TUNNEL_TOKEN='eyJh...' bash setup-ubuntu.sh         # with a tunnel
```

Other options, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `CTFD_WORKERS` | 2 to 4, from CPU and RAM | Number of CTF worker processes. Saved and reused on later runs. |
| `CTFD_PORT` | `80` | Port nginx listens on. |
| `CTFD_BIND` | `127.0.0.1` with a tunnel on this server, otherwise `0.0.0.0` | Address nginx listens on. |
| `CTFD_DIR` | `/opt/ctfd` | Install folder. |
| `CTFD_REF` | the version chosen last (saved in `/etc/ctfd/core.env`, also by Admin > ATLAS > Updates), or the tested 3.8.9 if that is newer | Version of the core CTF engine (a release tag such as `3.8.9`). Usually set from Admin > ATLAS > Updates instead. |
| `CUSTOM_REPO` | `https://github.com/moj-alabi/course.git` | Where the theme and plugin come from. |

## 4. First-time setup in the browser

1. Open the address the script printed (your Cloudflare name, or `http://<server-ip>/`).
2. Complete the setup page: event name, admin account, and so on. **Leave the theme as "core"** during setup;
   the sambisa theme cannot draw the setup page.
3. **Admin > Config > Theme**: choose **sambisa**.
4. **Admin > Config > Visibility**: set **Score Visibility** and **Account Visibility** to **Private**, so
   scores and accounts are only shown to logged-in users.
5. **Admin > Config > Accounts**: turn on email verification and, if your users share an email domain,
   restrict registration to it. The registration page is public.
6. **Admin > ATLAS**: enter the hypervisor URL, API token ID and secret, press
   **Test connection and load pools**, pick the pool and press **Save settings**. For a hypervisor with its own
   certificate authority, copy its CA certificate to `/etc/ctfd/ca/hypervisor-ca.pem` on the server and enter
   that path as the CA bundle.
7. Still in Admin > ATLAS: upload the **VPN configuration file**, check the **SLCA Connect** address, and,
   if you want them, paste the **Discord** webhooks and press **Send test**.
   To email scheduled reports, set up an SMTP server in **Admin > Config > Email**, then create the reports in
   **Admin > Statistics > Reports**.
8. Create a test challenge of type **atlas**, log in as a test user and press **Start machine**.
   See section 2.3 of the [README](../README.md#23-check-it-works-before-a-class).

## Updating

**From the admin panel (easiest).** Admin > ATLAS > **Updates** shows the running versions and the newer ones.
Press **Update the core CTF engine from X to Y**, or **Update ATLAS and theme**. The server's updater (installed
by `setup-ubuntu.sh` since ATLAS 1.2.10; run the command below once to get it) backs up the database, uploads,
plugin and theme to `/var/backups/ctfd/<time>`, installs, and checks the site answers. If it does not, it puts
the previous version and the backup back by itself. The card shows each step and the log; on the server,
`sudo journalctl -u ctfd-updater` shows the same. The core version you choose is remembered, so a later manual
run of the script keeps it.

**On the server.** Run the same command again:

```bash
curl -fsSL https://raw.githubusercontent.com/moj-alabi/course/main/ctfd-customizations/setup-ubuntu.sh -o setup-ubuntu.sh && sudo bash setup-ubuntu.sh
```

It fetches the latest theme and plugin from the repository, rebuilds and restarts CTFd. Data, settings and
secrets are kept, and the plugin upgrades its own tables on start. Check the version at the top of
**Admin > ATLAS** and read the [changelog](../CHANGELOG.md) for anything to do after upgrading.
Players' browsers pick up new scripts automatically.

Update outside class time: running machines keep running, but the site is unavailable for a minute or two
during the restart.

## Backups

Everything that matters is in two places:

* `/opt/ctfd/.data` (the database, uploaded files, logs)
* `/etc/ctfd/secrets.env` (`SECRET_KEY` and database passwords; without the same `SECRET_KEY`, saved hypervisor
  and Discord secrets cannot be read)

A consistent copy (the site is down for about a minute):

```bash
cd /opt/ctfd
sudo docker compose stop
sudo tar czf /root/ctf-backup-$(date +%F).tar.gz /opt/ctfd/.data /etc/ctfd
sudo docker compose start
```

Store the file somewhere other than the server. It contains secrets: keep it private.

Each update from Admin > ATLAS > Updates also makes its own backup in `/var/backups/ctfd/<time>/`
(`database.sql.gz`, `uploads.tar.gz`, `custom.tar.gz` with the plugin and theme, `versions.env`); the newest 5 are
kept. To put one back by hand:
```bash
cd /opt/ctfd
sudo docker compose stop ctfd
gunzip -c /var/backups/ctfd/<time>/database.sql.gz | sudo docker compose exec -T db sh -c 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD"'
sudo docker compose start ctfd
```

To restore on a fresh server: run the install command once, then `sudo docker compose stop` in `/opt/ctfd`,
unpack the backup over `/opt/ctfd/.data` and `/etc/ctfd` (`sudo tar xzf ctf-backup-....tar.gz -C /`), run the
install command again, and the site comes back with all data.

## Everyday commands

Run in `/opt/ctfd`:

| Command | What it does |
|---|---|
| `sudo docker compose ps` | Status of the containers |
| `sudo docker compose logs -f ctfd` | Live CTF log, including ATLAS events |
| `sudo docker compose restart ctfd` | Restart the CTF |
| `sudo bash ~/setup-ubuntu.sh` | Update (data kept); or use Admin > ATLAS > Updates |
| `sudo journalctl -u ctfd-updater` | What the last update from the admin panel did |

## Troubleshooting

| Problem | What to do |
|---|---|
| "Docker cannot start containers inside this container" | The server is a container without *nesting* and *keyctl*. Turn them on in the hypervisor, reboot the container, run the script again. |
| "Port 80 is already used" | Another web server is running. Stop it (`sudo systemctl disable --now apache2 nginx`) or run with `CTFD_PORT=8080`. |
| The script stops with "CTFd is not answering" | Read the logs it printed. Low memory (under 1.5 GB) is the most common cause. |
| "Test connection" in Admin > ATLAS fails | Check the server can reach the hypervisor API (`curl -k https://<hypervisor>:<port>/`), the token ID and secret, and the CA bundle path. |
| Test connection works but finds no pools | The token or its user lacks permission on the pool. See README section 2.2. |
| Logs or Discord show the proxy's IP, not the player's | `REVERSE_PROXY=true` is set by the script. If another proxy sits in front, make sure it passes `X-Forwarded-For`. |
| Share previews show no picture | The CTF must be reachable on its public address; social sites fetch the picture from there. |
