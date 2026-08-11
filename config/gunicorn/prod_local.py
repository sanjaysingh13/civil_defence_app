"""Gunicorn config for production settings on a local machine.

Foreground process, logs to stdout/stderr, no /var log or PID paths.
Use instead of prod.py on macOS or when tunneling (e.g. Cloudflare).
"""

# os/sys first: on Darwin we must set the fork-safety env var before anything
# else in this process can initialize Apple's Objective-C / Foundation runtime.
# Gunicorn masters fork() workers; if ObjC was already initialized (often via a
# background thread), macOS aborts the child and Gunicorn misreports it as
# "Perhaps out of memory?" / SIGKILL. See production_server.md troubleshooting.
import os
import sys
from pathlib import Path

if sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")

# Gunicorn loads this file before the WSGI app. ``config.wsgi`` only does
# ``setdefault(..., "config.settings.production")``, so a shell or IDE that
# exports ``DJANGO_SETTINGS_MODULE=config.settings.local`` (matching
# ``manage.py``) would otherwise keep local settings — e.g. console email
# instead of Brevo. This config is explicitly for production settings.
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.production"

# Loopback HTTP cannot use ``__Secure-*`` CSRF cookies. Default on so POSTs work at
# http://127.0.0.1:8000. To force ``__Secure-*`` cookies, export
# ``DJANGO_INSECURE_LOCAL_COOKIES=False`` in the shell before starting Gunicorn; then
# use only https://your-domain in the browser.
os.environ.setdefault("DJANGO_INSECURE_LOCAL_COOKIES", "True")

# With production settings, DEBUG is False so Django does not mount /media/; this
# makes Gunicorn serve volunteer uploads from MEDIA_ROOT (filesystem storage only).
os.environ.setdefault("DJANGO_SERVE_LOCAL_MEDIA", "True")

# Project root is the parent of the config/ package (directory that contains manage.py).
_root = Path(__file__).resolve().parent.parent.parent
_run_dir = _root / "run"
_run_dir.mkdir(parents=True, exist_ok=True)

wsgi_app = "config.wsgi:application"
# Local tunnel / prod-settings runs: keep a fixed count (not cpu_count*2+1 from
# prod.py) so a laptop does not spawn a huge worker farm. Raise if you need more
# concurrent request capacity while tunneling.
workers = 6
bind = "127.0.0.1:8000"
accesslog = "-"
errorlog = "-"
capture_output = False
daemon = False
pidfile = str(_run_dir / "gunicorn.pid")
# Never set preload_app = True on macOS: it loads the app in the master before
# fork and makes Objective-C fork-safety crashes much more likely.
