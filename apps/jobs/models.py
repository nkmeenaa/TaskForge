import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q

class JobStatus(models.TextChoices):
  PENDING = "PENDING", "Pending"
  RUNNING = "RUNNING", "Running"
  SUCCEEDED = "SUCCEEDED", "Succeeded"
  FAILED = "FAILED", "Failed"
  CANCELLED = "CANCELLED", "Cancelled"

class JobPriority(models.IntegerChoices):
  LOW = 1, "Low"
  MEDIUM = 5, "Medium"
  HIGH = 9, "High"

class JobType(models.TextChoices):
  SEND_EMAIL = "send_email", "Send Email"
  GENERATE_PDF = "generate_pdf", "Generate PDF Report"
  PROCESS_CSV = "process_csv", "Process CSV File"
  GENERATE_THUMBNAIL = "generate_thumbnail", "Generate Image Thumbnail"

class Job(models.Model):
  id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
  user = models.ForeignKey(
    settings.AUTH_USER_MODEL,
    on_delete=models.CASCADE,
    related_name="jobs",
  )
  job_type = models.CharField(
    max_length=50,
    choices=JobType.choices,
    default=JobType.SEND_EMAIL,
  )
  priority = models.SmallIntegerField(
        choices=JobPriority.choices,
        default=JobPriority.MEDIUM,
    )
  status = models.CharField(
      max_length=20,
      choices=JobStatus.choices,
      default=JobStatus.PENDING,
  )
  payload = models.JSONField(default=dict)
  result = models.JSONField(null=True, blank=True)
  error = models.JSONField(null=True, blank=True)
  idempotency_key = models.CharField(max_length=128, null=True, blank=True)
  celery_task_id = models.CharField(max_length=255, null=True, blank=True, db_index=True)

  retry_count = models.PositiveIntegerField(default=0)
  max_retries = models.PositiveIntegerField(default=3)

  scheduled_for = models.DateTimeField(null=True, blank=True)
  created_at = models.DateTimeField(auto_now_add=True)
  started_at = models.DateTimeField(null=True, blank=True)
  completed_at = models.DateTimeField(null=True, blank=True)

  class Meta:
    db_table = "jobs"
    ordering = ["-created_at"]
    constraints = [
            models.UniqueConstraint(
                fields=["user", "idempotency_key"],
                condition=Q(idempotency_key__isnull=False),
                name="unique_user_idempotency_key",
            ),
            models.CheckConstraint(
                condition=Q(priority__in=[1, 5, 9]),
                name="valid_job_priority",
            ),
        ]
    indexes = [
            models.Index(
                fields=["user", "status", "-created_at"],
                name="idx_job_user_status_created",
            ),
            models.Index(
                fields=["status", "scheduled_for"],
                name="idx_job_status_scheduled",
            ),
        ]

    def __str__(self) -> str:
      return f"{self.job_type} ({self.id}) - {self.status}"

class JobAttempt(models.Model):
  class AttemptStatus(models.TextChoices):
    RUNNING = "RUNNING", "Running"
    SUCCEEDED = "SUCCEEDED", "Succeeded"
    FAILED = "FAILED", "Failed"
  job = models.ForeignKey(
    Job,
    on_delete=models.CASCADE,
    related_name="attempts",
  )
  attempt_number = models.PositiveIntegerField()
  worker_hostname = models.CharField(max_length=255, null=True, blank=True)
  status = models.CharField(
      max_length=20,
      choices=AttemptStatus.choices,
      default=AttemptStatus.RUNNING,
  )
  error_type = models.CharField(max_length=128, null=True, blank=True)
  error_message = models.TextField(null=True, blank=True)
  started_at = models.DateTimeField(auto_now_add=True)
  finished_at = models.DateTimeField(null=True, blank=True)

  class Meta:
    db_table = "job_attempts"
    ordering = ["-started_at"]
    constraints = [
            models.UniqueConstraint(
                fields=["job", "attempt_number"],
                name="unique_job_attempt_number",
            )
        ]

  def __str__(self) -> str:
    return f"{self.job_id} attempt #{self.attempt_number} ({self.status})"

class JobLog(models.Model):
  class LogLevel(models.TextChoices):
    INFO = "INFO", "Info"
    WARNING = "WARNING", "Warning"
    ERROR = "ERROR", "Error"
  job = models.ForeignKey(
    Job,on_delete=models.CASCADE,related_name="logs"
  )
  attempt_number = models.PositiveIntegerField(null=True, blank=True)
  level = models.CharField(max_length=10, choices=LogLevel.choices, default=LogLevel.INFO)
  message = models.TextField()
  timestamp = models.DateTimeField(auto_now_add=True)

  class Meta:
    db_table = "job_logs"
    ordering = ["timestamp"]
    indexes = [
        models.Index(fields=["job", "timestamp"], name="idx_joblog_job_timestamp"),
    ]

  def __str__(self) -> str:
    return f"[{self.level}] {self.job_id}: {self.message[:50]}"
