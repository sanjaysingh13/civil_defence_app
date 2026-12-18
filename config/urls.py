from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include
from django.urls import path
from django.urls import re_path
from django.views import defaults as default_views
from django.views.generic import TemplateView
from django.views.static import serve
from drf_spectacular.views import SpectacularAPIView
from drf_spectacular.views import SpectacularSwaggerView
from rest_framework.authtoken.views import obtain_auth_token


def _local_media_urlpatterns():
    """
    ``static(MEDIA_URL, …)`` only registers /media/ when DEBUG is True, so
    Gunicorn + production settings would 404 volunteer PDFs on disk.  When
    ``DJANGO_SERVE_LOCAL_MEDIA`` is set (see ``config/gunicorn/prod_local.py``)
    and ``MEDIA_URL`` is a site-relative path (not S3), serve files from
    ``MEDIA_ROOT`` with ``django.views.static.serve``.
    """
    if settings.DEBUG:
        return []
    if not getattr(settings, "DJANGO_SERVE_LOCAL_MEDIA", False):
        return []
    media_url = settings.MEDIA_URL
    if not media_url.startswith("/"):
        return []
    prefix = "/".join(segment for segment in media_url.split("/") if segment)
    if not prefix:
        return []
    return [
        re_path(
            rf"^{prefix}/(?P<path>.*)$",
            serve,
            {"document_root": settings.MEDIA_ROOT},
        ),
    ]


urlpatterns = [
    path("", TemplateView.as_view(template_name="pages/home.html"), name="home"),
    path(
        "about/",
        TemplateView.as_view(template_name="pages/about.html"),
        name="about",
    ),
    # Django Admin, use {% url 'admin:index' %}
    path(settings.ADMIN_URL, admin.site.urls),
    # User management
    path("users/", include("civil_defence_app.users.urls", namespace="users")),
    path(
        "equipment/", include("civil_defence_app.equipment.urls", namespace="equipment")
    ),
    path("fleet/", include("civil_defence_app.fleet.urls", namespace="fleet")),
    path(
        "incident/", include("civil_defence_app.incidents.urls", namespace="incidents")
    ),
    path(
        "bandobust/",
        include("civil_defence_app.bandobust.urls", namespace="bandobust"),
    ),
    path(
        "personnel/", include("civil_defence_app.personnel.urls", namespace="personnel")
    ),
    path("units/", include("civil_defence_app.units.urls", namespace="units")),
    path("training/", include("civil_defence_app.training.urls", namespace="training")),
    path("accounts/", include("allauth.urls")),
    # Your stuff: custom urls includes go here
    # ...
    # Media files (DEBUG True), or Gunicorn + DJANGO_SERVE_LOCAL_MEDIA (see above)
    *static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT),
    *_local_media_urlpatterns(),
]

# API URLS
urlpatterns += [
    # API base url
    path("api/", include("config.api_router")),
    # DRF auth token
    path("api/auth-token/", obtain_auth_token, name="obtain_auth_token"),
    path("api/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="api-schema"),
        name="api-docs",
    ),
]

if settings.DEBUG:
    # This allows the error pages to be debugged during development, just visit
    # these url in browser to see how these error pages look like.
    urlpatterns += [
        path(
            "400/",
            default_views.bad_request,
            kwargs={"exception": Exception("Bad Request!")},
        ),
        path(
            "403/",
            default_views.permission_denied,
            kwargs={"exception": Exception("Permission Denied")},
        ),
        path(
            "404/",
            default_views.page_not_found,
            kwargs={"exception": Exception("Page not Found")},
        ),
        path("500/", default_views.server_error),
    ]
    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar

        urlpatterns = [
            path("__debug__/", include(debug_toolbar.urls)),
            *urlpatterns,
        ]
