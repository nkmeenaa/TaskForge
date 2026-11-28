from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.jobs.models import Job, JobStatus, JobType
from apps.jobs.tasks import sweep_due_scheduled_jobs


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user(username="jobs-test-user")


@pytest.mark.django_db
def test_sweep_due_scheduled_jobs_only_enqueues_due_pending_jobs(
    user, django_capture_on_commit_callbacks
):
    now = timezone.now()
    due_job = Job.objects.create(
        user=user,
        job_type=JobType.SEND_EMAIL,
        payload={"email": "due@example.com", "subject": "Due"},
        status=JobStatus.PENDING,
        scheduled_for=now - timedelta(seconds=10),
    )
    future_job = Job.objects.create(
        user=user,
        job_type=JobType.SEND_EMAIL,
        payload={"email": "future@example.com", "subject": "Future"},
        status=JobStatus.PENDING,
        scheduled_for=now + timedelta(minutes=5),
    )

    with patch("apps.jobs.tasks.execute_job_task.apply_async") as mock_apply_async:
        mock_apply_async.return_value.id = "celery-sweep-task-1"
        with django_capture_on_commit_callbacks(execute=True):
            sweep_due_scheduled_jobs()

    assert mock_apply_async.call_count == 1
    assert mock_apply_async.call_args.kwargs["args"] == [str(due_job.id)]

    due_job.refresh_from_db()
    future_job.refresh_from_db()
    assert due_job.celery_task_id == "celery-sweep-task-1"
    assert future_job.celery_task_id is None
