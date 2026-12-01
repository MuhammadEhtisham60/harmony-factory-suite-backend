"""
Views for YarnCount – full CRUD via ModelViewSet.
"""

from django.db.models.deletion import ProtectedError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.viewsets import ModelViewSet
from rest_framework.decorators import action

from django_filters.rest_framework import DjangoFilterBackend

from accounts.pagination import StandardResultsSetPagination
from accounts.permissions import HasERPModulePermission
from audit_logs.utils import log_activity

from .models import YarnCount
from .serializers import YarnCountSerializer
from .filters import YarnCountFilter


class YarnCountViewSet(ModelViewSet):
    """
    CRUD ModelViewSet for YarnCount.
    Endpoints:
        GET    /api/v1/yarn-counts/         – list (filterable, paginated)
        POST   /api/v1/yarn-counts/         – create
        GET    /api/v1/yarn-counts/{id}/    – retrieve
        PUT    /api/v1/yarn-counts/{id}/    – full update
        PATCH  /api/v1/yarn-counts/{id}/    – partial update
        DELETE /api/v1/yarn-counts/{id}/    – delete
        GET    /api/v1/yarn-counts/choices/ – dropdown choices
    """
    queryset = YarnCount.objects.select_related("created_by", "updated_by").exclude(status="Deleted")
    serializer_class = YarnCountSerializer
    permission_classes = [IsAuthenticated, HasERPModulePermission]
    pagination_class = StandardResultsSetPagination

    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = YarnCountFilter
    search_fields = ["name", "description"]
    ordering_fields = ["status", "created_at", "updated_at"]
    ordering = ["-created_at"]

    permission_map = {
        "GET": ["dropdown_values.view", "yarn_intake.view", "yarn.view", "mfg.view"],
        "POST": ["dropdown_values.add", "yarn_intake.add"],
        "PUT": ["dropdown_values.edit", "yarn_intake.edit"],
        "PATCH": ["dropdown_values.edit", "yarn_intake.edit"],
        "DELETE": ["dropdown_values.delete", "yarn_intake.delete"],
    }

    def create(self, request, *args, **kwargs):
        raw_name = (request.data.get("name") or "").strip()
        if raw_name:
            existing_deleted = YarnCount.objects.filter(name__iexact=raw_name, status="Deleted").first()
            if existing_deleted:
                existing_deleted.name = raw_name
                existing_deleted.description = request.data.get("description", existing_deleted.description or "")
                existing_deleted.status = request.data.get("status") or YarnCount.StatusChoices.ACTIVE
                if request.user and request.user.is_authenticated:
                    existing_deleted.updated_by = request.user
                existing_deleted.save()
                serializer = self.get_serializer(existing_deleted)
                return Response(
                    {"success": True, "message": "Yarn count created successfully.", "data": serializer.data},
                    status=status.HTTP_201_CREATED,
                )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        log_activity(
            request=request,
            action="Create Yarn Count",
            description=f"Created yarn count '{instance.name}'.",
            module="Yarn – Setup",
            status="Success",
        )
        return Response(
            {"success": True, "message": "Yarn count created successfully.", "data": serializer.data},
            status=status.HTTP_201_CREATED,
        )

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return Response({"success": True, "data": serializer.data})

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()

        log_activity(
            request=request,
            action="Update Yarn Count",
            description=f"Updated yarn count '{updated.name}'.",
            module="Yarn – Setup",
            status="Success",
        )
        return Response(
            {"success": True, "message": "Yarn count updated successfully.", "data": serializer.data}
        )

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        name = instance.name

        if instance.status != "Inactive":
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Only Inactive yarn counts can be deleted. "
                        f"'{name}' is currently '{instance.status}'. "
                        f"Please mark it as Inactive first."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            instance.delete()
        except ProtectedError:
            try:
                instance.yarn_stocks.all().delete()
                instance.delete()
            except ProtectedError:
                instance.status = "Deleted"
                instance.save(update_fields=["status", "updated_at"])

        log_activity(
            request=request,
            action="Delete Yarn Count",
            description=f"Deleted yarn count '{name}'.",
            module="Yarn – Setup",
            status="Success",
        )
        return Response(
            {"success": True, "message": "Yarn count deleted successfully."},
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="choices")
    def choices(self, request):
        """Returns compact list of active yarn counts for dropdowns."""
        qs = self.get_queryset().filter(status=YarnCount.StatusChoices.ACTIVE)
        data = [{"id": item.id, "name": item.name} for item in qs]
        return Response({"success": True, "data": data})
