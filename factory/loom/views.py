"""
Views for the Loom module – full CRUD via ModelViewSet.
"""

from django.db.models import Case, F, IntegerField, When
from django.db.models.deletion import ProtectedError
from django.db.models.functions import Cast

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.viewsets import ModelViewSet

from django_filters.rest_framework import DjangoFilterBackend

from accounts.pagination import StandardResultsSetPagination
from accounts.permissions import HasERPModulePermission
from audit_logs.utils import log_activity

from .models import Loom
from .serializers import LoomListSerializer, LoomDetailSerializer
from .filters import LoomFilter


class LoomViewSet(ModelViewSet):
    """
    ModelViewSet for Loom CRUD operations.

    Endpoints (router-generated):
        GET    /looms/            – list   (paginated, filterable)
        POST   /looms/            – create
        GET    /looms/{id}/       – retrieve
        PUT    /looms/{id}/       – full update
        PATCH  /looms/{id}/       – partial update
        DELETE /looms/{id}/       – destroy
        GET    /looms/stats/      – aggregate counts by status
        GET    /looms/choices/    – dropdown option lists
    """

    queryset = (
        Loom.objects
        .select_related("created_by", "updated_by")
        .prefetch_related(
            "beam_loadings",
            "beam_loadings__beam",
            "beam_loadings__sizing_outcome",
            "beam_loadings__cloth_name",
            "beam_loadings__productions",
            "beam_loadings__cloth_patches",
        )
        .all()
    )
    permission_classes = [IsAuthenticated, HasERPModulePermission]
    pagination_class = StandardResultsSetPagination

    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = LoomFilter
    search_fields = [
        "loom_code",
        "loom_name",
        "model_number",
        "location",
    ]
    ordering_fields = [
        "loom_code",
        "status",
        "location",
        "installation_date",
        "created_at",
        "updated_at",
    ]
    ordering = ["loom_code"]

    # RBAC permission map
    permission_map = {
        "GET": "looms.view",
        "POST": "looms.add",
        "PUT": "looms.change",
        "PATCH": "looms.change",
        "DELETE": "looms.delete",
    }

    # ------------------------------------------------------------------ #
    # Serializer selection
    # ------------------------------------------------------------------ #

    def get_serializer_class(self):
        if self.action == "list":
            return LoomListSerializer
        return LoomDetailSerializer

    def filter_queryset(self, queryset):
        qs = super().filter_queryset(queryset)
        ordering_param = (self.request.query_params.get("ordering") or "").strip()
        if not ordering_param or ordering_param in {"loom_code", "-loom_code"}:
            qs = qs.annotate(
                _loom_code_num=Case(
                    When(
                        loom_code__regex=r"^\d+$",
                        then=Cast("loom_code", IntegerField()),
                    ),
                    default=None,
                    output_field=IntegerField(),
                )
            )
            if ordering_param == "-loom_code":
                return qs.order_by(
                    F("_loom_code_num").desc(nulls_last=True), "-loom_code"
                )
            return qs.order_by(
                F("_loom_code_num").asc(nulls_last=True), "loom_code"
            )
        return qs

    # ------------------------------------------------------------------ #
    # CRUD overrides – consistent response shape + audit logging
    # ------------------------------------------------------------------ #

    def create(self, request, *args, **kwargs):
        serializer = LoomDetailSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        log_activity(
            request=request,
            action="Create Loom",
            description=(
                f"Created loom '{instance.loom_name}' (Code: {instance.loom_code})."
            ),
            module="Factory – Looms",
            status="Success",
        )

        out = LoomDetailSerializer(instance, context={"request": request})
        return Response(
            {
                "success": True,
                "message": "Loom created successfully.",
                "data": out.data,
            },
            status=status.HTTP_201_CREATED,
        )

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = LoomDetailSerializer(instance, context={"request": request})
        return Response({"success": True, "data": serializer.data})

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()

        # Block manual status change when loom is in Production
        new_status = request.data.get("status")
        if (
            new_status is not None
            and new_status != instance.status
            and instance.status in {"Production", "In Production"}
        ):
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Cannot change status of loom '{instance.loom_name}' "
                        f"(Code: {instance.loom_code}) while it is in '{instance.status}' status."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = LoomDetailSerializer(
            instance, data=request.data, partial=partial, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()

        log_activity(
            request=request,
            action="Update Loom",
            description=(
                f"Updated loom '{updated.loom_name}' (Code: {updated.loom_code},"
                f" Status: {updated.status})."
            ),
            module="Factory – Looms",
            status="Success",
        )

        out = LoomDetailSerializer(updated, context={"request": request})
        return Response(
            {
                "success": True,
                "message": "Loom updated successfully.",
                "data": out.data,
            }
        )

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        loom_code = instance.loom_code
        loom_name = instance.loom_name

        # Only Inactive looms can be deleted
        if instance.status != "Inactive":
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Only Inactive looms can be deleted. "
                        f"Loom '{loom_name}' (Code: {loom_code}) is currently '{instance.status}'. "
                        f"Please change the loom status to Inactive first."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            instance.delete()
        except ProtectedError:
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Cannot delete loom '{loom_name}' (Code: {loom_code}) because it has linked "
                        f"production or beam loading history."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        log_activity(
            request=request,
            action="Delete Loom",
            description=(
                f"Deleted loom '{loom_name}' (Code: {loom_code})."
            ),
            module="Factory – Looms",
            status="Success",
        )

        return Response(
            {"success": True, "message": "Loom deleted successfully."},
            status=status.HTTP_200_OK,
        )

    # ------------------------------------------------------------------ #
    # Custom actions
    # ------------------------------------------------------------------ #

    @action(detail=False, methods=["get"], url_path="stats")
    def stats(self, request):
        """
        Returns aggregate counts:
            totalLooms
            byStatus : {Active: n, Inactive: n, Sizing: n, Production: n, Maintenance: n, Breakdown: n}
        """
        qs = self.filter_queryset(self.get_queryset())

        by_status = {
            v: qs.filter(status=v).count()
            for v, _ in Loom.StatusChoices.choices
        }

        return Response(
            {
                "success": True,
                "data": {
                    "totalLooms": qs.count(),
                    "byStatus": by_status,
                },
            }
        )

    @action(detail=False, methods=["get"], url_path="choices")
    def choices(self, request):
        """
        Returns dropdown option lists for status.
        """
        return Response(
            {
                "success": True,
                "data": {
                    "statusChoices": [
                        {"value": v, "label": l}
                        for v, l in Loom.StatusChoices.choices
                    ],
                },
            }
        )

    @action(detail=False, methods=["get", "put", "patch", "post"], url_path="weft-rate")
    def weft_rate(self, request):
        """
        GET  /factory/looms/weft-rate/ – retrieve current daily weft yarn rate per lb (applies to all looms).
        PUT/PATCH/POST /factory/looms/weft-rate/ – update daily weft yarn rate per lb for all looms.
        """
        from decimal import Decimal, InvalidOperation
        from .models import LoomFloorSetting

        setting_obj = LoomFloorSetting.get_solo()

        if request.method == "GET":
            return Response({
                "success": True,
                "data": {
                    "weftYarnRatePerLb": str(setting_obj.weft_yarn_rate_per_lb),
                    "weft_yarn_rate_per_lb": str(setting_obj.weft_yarn_rate_per_lb),
                    "updatedAt": setting_obj.updated_at,
                    "updatedBy": (
                        {"id": setting_obj.updated_by.id, "username": setting_obj.updated_by.username}
                        if setting_obj.updated_by
                        else None
                    ),
                },
            })

        raw_val = (
            request.data.get("weftYarnRatePerLb")
            if request.data.get("weftYarnRatePerLb") is not None
            else request.data.get("weft_yarn_rate_per_lb")
        )
        if raw_val is None:
            raw_val = (
                request.data.get("ratePerLb")
                if request.data.get("ratePerLb") is not None
                else request.data.get("rate_per_lb")
            )

        if raw_val is None or str(raw_val).strip() == "":
            return Response(
                {
                    "success": False,
                    "message": "Rate of weft yarn per lb is required.",
                    "errors": {"weftYarnRatePerLb": ["Please enter a valid non-negative rate."]},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            rate_dec = Decimal(str(raw_val).strip()).quantize(Decimal("0.000001"))
        except (InvalidOperation, ValueError):
            return Response(
                {
                    "success": False,
                    "message": "Invalid weft yarn rate per lb.",
                    "errors": {"weftYarnRatePerLb": ["Must be a valid decimal number."]},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if rate_dec < Decimal("0"):
            return Response(
                {
                    "success": False,
                    "message": "Weft yarn rate per lb cannot be negative.",
                    "errors": {"weftYarnRatePerLb": ["Rate must be zero or greater."]},
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        setting_obj.weft_yarn_rate_per_lb = rate_dec
        if request.user and request.user.is_authenticated:
            setting_obj.updated_by = request.user
        setting_obj.save()

        log_activity(
            request=request,
            action="Update Loom Floor Weft Rate",
            description=f"Updated global daily weft yarn rate per lb to Rs {setting_obj.weft_yarn_rate_per_lb}/lb for all looms.",
            module="Factory – Looms",
            status="Success",
            user=request.user,
        )

        return Response({
            "success": True,
            "message": f"Daily weft yarn rate (Rs {setting_obj.weft_yarn_rate_per_lb}/lb) applied to all looms.",
            "data": {
                "weftYarnRatePerLb": str(setting_obj.weft_yarn_rate_per_lb),
                "weft_yarn_rate_per_lb": str(setting_obj.weft_yarn_rate_per_lb),
                "updatedAt": setting_obj.updated_at,
                "updatedBy": (
                    {"id": setting_obj.updated_by.id, "username": setting_obj.updated_by.username}
                    if setting_obj.updated_by
                    else None
                ),
            },
        })
