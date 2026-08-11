"""
Tests for Showcase models, public views, and Django admin permissions.

Covers:
  - Showcase.save() title / published_at defaults
  - ShowcaseSpecialMention.clean() exactly-one person rule
  - Anonymous public latest / detail / neighbor navigation
  - Unpublished showcases hidden from the public site
  - ShowcaseAdmin permission gates (Admin+staff only)
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.admin.sites import AdminSite
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from civil_defence_app.incidents.admin import ShowcaseAdmin
from civil_defence_app.incidents.admin import _user_may_manage_showcase
from civil_defence_app.incidents.models import IncidentMedia
from civil_defence_app.incidents.models import Showcase
from civil_defence_app.incidents.models import ShowcaseSpecialMention

from .factories import AdminUserFactory
from .factories import IncidentFactory
from .factories import ShowcaseFactory
from .factories import ShowcaseSpecialMentionFactory
from .factories import SoiFactory
from .factories import UICUserFactory
from .factories import VolunteerFactory

pytestmark = pytest.mark.django_db


# ─────────────────────────────────────────────────────────────────────────────
# MODEL TESTS
# ─────────────────────────────────────────────────────────────────────────────


class TestShowcaseModel:
    """Unit tests for Showcase persistence helpers."""

    def test_save_fills_blank_title_from_incident(self):
        """
        When title is left blank, save() copies Incident.title so the public
        page always has a headline without forcing editors to retype it.
        """
        incident = IncidentFactory.create(title="River Rescue at Dawn")
        showcase = Showcase(
            incident=incident,
            title="",
            description="Curated story.",
            is_published=True,
        )
        showcase.save()
        assert showcase.title == "River Rescue at Dawn"
        assert showcase.published_at is not None

    def test_save_preserves_explicit_title(self):
        """An editor-supplied title must not be overwritten by Incident.title."""
        incident = IncidentFactory.create(title="Raw incident title")
        showcase = ShowcaseFactory.create(
            incident=incident,
            title="Polished public headline",
            description="Story.",
        )
        assert showcase.title == "Polished public headline"

    def test_published_queryset_excludes_drafts(self):
        """Unpublished rows must not appear in the public queryset helper."""
        live = ShowcaseFactory.create(is_published=True, title="Live")
        ShowcaseFactory.create(is_published=False, title="Draft")
        pks = set(Showcase.published_queryset().values_list("pk", flat=True))
        assert live.pk in pks
        assert pks == {live.pk}


class TestShowcaseSpecialMentionModel:
    """Validation and display helpers for special mentions."""

    def test_clean_requires_exactly_one_person(self):
        """
        clean() rejects both-empty and both-set combinations.

        Django admin calls full_clean() before saving inlines, so this is the
        gate that forces editors to pick Volunteer XOR SOI.
        """
        showcase = ShowcaseFactory.create()
        empty = ShowcaseSpecialMention(
            showcase=showcase,
            volunteer=None,
            soi=None,
            rank="Volunteer",
            commendation="Helped.",
        )
        with pytest.raises(ValidationError):
            empty.full_clean()

        both = ShowcaseSpecialMention(
            showcase=showcase,
            volunteer=VolunteerFactory.create(),
            soi=SoiFactory.create(),
            rank="Mixed",
            commendation="Helped.",
        )
        with pytest.raises(ValidationError):
            both.full_clean()

    def test_volunteer_mention_helpers(self):
        """person_name / person_kind / avatar resolve from the Volunteer FK."""
        volunteer = VolunteerFactory.create(name="Asha Roy")
        mention = ShowcaseSpecialMentionFactory.create(
            volunteer=volunteer,
            soi=None,
            rank="Volunteer",
            commendation="Led the boat team.",
        )
        mention.full_clean()
        assert mention.person_name == "Asha Roy"
        assert mention.person_kind == "Volunteer"
        assert mention.avatar is None

    def test_soi_mention_helpers(self):
        """person_name / person_kind resolve from the SOI FK when volunteer is null."""
        soi = SoiFactory.create(name="Rina Das")
        mention = ShowcaseSpecialMentionFactory.create(
            volunteer=None,
            soi=soi,
            rank="SOI",
            commendation="Coordinated the unit response.",
        )
        mention.full_clean()
        assert mention.person_name == "Rina Das"
        assert mention.person_kind == "SOI"


# ─────────────────────────────────────────────────────────────────────────────
# ADMIN PERMISSION TESTS
# ─────────────────────────────────────────────────────────────────────────────


class TestShowcaseAdminPermissions:
    """Showcase CRUD in Django admin is Admin-role (or superuser) only."""

    def test_helper_allows_admin_staff_and_superuser(self):
        admin = AdminUserFactory.create(is_staff=True, is_superuser=False)
        assert _user_may_manage_showcase(admin) is True

        superuser = AdminUserFactory.create(is_staff=True, is_superuser=True)
        assert _user_may_manage_showcase(superuser) is True

    def test_helper_rejects_uic_staff_and_non_staff_admin_role(self):
        """
        UIC with is_staff must not manage Showcases; Admin role without staff
        also fails (they could not reach admin URLs anyway).
        """
        uic = UICUserFactory.create(is_staff=True)
        assert _user_may_manage_showcase(uic) is False

        admin_no_staff = AdminUserFactory.create(is_staff=False)
        assert _user_may_manage_showcase(admin_no_staff) is False

    def test_model_admin_permissions_match_helper(self):
        """ShowcaseAdmin.has_*_permission delegates to the same Admin gate."""
        site = AdminSite()
        model_admin = ShowcaseAdmin(Showcase, site)
        rf = RequestFactory()

        admin = AdminUserFactory.create(is_staff=True)
        uic = UICUserFactory.create(is_staff=True)

        admin_req = rf.get("/admin/")
        admin_req.user = admin
        uic_req = rf.get("/admin/")
        uic_req.user = uic

        assert model_admin.has_add_permission(admin_req) is True
        assert model_admin.has_change_permission(admin_req) is True
        assert model_admin.has_delete_permission(admin_req) is True
        assert model_admin.has_module_permission(admin_req) is True

        assert model_admin.has_add_permission(uic_req) is False
        assert model_admin.has_change_permission(uic_req) is False
        assert model_admin.has_delete_permission(uic_req) is False
        assert model_admin.has_module_permission(uic_req) is False


# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC VIEW TESTS
# ─────────────────────────────────────────────────────────────────────────────


class TestShowcasePublicViews:
    """Anonymous citizens can view published Showcases without signing up."""

    LATEST_URL = reverse("incidents:showcase-latest")

    def test_anonymous_latest_empty_state(self):
        """With no published Showcase, the latest URL still returns HTTP 200."""
        response = Client().get(self.LATEST_URL)
        assert response.status_code == 200
        assert b"No featured incident yet" in response.content

    def test_anonymous_latest_shows_newest_published(self):
        """
        /showcase/ must feature the newest published_at row and ignore drafts.
        """
        older = ShowcaseFactory.create(
            title="Older Story",
            published_at=timezone.now() - timedelta(days=5),
        )
        newest = ShowcaseFactory.create(
            title="Newest Story",
            published_at=timezone.now() - timedelta(days=1),
        )
        ShowcaseFactory.create(
            title="Hidden Draft",
            is_published=False,
            published_at=timezone.now(),
        )

        response = Client().get(self.LATEST_URL)
        assert response.status_code == 200
        body = response.content.decode()
        assert "Newest Story" in body
        assert response.context["showcase"].pk == newest.pk
        assert response.context["is_latest"] is True
        assert response.context["older_showcase"].pk == older.pk
        assert response.context["newer_showcase"] is None
        # Draft must not appear as the featured Showcase.
        assert "Hidden Draft" not in body

    def test_detail_404_for_unpublished(self):
        """Guessing a draft pk must not expose unpublished content."""
        draft = ShowcaseFactory.create(is_published=False, title="Secret")
        url = reverse("incidents:showcase-detail", kwargs={"pk": draft.pk})
        response = Client().get(url)
        assert response.status_code == 404

    def test_detail_neighbors_and_mentions_render(self):
        """
        Detail page shows curated description, rank, commendation, and arrows.
        """
        older = ShowcaseFactory.create(
            title="Flood 2024",
            published_at=timezone.now() - timedelta(days=10),
        )
        current = ShowcaseFactory.create(
            title="Cyclone Response",
            description="A refined public narrative.",
            published_at=timezone.now() - timedelta(days=3),
        )
        newer = ShowcaseFactory.create(
            title="Train Rescue",
            published_at=timezone.now() - timedelta(days=1),
        )
        ShowcaseSpecialMentionFactory.create(
            showcase=current,
            volunteer=VolunteerFactory.create(name="Kamal Sen"),
            rank="Team Leader",
            commendation="Pulled survivors from the water.",
        )
        ShowcaseSpecialMentionFactory.create(
            showcase=current,
            volunteer=None,
            soi=SoiFactory.create(name="Priya Ghosh"),
            rank="SOI",
            commendation="Directed the ground team.",
            sort_order=1,
        )

        url = reverse("incidents:showcase-detail", kwargs={"pk": current.pk})
        response = Client().get(url)
        assert response.status_code == 200
        body = response.content.decode()
        assert "Cyclone Response" in body
        assert "A refined public narrative." in body
        assert "Kamal Sen" in body
        assert "Team Leader" in body
        assert "Pulled survivors from the water." in body
        assert "Priya Ghosh" in body
        assert "SOI" in body
        assert response.context["older_showcase"].pk == older.pk
        assert response.context["newer_showcase"].pk == newer.pk
        # Older arrow links to the previous Showcase detail URL.
        assert reverse("incidents:showcase-detail", kwargs={"pk": older.pk}) in body

    def test_media_from_incident_appears_in_carousel(self):
        """
        Public page auto-includes all IncidentMedia — no separate Showcase media.
        """
        incident = IncidentFactory.create(title="Media Incident")
        showcase = ShowcaseFactory.create(
            incident=incident,
            title="Media Showcase",
            published_at=timezone.now(),
        )
        # Tiny valid-looking JPEG bytes are unnecessary for FileField storage;
        # SimpleUploadedFile is enough for .url and is_image extension checks.
        upload = SimpleUploadedFile(
            "scene.jpg",
            b"fake-image-bytes",
            content_type="image/jpeg",
        )
        IncidentMedia.objects.create(
            incident=incident,
            file=upload,
            caption="Rescue boat",
        )

        response = Client().get(self.LATEST_URL)
        assert response.status_code == 200
        assert response.context["showcase"].pk == showcase.pk
        assert len(response.context["media_list"]) == 1
        body = response.content.decode()
        assert "showcaseMediaCarousel" in body
        assert "Rescue boat" in body

    def test_nav_link_visible_on_home_for_anonymous(self):
        """Base navbar includes a Showcase link reachable without login."""
        response = Client().get(reverse("home"))
        assert response.status_code == 200
        assert reverse("incidents:showcase-latest") in response.content.decode()
