# Sanity Check – Local Server Recovery

When the local machine crashes or is rebooted, verify the following before troubleshooting anything else.

## 1. Enable Loading of the `.env` File

```bash
export DJANGO_READ_DOT_ENV_FILE=True
```

Without this, Django may start with missing configuration and fail in unexpected ways.

---

## 2. Start the Correct PostgreSQL Version

This project uses **PostgreSQL 18** (Homebrew `postgresql@18`). PostgreSQL 16 is
not installed; the `civil_defence_app` database lives in `/usr/local/var/postgresql@18`.

Check the version:

```bash
psql --version
```

If necessary, start PostgreSQL 18:

```bash
brew services start postgresql@18
pg_isready
```

Verify that the server is running before starting the application.

---

## 3. Check Gunicorn and the Cloudflare Tunnel (launchd)

Gunicorn and the tunnel run as launchd user agents. They start at login and are
restarted automatically if they crash, so you normally do not start them by hand.

| Service | Plist | Log |
|---|---|---|
| Gunicorn | `~/Library/LaunchAgents/org.civildefencewb.gunicorn.plist` | `~/Library/Logs/civildefence/gunicorn.log` |
| Tunnel (`civildefencewb`) | `~/Library/LaunchAgents/org.civildefencewb.tunnel.plist` | `~/Library/Logs/civildefence/tunnel.log` |

The Gunicorn plist sets `DJANGO_READ_DOT_ENV_FILE=True` itself, so step 1 is only
needed for manual commands such as `manage.py`.

Check that both are running:

```bash
launchctl list | grep civildefencewb
```

Each line should show a PID in the first column. A `-` there means the service is
not running; the middle column is the last exit status.

Check the logs:

```bash
tail -20 ~/Library/Logs/civildefence/gunicorn.log   # expect "Listening at: http://127.0.0.1:8000"
grep "Registered tunnel connection" ~/Library/Logs/civildefence/tunnel.log | tail -4
```

Restart a service (for example after code changes or a crash loop):

```bash
launchctl kickstart -k gui/$(id -u)/org.civildefencewb.gunicorn
launchctl kickstart -k gui/$(id -u)/org.civildefencewb.tunnel
```

If a service is missing from `launchctl list`, load it again:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.civildefencewb.gunicorn.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.civildefencewb.tunnel.plist
```

To stop a service: `launchctl bootout gui/$(id -u)/org.civildefencewb.gunicorn`
(or `.tunnel`). Do not also start Gunicorn or `cloudflared` by hand while the
services are loaded, because a second Gunicorn will fail to bind port 8000.

Notes:

- Gunicorn runs from `.venv/bin/gunicorn`, not `uv run`. After dependency changes,
  run `uv sync`, then restart Gunicorn.
- The services start at **login**, not at boot. If the machine reboots to the login
  screen, the site stays down until someone logs in.

---

## 4. Final Checks

- PostgreSQL 18 is running (`pg_isready`).
- Redis is running (`brew services list | grep redis`).
- `launchctl list | grep civildefencewb` shows a PID for both services.
- `gunicorn.log` shows no errors after "Listening at: http://127.0.0.1:8000".
- `tunnel.log` shows registered tunnel connections.
- The public site returns 200:

  ```bash
  curl -s -o /dev/null -w "%{http_code}\n" https://civildefencewb.org
  ```
