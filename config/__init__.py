"""Project configuration package.

Celery is not imported here on purpose: importing ``config`` (for example when
Gunicorn loads ``config.gunicorn.prod_local``) must not start Celery or other
background work in the master process before ``fork()``. On macOS that pattern
triggers Objective-C fork-safety crashes in workers.

Use ``celery -A config.celery_app`` (see README / production_server.md).
"""
