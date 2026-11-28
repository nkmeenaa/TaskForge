from __future__ import annotations
from datetime import datetime
from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.core.mail import message
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.jobs.models import (
  Job,
  JobAttempt,
  JobLog,
  JobPriority,
  JobStatus,
)

class JobTransitionError(Exception):
  """Raised when an invalid state transition or lifecycle operation is requested."""

def log_job_event(
    job: Job,
    message: str,
    level: str = JobLog.LogLevel.INFO,
    attempt_number: int | None = None,
) -> JobLog:
  """Persist a structured execution log entry for a job."""
  return JobLog.objects.create(
    job=job,
    attempt_number=attempt_number,
    level=level,
    message=message,
  )

def get_retry_delay(attempt_number: int,base_delay: int = 2,max_delay: int = 60) -> int:
  """Compute bounded exponential backoff in seconds (2s, 4s, 8s... capped at 60s)."""
  return min(base_delay * (2 ** max(attempt_number - 1, 0)), max_delay)

def _enqueue_job_task(job:Job)-> None:
  """
    Dispatch the job to Celery.
    Imported lazily inside the helper to avoid circular imports between services.py and tasks.py.
    """
  from apps.jobs.tasks import execute_job_task
  eta = job.scheduled_for if job.scheduled_for and job.scheduled_for > timezone.now() else None
  async_result = execute_job_task.apply_async(
    args = [str(job.id)],
    priority = job.priority,
    eta = eta,
  )
  Job.objects.filter(id=job.id).update(celery_task_id=async_result.id)

def create_and_enqueue_job(
    *,
    user: AbstractBaseUser,
    job_type: str,
    payload: dict[str, Any] | None = None,
    priority: int = JobPriority.MEDIUM,
    max_retries: int = 3,
    idempotency_key: str | None = None,
    scheduled_for: datetime | None = None,
) -> tuple[Job,bool]:
  """
    Create a Job atomically and enqueue it to Celery only AFTER the DB transaction commits.

    Returns:
        (job, created): `created` is False when an existing job matches `(user, idempotency_key)`.
    """
  clean_key = idempotency_key.strip() if idempotency_key else None
  if clean_key == "":
    clean_key = None
  if clean_key:
    existing_job = Job.objects.filter(user=user, idempotency_key=clean_key).first()
    if existing_job:
      return existing_job, False
  try:
    with transaction.atomic():
      job = Job.objects.create(
        user=user,
        job_type=job_type,
        payload=payload or {},
        priority=priority,
        max_retries=max_retries,
        idempotency_key=clean_key,
        scheduled_for=scheduled_for,
      )
      log_job_event(job, f"Job created (type={job.job_type}, priority={job.priority}).")
      # Critical: prevents workers from picking up the task before the DB row is committed.
      transaction.on_commit(lambda: _enqueue_job_task(job))
    return job,True
  except IntegrityError as e:
    # Handles concurrent duplicate POST requests racing with the same (user, idempotency_key).
    if clean_key:
        existing = Job.objects.get(user=user, idempotency_key=clean_key)
        return existing, False
    raise


def claim_job_for_execution(
    job_id: str,
    worker_hostname: str | None = None,
) -> tuple[Job | None, JobAttempt | None]:
    """
    Atomically claim a PENDING job for execution using row-level locking.

    Returns `(None, None)` if the job is already RUNNING, SUCCEEDED, or CANCELLED,
    protecting against duplicate task delivery.
    """
    with transaction.atomic():
        job = Job.objects.select_for_update().get(id=job_id)

        if job.status in {JobStatus.SUCCEEDED, JobStatus.CANCELLED, JobStatus.RUNNING}:
            return None, None

        attempt_number = job.retry_count + 1
        now = timezone.now()

        job.status = JobStatus.RUNNING
        if not job.started_at:
            job.started_at = now
        job.save(update_fields=["status", "started_at"])

        attempt = JobAttempt.objects.create(
            job=job,
            attempt_number=attempt_number,
            worker_hostname=worker_hostname,
            status=JobAttempt.AttemptStatus.RUNNING,
        )
        log_job_event(
            job,
            f"Attempt #{attempt_number} started on worker '{worker_hostname or 'unknown'}'.",
            attempt_number=attempt_number,
        )
        return job, attempt

def mark_job_succeeded(
    job_id: str,
    attempt_id: int,
    result: dict[str, Any] | None = None,
) -> Job:
    """Mark both the active JobAttempt and parent Job as SUCCEEDED."""
    with transaction.atomic():
        job = Job.objects.select_for_update().get(id=job_id)
        attempt = JobAttempt.objects.select_for_update().get(id=attempt_id, job=job)
        now = timezone.now()

        attempt.status = JobAttempt.AttemptStatus.SUCCEEDED
        attempt.finished_at = now
        attempt.save(update_fields=["status", "finished_at"])

        job.status = JobStatus.SUCCEEDED
        job.result = result
        job.completed_at = now
        job.save(update_fields=["status", "result", "completed_at"])

        log_job_event(
            job,
            f"Attempt #{attempt.attempt_number} succeeded.",
            attempt_number=attempt.attempt_number,
        )
        return job


def mark_job_attempt_failed(
    job_id: str,
    attempt_id: int,
    *,
    error_type: str,
    error_message: str,
    retryable: bool = True,
) -> tuple[Job, bool, int | None]:
    """
    Record a failed attempt and decide whether to schedule an automatic retry or fail terminally.

    Returns:
        (job, should_retry, retry_delay_seconds)
    """
    with transaction.atomic():
        job = Job.objects.select_for_update().get(id=job_id)
        attempt = JobAttempt.objects.select_for_update().get(id=attempt_id, job=job)
        now = timezone.now()

        attempt.status = JobAttempt.AttemptStatus.FAILED
        attempt.error_type = error_type[:128]
        attempt.error_message = error_message
        attempt.finished_at = now
        attempt.save(update_fields=["status", "error_type", "error_message", "finished_at"])

        can_retry = retryable and (job.retry_count < job.max_retries)

        if can_retry:
            job.retry_count += 1
            job.status = JobStatus.PENDING
            job.save(update_fields=["retry_count", "status"])

            delay = get_retry_delay(job.retry_count)
            log_job_event(
                job,
                f"Attempt #{attempt.attempt_number} failed ({error_type}). "
                f"Scheduling retry {job.retry_count}/{job.max_retries} in {delay}s.",
                level=JobLog.LogLevel.WARNING,
                attempt_number=attempt.attempt_number,
            )
            return job, True, delay

        job.status = JobStatus.FAILED
        job.completed_at = now
        job.save(update_fields=["status", "completed_at"])

        log_job_event(
            job,
            f"Job failed permanently after {attempt.attempt_number} attempt(s): {error_type}.",
            level=JobLog.LogLevel.ERROR,
            attempt_number=attempt.attempt_number,
        )
        return job, False, None


def retry_failed_job(job: Job) -> Job:
    """
    Manually re-queue a FAILED job (used by POST /api/jobs/{id}/retry/).
    Resets status to PENDING and increments max_retries if already exhausted.
    """
    with transaction.atomic():
        locked_job = Job.objects.select_for_update().get(id=job.id)

        if locked_job.status != JobStatus.FAILED:
            raise JobTransitionError(
                f"Only FAILED jobs can be retried (current status: {locked_job.status})."
            )

        if locked_job.retry_count >= locked_job.max_retries:
            locked_job.max_retries = locked_job.retry_count + 1

        locked_job.status = JobStatus.PENDING
        locked_job.completed_at = None
        locked_job.save(update_fields=["status", "max_retries", "completed_at"])

        log_job_event(locked_job, "Manual retry requested by user.")
        transaction.on_commit(lambda: _enqueue_job_task(locked_job))

    return locked_job


def cancel_job(job: Job) -> Job:
    """Cancel a PENDING job before a worker starts executing it."""
    with transaction.atomic():
        locked_job = Job.objects.select_for_update().get(id=job.id)

        if locked_job.status != JobStatus.PENDING:
            raise JobTransitionError(
                f"Only PENDING jobs can be cancelled (current status: {locked_job.status})."
            )

        locked_job.status = JobStatus.CANCELLED
        locked_job.completed_at = timezone.now()
        locked_job.save(update_fields=["status", "completed_at"])

        log_job_event(locked_job, "Job cancelled by user.", level=JobLog.LogLevel.WARNING)

    return locked_job