"""
Tests for training/views.py — programme list/detail, instance list/detail,
coverage summaries, and web workflows (programme + batch creation, volunteer search).
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from civil_defence_app.incidents.tests.factories import AdminUserFactory
from civil_defence_app.incidents.tests.factories import SoiFactory
from civil_defence_app.incidents.tests.factories import UICUserFactory
from civil_defence_app.incidents.tests.factories import UnitFactory
from civil_defence_app.incidents.tests.factories import VolunteerFactory
from civil_defence_app.training.models import TrainingAttendance
from civil_defence_app.training.models import TrainingSoiAttendance
from civil_defence_app.users.models import User
from civil_defence_app.users.models import UserRole

from .factories import TrainingFactory
from .factories import TrainingInstanceFactory

pytestmark = pytest.mark.django_db


def _login(user) -> Client:
    c = Client()
    c.login(username=user.username, password="testpass123")
    return c


# ─────────────────────────────────────────────────────────────────────────────
# TRAINING LIST VIEW
# ─────────────────────────────────────────────────────────────────────────────

class TestTrainingListView:
    url = reverse("training:training-list")

    def test_unauthenticated_redirects(self):
        """Anonymous visitors must be redirected to the login page."""
        response = Client().get(self.url)
        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_authenticated_gets_200(self):
        """Any logged-in user may view the training list."""
        uic = UICUserFactory.create()
        response = _login(uic).get(self.url)
        assert response.status_code == 200

    def test_programme_name_appears_in_list(self):
        """
        Training programmes saved to the database must appear in the HTML
        so users can browse the catalogue.
        """
        uic = UICUserFactory.create()
        training = TrainingFactory.create(name="Aapda Mitra Advanced Course")
        response = _login(uic).get(self.url)
        assert training.name in response.content.decode()

    def test_programme_name_links_to_detail(self):
        """Programme names on the list must link to the programme detail page."""
        uic = UICUserFactory.create()
        training = TrainingFactory.create(name="Linkable Programme")
        response = _login(uic).get(self.url)
        detail_url = reverse("training:training-detail", kwargs={"pk": training.pk})
        assert detail_url in response.content.decode()

    def test_admin_instance_count_is_global(self):
        """Admins see batch counts across all organising units."""
        admin = AdminUserFactory.create()
        training = TrainingFactory.create()
        TrainingInstanceFactory.create(training=training)
        TrainingInstanceFactory.create(training=training)
        response = _login(admin).get(self.url)
        qs = response.context["trainings"]
        this = next(t for t in qs if t.pk == training.pk)
        assert this.instance_count == 2

    def test_uic_instance_count_is_scoped_to_own_unit(self):
        """UICs see instance_count only for batches organised by their unit."""
        unit = UnitFactory.create()
        other_unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        training = TrainingFactory.create()
        TrainingInstanceFactory.create(training=training, unit=unit)
        TrainingInstanceFactory.create(training=training, unit=other_unit)
        response = _login(uic).get(self.url)
        qs = response.context["trainings"]
        this = next(t for t in qs if t.pk == training.pk)
        assert this.instance_count == 1

    def test_context_has_trainings(self):
        """The 'trainings' context variable must be present."""
        uic = UICUserFactory.create()
        response = _login(uic).get(self.url)
        assert "trainings" in response.context

    def test_volunteer_role_sees_global_instance_counts(self):
        """
        Users who are not Admin and not UIC (e.g. VOLUNTEER) use the fallback
        queryset: full statewide instance counts for the catalogue.
        """
        vol_user = User.objects.create_user(username="vol_list", password="testpass123")
        vol_user.role = UserRole.VOLUNTEER
        vol_user.save()
        training = TrainingFactory.create()
        TrainingInstanceFactory.create(training=training)
        TrainingInstanceFactory.create(training=training)
        response = _login(vol_user).get(self.url)
        qs = response.context["trainings"]
        this = next(t for t in qs if t.pk == training.pk)
        assert this.instance_count == 2


# ─────────────────────────────────────────────────────────────────────────────
# TRAINING PROGRAMME CREATE (Admin only)
# ─────────────────────────────────────────────────────────────────────────────

class TestTrainingProgrammeCreateView:
    url = reverse("training:training-programme-create")

    def test_admin_gets_200(self):
        admin = AdminUserFactory.create()
        r = _login(admin).get(self.url)
        assert r.status_code == 200

    def test_uic_gets_403(self):
        uic = UICUserFactory.create()
        r = _login(uic).get(self.url)
        assert r.status_code == 403

    def test_post_creates_programme(self):
        admin = AdminUserFactory.create()
        # Formset management fields are required whenever the create template
        # posts TrainingSyllabusItemFormSet alongside the programme form.
        r = _login(admin).post(
            self.url,
            {
                "name": "Web-created programme",
                "training_type": "BASIC",
                "description": "From test",
                "objective": "Build rescue skills",
                "eligibility": "Active volunteers",
                "duration": "5 days",
                "syllabus-TOTAL_FORMS": "3",
                "syllabus-INITIAL_FORMS": "0",
                "syllabus-MIN_NUM_FORMS": "0",
                "syllabus-MAX_NUM_FORMS": "1000",
                "syllabus-0-sl_no": "1",
                "syllabus-0-subject": "Introduction",
                "syllabus-0-period_type": "Theory",
                "syllabus-0-number_of_periods": "2",
                "syllabus-0-sort_order": "0",
                "syllabus-1-sl_no": "",
                "syllabus-1-subject": "",
                "syllabus-1-period_type": "",
                "syllabus-1-number_of_periods": "",
                "syllabus-1-sort_order": "0",
                "syllabus-2-sl_no": "",
                "syllabus-2-subject": "",
                "syllabus-2-period_type": "",
                "syllabus-2-number_of_periods": "",
                "syllabus-2-sort_order": "0",
            },
        )
        assert r.status_code == 302
        from civil_defence_app.training.models import Training
        from civil_defence_app.training.models import TrainingSyllabusItem

        programme = Training.objects.get(name="Web-created programme")
        assert programme.objective == "Build rescue skills"
        assert programme.eligibility == "Active volunteers"
        assert programme.duration == "5 days"
        items = list(TrainingSyllabusItem.objects.filter(training=programme))
        assert len(items) == 1
        assert items[0].subject == "Introduction"
        assert items[0].period_type == "Theory"


# ─────────────────────────────────────────────────────────────────────────────
# TRAINING PROGRAMME EDIT (Admin only)
# ─────────────────────────────────────────────────────────────────────────────

class TestTrainingProgrammeUpdateView:

    def test_admin_gets_200(self):
        admin = AdminUserFactory.create()
        training = TrainingFactory.create()
        url = reverse("training:training-programme-edit", kwargs={"pk": training.pk})
        r = _login(admin).get(url)
        assert r.status_code == 200

    def test_uic_gets_403(self):
        uic = UICUserFactory.create()
        training = TrainingFactory.create()
        url = reverse("training:training-programme-edit", kwargs={"pk": training.pk})
        r = _login(uic).get(url)
        assert r.status_code == 403

    def test_post_updates_details_and_syllabus(self):
        admin = AdminUserFactory.create()
        training = TrainingFactory.create(name="Editable Programme")
        url = reverse("training:training-programme-edit", kwargs={"pk": training.pk})
        r = _login(admin).post(
            url,
            {
                "name": "Editable Programme",
                "training_type": "ADVANCED",
                "description": "Updated",
                "objective": "Advanced rescue",
                "eligibility": "Basic trained",
                "duration": "10 days",
                "syllabus-TOTAL_FORMS": "1",
                "syllabus-INITIAL_FORMS": "0",
                "syllabus-MIN_NUM_FORMS": "0",
                "syllabus-MAX_NUM_FORMS": "1000",
                "syllabus-0-sl_no": "1",
                "syllabus-0-subject": "Rope work",
                "syllabus-0-period_type": "Prac",
                "syllabus-0-number_of_periods": "4",
                "syllabus-0-sort_order": "0",
            },
        )
        assert r.status_code == 302
        training.refresh_from_db()
        assert training.objective == "Advanced rescue"
        assert training.duration == "10 days"
        assert training.syllabus_items.count() == 1
        assert training.syllabus_items.first().subject == "Rope work"


# ─────────────────────────────────────────────────────────────────────────────
# TRAINING INSTANCE CREATE + VOLUNTEER SEARCH
# ─────────────────────────────────────────────────────────────────────────────

class TestTrainingInstanceCreateView:
    url = reverse("training:training-instance-create")

    def test_get_form_renders_with_is_admin_in_context(self):
        """GET must run get_context_data (is_admin flag for template branching)."""
        admin = AdminUserFactory.create()
        r = _login(admin).get(self.url)
        assert r.status_code == 200
        assert r.context["is_admin"] is True

    def test_uic_get_renders_is_admin_false(self):
        uic = UICUserFactory.create()
        r = _login(uic).get(self.url)
        assert r.status_code == 200
        assert r.context["is_admin"] is False

    def test_volunteer_user_gets_403(self):
        vol_user = User.objects.create_user(username="volonly", password="testpass123")
        vol_user.role = UserRole.VOLUNTEER
        vol_user.save()
        r = _login(vol_user).get(self.url)
        assert r.status_code == 403

    def test_uic_post_creates_batch_and_attendance(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        training = TrainingFactory.create()
        vol = VolunteerFactory.create(unit=unit, name="Searchable Volunteer")
        client = _login(uic)
        r = client.post(
            self.url,
            {
                "training": training.pk,
                "location": "Community Hall",
                "start_date": "2026-03-01",
                "end_date": "2026-03-05",
                "volunteers": [vol.pk],
            },
        )
        assert r.status_code == 302
        att = TrainingAttendance.objects.get(volunteer=vol)
        inst = att.training_instance
        assert inst.unit_id == unit.pk
        assert inst.location == "Community Hall"
        # Audit: who enrolled this trainee must be the UIC who submitted.
        assert att.enrolled_by_id == uic.pk

    def test_uic_post_enrols_soi_alongside_volunteers(self):
        """Optional SOI enrolment creates TrainingSoiAttendance on the same batch."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        training = TrainingFactory.create()
        vol = VolunteerFactory.create(unit=unit, name="Trainee Vol")
        soi = SoiFactory.create(unit=unit, name="Trainee Soi")
        r = _login(uic).post(
            self.url,
            {
                "training": training.pk,
                "volunteers": [vol.pk],
                "sois": [soi.pk],
            },
        )
        assert r.status_code == 302
        vol_att = TrainingAttendance.objects.get(volunteer=vol)
        soi_att = TrainingSoiAttendance.objects.get(soi=soi)
        assert soi_att.training_instance_id == vol_att.training_instance_id
        assert soi_att.enrolled_by_id == uic.pk

    def test_uic_cannot_enrol_foreign_soi(self):
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit_a)
        training = TrainingFactory.create()
        vol = VolunteerFactory.create(unit=unit_a)
        foreign = SoiFactory.create(unit=unit_b)
        r = _login(uic).post(
            self.url,
            {
                "training": training.pk,
                "volunteers": [vol.pk],
                "sois": [foreign.pk],
            },
        )
        assert r.status_code == 200
        assert not TrainingSoiAttendance.objects.filter(soi=foreign).exists()

    def test_uic_may_enrol_descendant_unit_volunteer(self):
        """Parent HQ UIC managed tree includes child-unit volunteers."""
        hq = UnitFactory.create(name="Training HQ")
        child = UnitFactory.create(name="Training Child", parent=hq)
        uic = UICUserFactory.create(unit=hq)
        training = TrainingFactory.create()
        vol = VolunteerFactory.create(unit=child, name="Child Trainee")
        r = _login(uic).post(
            self.url,
            {
                "training": training.pk,
                "volunteers": [vol.pk],
            },
        )
        assert r.status_code == 302
        att = TrainingAttendance.objects.get(volunteer=vol)
        assert att.training_instance.unit_id == hq.pk
        assert att.enrolled_by_id == uic.pk

    def test_uic_cannot_enrol_unrelated_unit_volunteer(self):
        unit = UnitFactory.create()
        other = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        training = TrainingFactory.create()
        foreign = VolunteerFactory.create(unit=other)
        r = _login(uic).post(
            self.url,
            {
                "training": training.pk,
                "volunteers": [foreign.pk],
            },
        )
        assert r.status_code == 200
        assert not TrainingAttendance.objects.filter(volunteer=foreign).exists()

    def test_admin_post_creates_batch_for_selected_unit(self):
        admin = AdminUserFactory.create()
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        training = TrainingFactory.create()
        vol_b = VolunteerFactory.create(unit=unit_b)
        client = _login(admin)
        r = client.post(
            self.url,
            {
                "training": training.pk,
                "unit": unit_b.pk,
                "location": "State HQ",
                "volunteers": [vol_b.pk],
            },
        )
        assert r.status_code == 302
        inst = TrainingAttendance.objects.get(volunteer=vol_b).training_instance
        assert inst.unit_id == unit_b.pk


class TestVolunteerSearchView:
    url = reverse("training:volunteer-search")

    def test_empty_query_returns_empty_json(self):
        """GET without q or q= whitespace hits early JsonResponse (no DB filter)."""
        uic = UICUserFactory.create()
        r = _login(uic).get(self.url, {"q": ""})
        assert r.status_code == 200
        assert r.json() == {"results": []}

    def test_volunteer_role_gets_403_json(self):
        """Authenticated volunteer cannot use staff autocomplete — JSON 403."""
        vol_user = User.objects.create_user(username="volsearch", password="testpass123")
        vol_user.role = UserRole.VOLUNTEER
        vol_user.save()
        r = _login(vol_user).get(self.url, {"q": "x"})
        assert r.status_code == 403
        assert r.json()["detail"] == "forbidden"

    def test_anonymous_redirects(self):
        r = Client().get(self.url, {"q": "ab"})
        assert r.status_code == 302

    def test_uic_search_scoped_to_unit(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        VolunteerFactory.create(unit=unit, name="UniqueAlphaNameXYZ")
        VolunteerFactory.create(name="UniqueBetaNameZZZ")
        r = _login(uic).get(self.url, {"q": "UniqueAlpha"})
        assert r.status_code == 200
        data = r.json()
        labels = " ".join(x["label"] for x in data["results"])
        assert "UniqueAlphaNameXYZ" in labels
        assert "UniqueBetaNameZZZ" not in labels

    def test_uic_search_includes_descendant_unit(self):
        hq = UnitFactory.create(name="Search Train HQ")
        child = UnitFactory.create(name="Search Train Child", parent=hq)
        uic = UICUserFactory.create(unit=hq)
        VolunteerFactory.create(unit=child, name="TrainDescendantQQQ")
        r = _login(uic).get(self.url, {"q": "TrainDescendant"})
        assert r.status_code == 200
        labels = " ".join(x["label"] for x in r.json()["results"])
        assert "TrainDescendantQQQ" in labels

    def test_admin_search_sees_all_units(self):
        admin = AdminUserFactory.create()
        ua = UnitFactory.create()
        ub = UnitFactory.create()
        va = VolunteerFactory.create(unit=ua, name="GammaAllUnitsA")
        VolunteerFactory.create(unit=ub, name="GammaAllUnitsB")
        r = _login(admin).get(self.url, {"q": "GammaAllUnits"})
        assert r.status_code == 200
        ids = {x["id"] for x in r.json()["results"]}
        assert va.pk in ids


# ─────────────────────────────────────────────────────────────────────────────
# TRAINING DETAIL VIEW
# ─────────────────────────────────────────────────────────────────────────────

class TestTrainingDetailView:

    def test_authenticated_gets_200(self):
        """Any logged-in user may view a training programme detail page."""
        uic = UICUserFactory.create()
        training = TrainingFactory.create()
        url = reverse("training:training-detail", kwargs={"pk": training.pk})
        response = _login(uic).get(url)
        assert response.status_code == 200

    def test_nonexistent_pk_returns_404(self):
        """Non-existent training PK must return HTTP 404."""
        uic = UICUserFactory.create()
        url = reverse("training:training-detail", kwargs={"pk": 999999})
        response = _login(uic).get(url)
        assert response.status_code == 404

    def test_shows_objective_eligibility_duration_and_syllabus(self):
        """Detail page must render the new programme detail fields and syllabus."""
        from civil_defence_app.training.models import TrainingSyllabusItem

        uic = UICUserFactory.create()
        training = TrainingFactory.create(
            name="Detail Rich Programme",
            objective="Learn first aid",
            eligibility="All CD volunteers",
            duration="3 days",
        )
        TrainingSyllabusItem.objects.create(
            training=training,
            sl_no="1",
            subject="CPR",
            period_type="Theory",
            number_of_periods="2",
            sort_order=0,
        )
        url = reverse("training:training-detail", kwargs={"pk": training.pk})
        html = _login(uic).get(url).content.decode()
        assert "Learn first aid" in html
        assert "All CD volunteers" in html
        assert "3 days" in html
        assert "CPR" in html
        assert "Theory" in html

    def test_admin_sees_edit_button(self):
        admin = AdminUserFactory.create()
        training = TrainingFactory.create()
        url = reverse("training:training-detail", kwargs={"pk": training.pk})
        html = _login(admin).get(url).content.decode()
        edit_url = reverse("training:training-programme-edit", kwargs={"pk": training.pk})
        assert edit_url in html

    def test_uic_does_not_see_edit_button(self):
        uic = UICUserFactory.create()
        training = TrainingFactory.create()
        url = reverse("training:training-detail", kwargs={"pk": training.pk})
        html = _login(uic).get(url).content.decode()
        edit_url = reverse("training:training-programme-edit", kwargs={"pk": training.pk})
        assert edit_url not in html


# ─────────────────────────────────────────────────────────────────────────────
# TRAINING INSTANCE LIST VIEW
# ─────────────────────────────────────────────────────────────────────────────

class TestTrainingInstanceListView:
    url = reverse("training:instance-list")

    def test_unauthenticated_redirects(self):
        """Anonymous visitors must be redirected to login."""
        response = Client().get(self.url)
        assert response.status_code == 302

    def test_authenticated_gets_200(self):
        """Any logged-in user may view the instance list."""
        uic = UICUserFactory.create()
        response = _login(uic).get(self.url)
        assert response.status_code == 200

    def test_instance_location_appears_when_same_unit_as_uic(self):
        """
        A UIC only sees batches for their unit; the location must appear when
        the instance belongs to that unit.
        """
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        TrainingInstanceFactory.create(
            unit=unit,
            location="Circuit House Alipurduar",
        )
        response = _login(uic).get(self.url)
        assert "Circuit House Alipurduar" in response.content.decode()

    def test_filter_by_training_programme_admin(self):
        """
        ?training=<pk> must show only instances of that specific programme
        (admin sees all units).
        """
        admin = AdminUserFactory.create()
        training_a = TrainingFactory.create()
        training_b = TrainingFactory.create()
        inst_a = TrainingInstanceFactory.create(training=training_a, location="Venue A")
        TrainingInstanceFactory.create(training=training_b, location="Venue B")
        response = _login(admin).get(self.url, {"training": training_a.pk})
        content = response.content.decode()
        assert inst_a.location in content
        assert "Venue B" not in content

    def test_filter_by_unit_admin(self):
        """
        ?unit=<pk> must show only instances organised by that unit (admin only).
        """
        admin = AdminUserFactory.create()
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        inst_a = TrainingInstanceFactory.create(unit=unit_a, location="Alpha Venue")
        TrainingInstanceFactory.create(unit=unit_b, location="Beta Venue")
        response = _login(admin).get(self.url, {"unit": unit_a.pk})
        content = response.content.decode()
        assert inst_a.location in content
        assert "Beta Venue" not in content

    def test_uic_sees_only_own_unit_batches(self):
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit_a)
        TrainingInstanceFactory.create(unit=unit_a, location="Our Batch")
        TrainingInstanceFactory.create(unit=unit_b, location="Other Batch")
        response = _login(uic).get(self.url)
        content = response.content.decode()
        assert "Our Batch" in content
        assert "Other Batch" not in content

    def test_context_has_filter_data(self):
        """
        The template needs `trainings` and `units` in context to populate
        the filter dropdowns correctly.
        """
        uic = UICUserFactory.create()
        response = _login(uic).get(self.url)
        assert "trainings" in response.context
        assert "units" in response.context


# ─────────────────────────────────────────────────────────────────────────────
# TRAINING INSTANCE DETAIL VIEW
# ─────────────────────────────────────────────────────────────────────────────

class TestTrainingInstanceDetailView:

    def test_authenticated_gets_200(self):
        """Any logged-in user may view a training instance detail page."""
        uic = UICUserFactory.create()
        instance = TrainingInstanceFactory.create()
        url = reverse("training:instance-detail", kwargs={"pk": instance.pk})
        response = _login(uic).get(url)
        assert response.status_code == 200

    def test_nonexistent_pk_returns_404(self):
        """Non-existent instance PK must return HTTP 404."""
        uic = UICUserFactory.create()
        url = reverse("training:instance-detail", kwargs={"pk": 999999})
        response = _login(uic).get(url)
        assert response.status_code == 404

    def test_attendance_table_shows_enrolled_by(self):
        """Batch detail must show who enrolled each trainee (assignment audit)."""
        uic = UICUserFactory.create(name="Enroller UIC Name")
        instance = TrainingInstanceFactory.create(unit=uic.unit)
        vol = VolunteerFactory.create(unit=uic.unit, name="Trainee Shown")
        TrainingAttendance.objects.create(
            volunteer=vol,
            training_instance=instance,
            enrolled_by=uic,
        )
        url = reverse("training:instance-detail", kwargs={"pk": instance.pk})
        html = _login(uic).get(url).content.decode()
        assert "Trainee Shown" in html
        assert "Enroller UIC Name" in html
        assert "Enrolled by" in html

    def test_carousel_shows_photographs(self, settings, tmp_path):
        """Batch detail must render a Bootstrap carousel when photos exist."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        from civil_defence_app.training.models import TrainingInstancePhoto

        settings.MEDIA_ROOT = tmp_path
        uic = UICUserFactory.create()
        instance = TrainingInstanceFactory.create(unit=uic.unit)
        # Tiny valid 1x1 PNG so ImageField validation passes in tests.
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
            b"\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00"
            b"\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18"
            b"\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        TrainingInstancePhoto.objects.create(
            training_instance=instance,
            image=SimpleUploadedFile("t.png", png, content_type="image/png"),
            caption="Drill",
        )
        url = reverse("training:instance-detail", kwargs={"pk": instance.pk})
        html = _login(uic).get(url).content.decode()
        assert "carousel" in html.lower() or "Drill" in html


class TestTrainingInstanceUpdateView:
    """Edit batch dates/metadata and add/remove enrolled trainees."""

    def test_detail_shows_edit_button_for_owning_uic(self):
        uic = UICUserFactory.create()
        instance = TrainingInstanceFactory.create(unit=uic.unit)
        url = reverse("training:instance-detail", kwargs={"pk": instance.pk})
        html = _login(uic).get(url).content.decode()
        assert reverse("training:instance-edit", kwargs={"pk": instance.pk}) in html
        assert "Edit batch" in html

    def test_uic_cannot_edit_other_unit_batch(self):
        unit_a = UnitFactory.create()
        unit_b = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit_a)
        instance = TrainingInstanceFactory.create(unit=unit_b)
        url = reverse("training:instance-edit", kwargs={"pk": instance.pk})
        assert _login(uic).get(url).status_code == 403

    def test_admin_can_set_dates(self):
        from datetime import date

        admin = AdminUserFactory.create()
        instance = TrainingInstanceFactory.create(
            start_date=None,
            end_date=None,
        )
        # Edit form requires at least one volunteer (same as create).
        vol = VolunteerFactory.create(unit=instance.unit)
        TrainingAttendance.objects.create(
            volunteer=vol,
            training_instance=instance,
            enrolled_by=admin,
        )
        url = reverse("training:instance-edit", kwargs={"pk": instance.pk})
        r = _login(admin).post(
            url,
            {
                "training": instance.training_id,
                "unit": instance.unit_id or "",
                "batch_no": instance.batch_no or "",
                "location": instance.location or "",
                "start_date": "2016-02-15",
                "end_date": "2016-02-19",
                "instructor": "",
                "notes": "",
                "volunteers": [vol.pk],
            },
        )
        assert r.status_code == 302
        instance.refresh_from_db()
        assert instance.start_date == date(2016, 2, 15)
        assert instance.end_date == date(2016, 2, 19)

    def test_edit_get_shows_enrolled_volunteer_in_hidden_select(self):
        """GET edit page pre-fills the volunteers multi-select for chip UI."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        instance = TrainingInstanceFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit, name="Already Enrolled")
        TrainingAttendance.objects.create(
            volunteer=vol,
            training_instance=instance,
            enrolled_by=uic,
        )
        url = reverse("training:instance-edit", kwargs={"pk": instance.pk})
        html = _login(uic).get(url).content.decode()
        assert 'id="id_volunteers"' in html
        assert f'value="{vol.pk}"' in html
        assert "Already Enrolled" in html
        assert 'id="id_volunteers_autocomplete"' in html

    def test_uic_can_add_and_remove_volunteers_on_edit(self):
        """POST edit syncs attendance: keep A, drop B, add C; preserve enrolled_by on A."""
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        other_enroller = AdminUserFactory.create()
        instance = TrainingInstanceFactory.create(unit=unit)
        vol_keep = VolunteerFactory.create(unit=unit, name="Keep Me")
        vol_drop = VolunteerFactory.create(unit=unit, name="Drop Me")
        vol_add = VolunteerFactory.create(unit=unit, name="Add Me")
        TrainingAttendance.objects.create(
            volunteer=vol_keep,
            training_instance=instance,
            enrolled_by=other_enroller,
        )
        TrainingAttendance.objects.create(
            volunteer=vol_drop,
            training_instance=instance,
            enrolled_by=other_enroller,
        )
        url = reverse("training:instance-edit", kwargs={"pk": instance.pk})
        r = _login(uic).post(
            url,
            {
                "training": instance.training_id,
                "batch_no": "",
                "location": instance.location or "",
                "start_date": "",
                "end_date": "",
                "instructor": "",
                "notes": "",
                "volunteers": [vol_keep.pk, vol_add.pk],
            },
        )
        assert r.status_code == 302
        assert set(
            TrainingAttendance.objects.filter(
                training_instance=instance,
            ).values_list("volunteer_id", flat=True),
        ) == {vol_keep.pk, vol_add.pk}
        # Existing row kept — enrolled_by must not be overwritten.
        keep_att = TrainingAttendance.objects.get(
            training_instance=instance,
            volunteer=vol_keep,
        )
        assert keep_att.enrolled_by_id == other_enroller.pk
        # New row audited to the editor.
        add_att = TrainingAttendance.objects.get(
            training_instance=instance,
            volunteer=vol_add,
        )
        assert add_att.enrolled_by_id == uic.pk

    def test_uic_can_add_and_remove_sois_on_edit(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        instance = TrainingInstanceFactory.create(unit=unit)
        vol = VolunteerFactory.create(unit=unit)
        soi_keep = SoiFactory.create(unit=unit, name="Keep Soi")
        soi_drop = SoiFactory.create(unit=unit, name="Drop Soi")
        soi_add = SoiFactory.create(unit=unit, name="Add Soi")
        TrainingAttendance.objects.create(
            volunteer=vol,
            training_instance=instance,
            enrolled_by=uic,
        )
        TrainingSoiAttendance.objects.create(
            soi=soi_keep,
            training_instance=instance,
            enrolled_by=uic,
        )
        TrainingSoiAttendance.objects.create(
            soi=soi_drop,
            training_instance=instance,
            enrolled_by=uic,
        )
        url = reverse("training:instance-edit", kwargs={"pk": instance.pk})
        r = _login(uic).post(
            url,
            {
                "training": instance.training_id,
                "batch_no": "",
                "location": "",
                "start_date": "",
                "end_date": "",
                "instructor": "",
                "notes": "",
                "volunteers": [vol.pk],
                "sois": [soi_keep.pk, soi_add.pk],
            },
        )
        assert r.status_code == 302
        assert set(
            TrainingSoiAttendance.objects.filter(
                training_instance=instance,
            ).values_list("soi_id", flat=True),
        ) == {soi_keep.pk, soi_add.pk}


# ─────────────────────────────────────────────────────────────────────────────
# TRAINING INSTANCE PHOTO MANAGE (Admin / own-unit UIC)
# ─────────────────────────────────────────────────────────────────────────────

class TestTrainingInstancePhotoManageView:
    """Upload and delete photographs for a training batch on the website."""

    # Tiny PNG used across upload tests (ImageField requires a real image).
    _PNG = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f"
        b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    def test_admin_gets_200(self):
        admin = AdminUserFactory.create()
        instance = TrainingInstanceFactory.create()
        url = reverse("training:instance-photo-manage", kwargs={"pk": instance.pk})
        assert _login(admin).get(url).status_code == 200

    def test_uic_own_unit_gets_200(self):
        unit = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        instance = TrainingInstanceFactory.create(unit=unit)
        url = reverse("training:instance-photo-manage", kwargs={"pk": instance.pk})
        assert _login(uic).get(url).status_code == 200

    def test_uic_other_unit_gets_403(self):
        unit = UnitFactory.create()
        other = UnitFactory.create()
        uic = UICUserFactory.create(unit=unit)
        instance = TrainingInstanceFactory.create(unit=other)
        url = reverse("training:instance-photo-manage", kwargs={"pk": instance.pk})
        assert _login(uic).get(url).status_code == 403

    def test_upload_creates_photo(self, settings, tmp_path):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from civil_defence_app.training.models import TrainingInstancePhoto

        settings.MEDIA_ROOT = tmp_path
        admin = AdminUserFactory.create()
        instance = TrainingInstanceFactory.create()
        url = reverse("training:instance-photo-manage", kwargs={"pk": instance.pk})
        fake = SimpleUploadedFile("batch.png", self._PNG, content_type="image/png")
        r = _login(admin).post(
            url,
            {
                "action": "upload",
                "caption": "Closing day",
                "images": fake,
            },
        )
        assert r.status_code == 302
        photo = TrainingInstancePhoto.objects.get(training_instance=instance)
        assert photo.caption == "Closing day"
        assert photo.uploaded_by_id == admin.pk

    def test_delete_removes_selected_photos(self, settings, tmp_path):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from civil_defence_app.training.models import TrainingInstancePhoto

        settings.MEDIA_ROOT = tmp_path
        admin = AdminUserFactory.create()
        instance = TrainingInstanceFactory.create()
        photo = TrainingInstancePhoto.objects.create(
            training_instance=instance,
            image=SimpleUploadedFile("old.png", self._PNG, content_type="image/png"),
            caption="Remove me",
        )
        url = reverse("training:instance-photo-manage", kwargs={"pk": instance.pk})
        r = _login(admin).post(
            url,
            {
                "action": "delete",
                "photo_ids": [str(photo.pk)],
            },
        )
        assert r.status_code == 302
        assert not TrainingInstancePhoto.objects.filter(pk=photo.pk).exists()
