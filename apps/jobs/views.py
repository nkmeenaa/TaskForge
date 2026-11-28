from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.jobs.models import Job
from apps.jobs.serializers import (
    JobCreateSerializer,
    JobDetailSerializer,
    JobListSerializer,
)
from apps.jobs.services import (
    JobTransitionError,
    cancel_job,
    create_and_enqueue_job,
    retry_failed_job,
)


class JobViewSet(viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]
    lookup_field = "id"
    serializer_class = JobDetailSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return JobListSerializer
        if self.action == "create":
            return JobCreateSerializer
        return JobDetailSerializer
    
    def get_queryset(self):
        queryset = Job.objects.filter(user=self.request.user)
        if self.action == "retrieve":
            queryset = queryset.prefetch_related("attempts", "logs")
        status_param = self.request.query_params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param.upper())
        job_type_param = self.request.query_params.get("job_type")
        if job_type_param:
            queryset = queryset.filter(job_type=job_type_param)
        return queryset

    def list(self, request):
        queryset = self.get_queryset()
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = JobListSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = JobListSerializer(queryset, many=True)
        return Response(serializer.data)

    def create(self, request):
        serializer = JobCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # Support either Idempotency-Key header or body field
        header_key = request.headers.get("Idempotency-Key")
        idem_key = header_key if header_key else data.get("idempotency_key")

        job, created = create_and_enqueue_job(
            user=request.user,
            job_type=data["job_type"],
            payload=data["payload"],
            priority=data["priority"],
            max_retries=data["max_retries"],
            idempotency_key=idem_key,
            scheduled_for=data.get("scheduled_for"),
        )
        output = JobDetailSerializer(job).data
        return Response(
            output,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def retrieve(self, request, id=None):
        job = self.get_object()
        serializer = JobDetailSerializer(job)
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    def retry(self, request, id=None):
        job = self.get_object()
        try:
            updated_job = retry_failed_job(job)
        except JobTransitionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JobDetailSerializer(updated_job).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    def cancel(self, request, id=None):
        job = self.get_object()
        try:
            updated_job = cancel_job(job)
        except JobTransitionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(JobDetailSerializer(updated_job).data, status=status.HTTP_200_OK)
