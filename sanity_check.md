# Sanity Check – Local Server Recovery

When the local machine crashes or is rebooted, verify the following before troubleshooting anything else.

## 1. Enable Loading of the `.env` File

```bash
export DJANGO_READ_DOT_ENV_FILE=True
```

Without this, Django may start with missing configuration and fail in unexpected ways.

---

## 2. Start the Correct PostgreSQL Version

This project currently uses **PostgreSQL 16**, **not PostgreSQL 18**.

Check the version:

```bash
psql --version
```

If necessary, start PostgreSQL 16:

```bash
brew services start postgresql@16
```

Verify that the server is running before starting the application.

---

## 3. Start the Cloudflare Tunnel

Use the named tunnel:

```bash
cloudflared tunnel run civildefencewb
```

Confirm that the tunnel connects successfully and the application is reachable from the public URL.

---

## 4. Final Checks

- `DJANGO_READ_DOT_ENV_FILE=True` is set.
- PostgreSQL 16 is running.
- Django/Gunicorn starts without errors.
- `cloudflared tunnel run civildefencewb` is connected.
- The public site is accessible.
