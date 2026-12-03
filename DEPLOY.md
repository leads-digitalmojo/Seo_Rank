# Deploying Dhrona SEO

This guide is for the person who sets up and updates the production server. It takes
about an hour the first time. After that, an update is one command.

**How it fits together.** One Ubuntu server runs five containers with Docker Compose:

| Container | What it does |
|---|---|
| caddy | HTTPS (certificates are automatic) and routing |
| web | The Next.js app |
| api | The FastAPI backend |
| worker | Background jobs: site audits, rank checks, sweepers |
| redis | The job queue |

The database and logins live in Supabase, and files live in S3. The server holds no
data that cannot be rebuilt, except its settings file, `infra/.env`.

**Deploy files are not in git.** By team decision, `infra/docker-compose.yml`,
`infra/Caddyfile` and `infra/.env.example` stay out of this public repository. Whoever
deploys needs copies of them in `infra/` on their own machine. Get them from the team's
private store, and keep them there when they change. `make deploy` copies the first two
to the server on every deploy.

## 1. What you need

- A server with Ubuntu 24.04. Recommended: 4 vCPU, 8 GB RAM, 80 GB disk. 4 GB RAM is the
  minimum, and the setup adds swap on small servers.
- A domain name with an A record pointing at the server's IP address.
- A non-root user on the server that you log in to with an SSH key and that can use `sudo`.
- On your machine: `git`, `gh` (logged in), `ssh`, and the three deploy files in `infra/`.

## 2. Set up the server (once)

```
ssh <user>@<server>
sudo git clone https://github.com/leads-digitalmojo/Seo_Rank.git /opt/dhrona-seo
sudo bash /opt/dhrona-seo/scripts/server-setup.sh <user>
```

The setup script does the following:

- installs Docker;
- opens only ports 22, 80 and 443;
- turns on fail2ban and automatic security updates;
- blocks the crawler from private addresses and from the server itself;
- installs the nightly backup job;
- if your user has an SSH key, turns off password and root logins.

It prints `PASS`, `FAIL` and `NOTE` lines.

**Before you close the session, open a second terminal and check that you can still log
in.** Then log out and back in, so your user is in the `docker` group.

## 3. Supabase and email settings

In Supabase, go to Authentication, then URL Configuration:

- Site URL: `https://<domain>`
- Redirect URLs: add `https://<domain>/**`

Without these, Google sign-in and invite links send people back to localhost.

ZeptoMail: the sending domain must be verified, as it already is for local development.

## 4. Settings file (`infra/.env`)

On your machine, follow these steps.

1. Copy `infra/.env.example` to `infra/.env`. Git ignores it.
2. Fill it in. Most values are the same as in your local `.env`. These change for production:

   | Setting | Value |
   |---|---|
   | `DOMAIN` | The host name, without `https://` |
   | `APP_ENV` | `production` |
   | `APP_BASE_URL` | `https://<domain>` |
   | `CORS_ALLOWED_ORIGINS` | `https://<domain>` |
   | `API_BASE_URL` | `https://<domain>/api` |
   | `APP_ENCRYPTION_KEY` | Generate it with `openssl rand -hex 32`. The API will not start without it. |
   | `REDIS_PASSWORD` | Generate it with `openssl rand -hex 32`. Put the same value inside `REDIS_URL`. |
   | `OPS_ALERT_EMAIL` | Who gets failure emails |
   | `DATABASE_URL_DIRECT` | The Supabase **session pooler** (port 5432 on the `pooler.supabase.com` host). Not `db.<project>.supabase.co`: the containers cannot reach that address. |

   `API_BASE_URL` must end in `/api`. It is built into the web app, so after you change
   it you must deploy again.
3. Copy it to the server once, and keep a copy in the team password manager:

   ```
   scp infra/.env <user>@<server>:/opt/dhrona-seo/infra/.env
   ssh <user>@<server> chmod 600 /opt/dhrona-seo/infra/.env
   ```

The deploy never creates, copies or prints this file. To change a setting, edit the file
on the server, or copy a new version over it, then run `make deploy` again.

## 5. Deploy

On your machine, from the repository:

```
make deploy HOST=<user>@<server>
```

It refuses to run if you have uncommitted changes, if your commit is not pushed to
`main`, or if CI has not passed for that commit. Otherwise it:

1. copies the compose file and Caddyfile to the server;
2. builds the images;
3. runs the database migrations;
4. restarts the containers;
5. checks the setup.

Every check should print `PASS`:

- every container is running;
- `https://<domain>/health` reports ok;
- the crawler can reach the internet but not cloud metadata, the server, or private
  addresses;
- the nightly backup job is installed. Until you finish step 7, a `NOTE` line says
  backups are not configured yet.

On the first deploy, the HTTPS check can take up to a minute and a half while Caddy gets
the certificate.

Open `https://<domain>`, sign in, and add the first real project.

## 6. Uptime monitor

Add a free uptime monitor, such as UptimeRobot or Better Stack. It should check
`https://<domain>/health` every 5 minutes and alert when the page does not contain `"ok"`.

Also turn on weekly snapshots in your VPS provider's panel.

## 7. Backups to Google Drive

Every night at 02:30 UTC, the server:

1. dumps the database, including logins;
2. encrypts the dump;
3. uploads it to Google Drive;
4. deletes copies older than 14 days.

Only the team's private key can decrypt a dump, and that key is never on the server. If
a backup fails, `OPS_ALERT_EMAIL` gets an email.

On your machine (macOS commands shown):

1. **Encryption key.**

   ```
   brew install age rclone postgresql@17
   age-keygen -o dhrona-backup-age-key.txt
   ```

   This prints `Public key: age1...`. Put that public key in `infra/.env` as
   `BACKUP_AGE_RECIPIENT`, then copy the `.env` to the server again (step 4). Store
   `dhrona-backup-age-key.txt` in the team password manager. **Without it, no backup can
   be restored.**
2. **Google Drive access.** Run `rclone config` and answer:
   - `n` (new remote), name: `gdrive`, storage type: `drive`;
   - leave the client id and secret empty;
   - scope: `drive.file`, which only gives access to files rclone creates;
   - accept the defaults for the rest, and sign in with the Google account that should
     hold the backups.
3. **Put the Drive token on the server.** It is a secret: never paste it into chat or
   commit it.

   ```
   rclone config file          # shows where your rclone.conf is
   scp <that path> <user>@<server>:/opt/dhrona-seo/infra/rclone/rclone.conf
   ssh <user>@<server> chmod 600 /opt/dhrona-seo/infra/rclone/rclone.conf
   ```

   If your rclone.conf has other remotes, copy only the `[gdrive]` section.
4. **Run a backup now** and check that it ends with `backup done`:

   ```
   ssh <user>@<server>
   cd /opt/dhrona-seo/infra && docker compose --profile tools run --rm backup
   ```

5. **Restore drill.** Do this now and then once a month. On your machine, with a local
   Postgres running:

   ```
   make backup-drill KEY=/path/to/dhrona-backup-age-key.txt
   ```

   It restores the newest backup into a throwaway local database, prints row counts next
   to the live ones, and ends with `PASS`. **Backups count as working only after a drill
   passes.**

## Updates

1. Merge to `main`.
2. Wait for CI to pass.
3. Run `make deploy HOST=<user>@<server>`.

Migrations run before the new API starts, so keep each migration compatible with the
previous release.

To roll back, `git revert` the bad commit, push, wait for CI, and deploy.

## When something is wrong

| What you see | What to do |
|---|---|
| Any problem | `ssh` in, then `cd /opt/dhrona-seo/infra`. Use `docker compose ps` and `docker compose logs --tail 100 <api or worker or web or caddy>`. |
| `/health` says `degraded` | The database or Redis is unreachable. Check `DATABASE_URL` and `REDIS_URL` in `infra/.env`. |
| No certificate | Check that the A record points at the server and that ports 80 and 443 are open. Caddy logs explain the rest. |
| Sign-in returns to localhost | Fix the Supabase URL Configuration (step 3). |
| The web app calls the wrong API | `API_BASE_URL` is wrong. Fix it, then deploy again (it is built into the app). |
| "Job failed" emails | `docker compose logs worker`. Audits resume on retry and never pay twice for a Lighthouse page. |
| "Backup failed" email | `tail -50 /var/log/dhrona-backup.log` on the server. |
| You need to re-run the checks | `bash /opt/dhrona-seo/scripts/server-check.sh` |
