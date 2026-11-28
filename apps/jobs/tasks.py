from __future__ import annotations

import time
from typing import Any, Callable

from celery import shared_task
from django.utils import timezone

from apps.jobs.models import Job, JobLog, JobType
from apps.jobs.services import (
    claim_job_for_execution,
    log_job_event,
    mark_job_attempt_failed,
    mark_job_succeeded,
)


class TransientTaskError(Exception):
    """Temporary error (e.g., network timeout, rate limit) that should trigger retries."""


class NonRetryableTaskError(Exception):
    """Permanent error (e.g., missing required payload field) that should fail immediately."""


TaskHandler = Callable[[Job, int], dict[str, Any]]


def _handle_send_email(job: Job, attempt_number: int) -> dict[str, Any]:
    recipient = job.payload.get("email") or job.payload.get("to")
    subject = job.payload.get("subject", "TaskForge Notification")
    if not recipient:
        raise NonRetryableTaskError("Missing required 'email' field in payload.")

    if job.payload.get("simulate_transient_error"):
        raise TransientTaskError("Simulated SMTP connection timeout.")

    log_job_event(
        job,
        f"Sending email to {recipient} with subject '{subject}'.",
        attempt_number=attempt_number,
    )
    time.sleep(0.5)
    return {"delivered_to": recipient, "subject": subject}


def _handle_generate_pdf(job: Job, attempt_number: int) -> dict[str, Any]:
    title = job.payload.get("title")
    if not title:
        raise NonRetryableTaskError("Missing required 'title' field for PDF generation.")

    log_job_event(job, f"Rendering PDF report '{title}'.", attempt_number=attempt_number)
    time.sleep(0.75)
    return {"document_title": title, "pages": int(job.payload.get("pages", 1))}


def _handle_process_csv(job: Job, attempt_number: int) -> dict[str, Any]:
    source = job.payload.get("file_path") or job.payload.get("source")
    if not source:
        raise NonRetryableTaskError("Missing required 'file_path' or 'source' in payload.")

    rows = int(job.payload.get("rows", 100))
    log_job_event(job, f"Processing CSV from '{source}' ({rows} rows).", attempt_number=attempt_number)
    time.sleep(0.5)
    return {"source": source, "processed_rows": rows}


def _handle_generate_thumbnail(job: Job, attempt_number: int) -> dict[str, Any]:
    image_url = job.payload.get("image_url") or job.payload.get("asset_id")
    if not image_url:
        raise NonRetryableTaskError("Missing required 'image_url' or 'asset_id' in payload.")

    size = job.payload.get("size", "256x256")
    log_job_event(
        job,
        f"Generating {size} thumbnail for '{image_url}'.",
        attempt_number=attempt_number,
    )
    time.sleep(0.4)
    return {"source": image_url, "thumbnail_size": size}


TASK_HANDLERS: dict[str, TaskHandler] = {
    JobType.SEND_EMAIL: _handle_send_email,
    JobType.GENERATE_PDF: _handle_generate_pdf,
    JobType.PROCESS_CSV: _handle_process_csv,
    JobType.GENERATE_THUMBNAIL: _handle_generate_thumbnail,
}


@shared_task(
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=None,  # Retry ceiling is managed explicitly via Job.max_retries in services.py
)
def execute_job_task(self, job_id: str) -> dict[str, Any] | None:
    """
    Execute a Job record end-to-end with atomic claiming, structured logging,
    and bounded retries via `services.py`.
    """
    worker_hostname = getattr(self.request, "hostname", None)

    try:
        job, attempt = claim_job_for_execution(job_id=job_id, worker_hostname=worker_hostname)
    except Job.DoesNotExist:
        return None

    if job is None or attempt is None:
        # Already SUCCEEDED, CANCELLED, or currently RUNNING on another worker.
        return None

    handler = TASK_HANDLERS.get(job.job_type)
    if handler is None:
        mark_job_attempt_failed(
            job_id=str(job.id),
            attempt_id=attempt.id,
            error_type="UnsupportedJobType",
            error_message=f"No handler registered for job_type '{job.job_type}'.",
            retryable=False,
        )
        return None

    try:
        output = handler(job, attempt.attempt_number)
        mark_job_succeeded(job_id=str(job.id), attempt_id=attempt.id, result=output)
        return output

    except NonRetryableTaskError as exc:
        mark_job_attempt_failed(
            job_id=str(job.id),
            attempt_id=attempt.id,
            error_type=type(exc).__name__,
            error_message=str(exc),
            retryable=False,
        )
        return None

    except Exception as exc:
        _, should_retry, delay = mark_job_attempt_failed(
            job_id=str(job.id),
            attempt_id=attempt.id,
            error_type=type(exc).__name__,
            error_message=str(exc),
            retryable=True,
        )
        if should_retry and delay is not None:
            raise self.retry(exc=exc, countdown=delay)
        return None


@shared_task
def sweep_due_scheduled_jobs() -> int:
    """
    Periodic task (for Celery Beat) that dispatches PENDING jobs whose
    `scheduled_for` timestamp has arrived and have not yet been enqueued.
    """
    now = timezone.now()
    due_jobs = Job.objects.filter(
        status="PENDING",
        celery_task_id__isnull=True,
    ).filter(
        scheduled_for__isnull=True,
    ) | Job.objects.filter(
        status="PENDING",
        celery_task_id__isnull=True,
        scheduled_for__lte=now,
    )

    count = 0
    for job in due_jobs.iterator():
        async_result = execute_job_task.apply_async(args=[str(job.id)], priority=job.priority)
        Job.objects.filter(id=job.id).update(celery_task_id=async_result.id)
        log_job_event(job, "Dispatched pending job via sweep task.", level=JobLog.LogLevel.INFO)
        count += 1
    return count
