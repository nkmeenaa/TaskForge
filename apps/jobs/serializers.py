from django.utils import timezone
from rest_framework import serializers

from apps.jobs.models import Job, JobAttempt, JobLog, JobPriority, JobType


class JobAttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobAttempt
        fields = [
            "id",
            "attempt_number",
            "worker_hostname",
            "status",
            "error_type",
            "error_message",
            "started_at",
            "finished_at",
        ]
        read_only_fields = fields


class JobLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobLog
        fields = [
            "id",
            "attempt_number",
            "level",
            "message",
            "timestamp",
        ]
        read_only_fields = fields


class JobCreateSerializer(serializers.Serializer):
    job_type = serializers.ChoiceField(choices=JobType.choices)
    payload = serializers.JSONField(required=False, default=dict)
    priority = serializers.ChoiceField(
        choices=JobPriority.choices,
        required=False,
        default=JobPriority.MEDIUM,
    )
    max_retries = serializers.IntegerField(min_value=0, max_value=10, required=False, default=3)
    idempotency_key = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
    )
    scheduled_for = serializers.DateTimeField(required=False, allow_null=True)

    def validate_payload(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Payload must be a JSON object.")
        return value

    def validate_scheduled_for(self, value):
        if value is not None and value <= timezone.now():
            raise serializers.ValidationError("scheduled_for must be a future timestamp.")
        return value


class JobListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Job
        fields = [
            "id",
            "job_type",
            "priority",
            "status",
            "retry_count",
            "max_retries",
            "scheduled_for",
            "created_at",
            "started_at",
            "completed_at",
        ]
        read_only_fields = fields


class JobDetailSerializer(serializers.ModelSerializer):
    attempts = JobAttemptSerializer(many=True, read_only=True)
    logs = JobLogSerializer(many=True, read_only=True)

    class Meta:
        model = Job
        fields = [
            "id",
            "job_type",
            "payload",
            "result",
            "priority",
            "status",
            "idempotency_key",
            "celery_task_id",
            "retry_count",
            "max_retries",
            "scheduled_for",
            "created_at",
            "started_at",
            "completed_at",
            "attempts",
            "logs",
        ]
        read_only_fields = fields
