"""
Views for Sizing, SizingOutcome, and SizingBeamAssignment.
"""

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet
from rest_framework.exceptions import PermissionDenied

from django_filters.rest_framework import DjangoFilterBackend

from accounts.pagination import StandardResultsSetPagination
from accounts.permissions import HasERPModulePermission
from audit_logs.utils import log_activity

from factory.beam.models import Beam
from .models import Sizing, SizingOutcome, SizingBeamAssignment
from .serializers import (
    SizingSerializer,
    SizingOutcomeSerializer,
    SizingBeamAssignmentSerializer,
    AssignBeamsSerializer,
    ReleaseBeamRequestSerializer,
    TransitionAssignmentSerializer,
    BeamMinSerializer,
)
from .filters import SizingFilter, SizingOutcomeFilter, SizingBeamAssignmentFilter
from .services import (
    assign_beams_to_outcome,
    transition_beam_assignment,
    release_beam_assignment,
    sync_yarn_outcome_status,
    sync_sizing_outcome_to_intake,
    revert_returned_beams_to_sizing,
)
from decimal import Decimal

from django.db import transaction
from django.db.models.deletion import ProtectedError


class SizingViewSet(ModelViewSet):
    """
    CRUD for Sizing units.

    Endpoints:
        GET    /sizings/
        POST   /sizings/
        GET    /sizings/{id}/
        PUT    /sizings/{id}/
        PATCH  /sizings/{id}/
        DELETE /sizings/{id}/
        GET    /sizings/choices/      → dropdown list for forms
        GET    /sizings/{id}/outcomes/ → list all outcomes for this sizing unit
    """

    queryset = (
        Sizing.objects
        .select_related("created_by", "updated_by")
        .all()
    )
    serializer_class = SizingSerializer
    permission_classes = [IsAuthenticated, HasERPModulePermission]
    pagination_class = StandardResultsSetPagination

    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = SizingFilter
    search_fields = ["sizing_name", "contact_person", "phone_no", "email"]
    ordering_fields = ["status", "created_at", "updated_at"]
    ordering = ["-created_at"]

    permission_map = {
        "GET": "sizing.view",
        "POST": "sizing.add",
        "PUT": "sizing.edit",
        "PATCH": "sizing.edit",
        "DELETE": "sizing.delete",
    }

    def create(self, request, *args, **kwargs):
        serializer = SizingSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        log_activity(
            request=request,
            action="Create Sizing",
            description=f"Created sizing '{instance.sizing_name}'.",
            module="Yarn – Sizing",
            status="Success",
        )
        return Response(
            {"success": True, "message": "Sizing created successfully.", "data": serializer.data},
            status=status.HTTP_201_CREATED,
        )

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = SizingSerializer(instance, context={"request": request})
        return Response({"success": True, "data": serializer.data})

    def _get_sizing_block_error(self, instance, action_label="change status of"):
        from factory.yarn.yarn_outcome.models import YarnOutcome
        from .ledger import get_individual_sizing_ledger_summary, exact_str

        name = instance.sizing_name
        active_sets_count = (
            YarnOutcome.objects.filter(sizing=instance)
            .exclude(status__in=["Completed", "Returned"])
            .count()
        )
        if active_sets_count > 0:
            return (
                f"Cannot {action_label} '{name}': {active_sets_count} active/pending "
                f"yarn set(s) are currently sent to this sizing unit."
            )

        assigned_beams_count = Beam.objects.filter(
            sizing=instance, status="Sizing"
        ).count()
        if assigned_beams_count > 0:
            return (
                f"Cannot {action_label} '{name}': {assigned_beams_count} beam(s) "
                f"are currently assigned at this sizing unit."
            )

        summary = get_individual_sizing_ledger_summary(instance.id)
        payables = summary.get("total_payables") or Decimal("0")
        if payables != Decimal("0"):
            return (
                f"Cannot {action_label} '{name}': uncleared ledger dues of "
                f"PKR {exact_str(abs(payables))} remain. Please clear the ledger first."
            )

        bal_bags = summary.get("balance_bags") or Decimal("0")
        bal_cones = summary.get("balance_cones") or Decimal("0")
        bal_kg = summary.get("balance_weight_kg") or Decimal("0")
        if bal_bags != Decimal("0") or bal_cones != Decimal("0") or bal_kg != Decimal("0"):
            return (
                f"Cannot {action_label} '{name}': yarn stock still remains at this "
                f"sizing unit ({exact_str(bal_bags)} bags, {exact_str(bal_cones)} cones, "
                f"{exact_str(bal_kg)} kg). Please settle all yarn stock first."
            )
        return None

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()

        # When changing status to Inactive, check ledger dues, active sets, and yarn at sizing
        new_status = request.data.get("status")
        if new_status == "Inactive" and instance.status != "Inactive":
            block_err = self._get_sizing_block_error(instance, action_label="deactivate")
            if block_err:
                return Response(
                    {"success": False, "message": block_err},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        serializer = SizingSerializer(
            instance, data=request.data, partial=partial, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()

        log_activity(
            request=request,
            action="Update Sizing",
            description=f"Updated sizing '{updated.sizing_name}'.",
            module="Yarn – Sizing",
            status="Success",
        )
        return Response(
            {"success": True, "message": "Sizing updated successfully.", "data": serializer.data}
        )

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        name = instance.sizing_name

        # 1. Only Inactive sizing units can be deleted
        if instance.status != "Inactive":
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Only Inactive sizing units can be deleted. "
                        f"'{name}' is currently '{instance.status}'. "
                        f"Please mark the sizing unit as Inactive first."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 2. Check if any active/unreturned yarn sets or beams are currently at this sizing unit
        from factory.yarn.yarn_outcome.models import YarnOutcome
        from .ledger import get_individual_sizing_ledger_summary, exact_str

        active_sets_count = (
            YarnOutcome.objects.filter(sizing=instance)
            .exclude(status__in=["Completed", "Returned"])
            .count()
        )
        if active_sets_count > 0:
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Cannot delete '{name}': {active_sets_count} active/pending "
                        f"yarn set(s) are currently sent to this sizing unit."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        assigned_beams_count = Beam.objects.filter(
            sizing=instance, status="Sizing"
        ).count()
        if assigned_beams_count > 0:
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Cannot delete '{name}': {assigned_beams_count} beam(s) "
                        f"are currently assigned at this sizing unit."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 3. Check Sizing Ledger (payables/receivables and yarn balance at sizing)
        summary = get_individual_sizing_ledger_summary(instance.id)
        payables = summary.get("total_payables") or Decimal("0")
        if payables != Decimal("0"):
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Cannot delete '{name}': uncleared ledger balance of "
                        f"PKR {exact_str(abs(payables))} remains. "
                        f"Please clear the ledger before deleting."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        bal_bags = summary.get("balance_bags") or Decimal("0")
        bal_cones = summary.get("balance_cones") or Decimal("0")
        bal_kg = summary.get("balance_weight_kg") or Decimal("0")
        if bal_bags != Decimal("0") or bal_cones != Decimal("0") or bal_kg != Decimal("0"):
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Cannot delete '{name}': yarn balance still remains at this "
                        f"sizing unit ({exact_str(bal_bags)} bags, {exact_str(bal_cones)} cones, "
                        f"{exact_str(bal_kg)} kg). Please settle all yarn stock first."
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
                        f"Cannot delete '{name}' because it has linked "
                        f"sizing transaction history."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        log_activity(
            request=request,
            action="Delete Sizing",
            description=f"Deleted sizing '{name}'.",
            module="Yarn – Sizing",
            status="Success",
        )
        return Response(
            {"success": True, "message": "Sizing deleted successfully."},
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="choices")
    def choices(self, request):
        """Returns active sizings as a minimal list for dropdowns."""
        sizings = Sizing.objects.filter(status="Active").values("id", "sizing_name", "contact_person")
        return Response({
            "success": True,
            "data": [
                {"value": s["id"], "label": s["sizing_name"], "contactPerson": s["contact_person"]}
                for s in sizings
            ]
        })

    @action(detail=True, methods=["get"], url_path="outcomes")
    def outcomes(self, request, pk=None):
        """Returns all SizingOutcome records for this Sizing unit."""
        sizing = self.get_object()
        qs = (
            SizingOutcome.objects
            .filter(yarn_outcome__sizing=sizing)
            .select_related("yarn_outcome", "yarn_outcome__sizing", "created_by", "updated_by")
            .order_by("-outcome_date", "-id")
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            serializer = SizingOutcomeSerializer(page, many=True, context={"request": request})
            return self.get_paginated_response(serializer.data)
        serializer = SizingOutcomeSerializer(qs, many=True, context={"request": request})
        return Response({"success": True, "data": serializer.data})

    @action(detail=True, methods=["get"], url_path="ledger")
    def ledger(self, request, pk=None):
        """Returns the individual sizing detail ledger for this Sizing unit."""
        from .ledger_views import SizingLedgerViewSet
        ledger_view = SizingLedgerViewSet()
        ledger_view.request = request
        ledger_view.format_kwarg = None
        return ledger_view.retrieve(request, pk=pk)



class SizingOutcomeViewSet(ModelViewSet):
    """
    CRUD for SizingOutcome and Beam assignment.

    Endpoints:
        GET    /sizing-outcomes/              – list (filterable by sizing, outcome_date, etc.)
        POST   /sizing-outcomes/              – create outcome, optionally assigns beams
        GET    /sizing-outcomes/{id}/         – retrieve outcome detail with assigned beams
        PUT    /sizing-outcomes/{id}/         – update outcome remarks/date
        PATCH  /sizing-outcomes/{id}/         – partial update
        DELETE /sizing-outcomes/{id}/         – delete outcome
        POST   /sizing-outcomes/{id}/assign-beams/ – assign additional existing beams
        GET    /sizing-outcomes/{id}/beams/   – list all beams assigned to this outcome
        POST   /sizing-outcomes/{id}/release-beam/ – release a beam from this outcome
    """

    queryset = (
        SizingOutcome.objects
        .select_related(
            "yarn_outcome",
            "yarn_outcome__sizing",
            "yarn_outcome__warping",
            "yarn_outcome__stock",
            "yarn_outcome__stock__yarn_name",
            "yarn_outcome__stock__yarn_count",
            "yarn_outcome__stock__yarn_type",
            "created_by",
            "updated_by",
        )
        .prefetch_related(
            "beam_loadings",
            "beam_loadings__loom",
            "beam_loadings__productions",
            "yarn_outcome__beam_assignments",
            "yarn_outcome__beam_assignments__beam",
            "yarn_outcome__beam_assignments__beam__created_by",
            "yarn_outcome__beam_assignments__beam__updated_by",
            "yarn_outcome__items",
            "yarn_outcome__items__yarn_intake",
        )
        .all()
    )
    serializer_class = SizingOutcomeSerializer
    permission_classes = [IsAuthenticated, HasERPModulePermission]
    pagination_class = StandardResultsSetPagination

    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = SizingOutcomeFilter
    search_fields = ["yarn_outcome__sizing__sizing_name", "yarn_outcome__warping__warping_name", "sizing_name", "set_no", "set_bill", "remarks"]
    ordering_fields = ["outcome_date", "created_at", "updated_at", "amount_paid", "amount_due", "payment_status"]
    ordering = ["-outcome_date", "-id"]

    permission_map = {
        "GET": "sizing.view",
        "POST": "sizing.add",
        "PUT": "sizing.edit",
        "PATCH": "sizing.edit",
        "DELETE": "sizing.delete",
    }

    @action(detail=False, methods=["get"], url_path="next-set-no")
    def next_set_no(self, request):
        next_no = SizingOutcome.generate_next_set_no()
        return Response({
            "success": True,
            "data": {
                "setNo": next_no,
                "set_no": next_no,
            },
        })

    def create(self, request, *args, **kwargs):
        # If user is assigning beams during creation, check beams.assign or sizing.add
        raw_beams = request.data.get("beam_ids") or request.data.get("beamIds")
        if raw_beams:
            if not request.user.is_superuser and not (
                request.user.has_perm_code("beams.assign")
                or request.user.has_perm_code("sizing.add")
            ):
                raise PermissionDenied("You do not have permission to assign beams.")

        serializer = SizingOutcomeSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        outcome = serializer.save()

        # Reload with related data for response
        refreshed = (
            SizingOutcome.objects
            .select_related("yarn_outcome", "yarn_outcome__sizing", "yarn_outcome__warping", "created_by", "updated_by")
            .get(id=outcome.id)
        )
        out = SizingOutcomeSerializer(refreshed, context={"request": request})
        return Response(
            {
                "success": True,
                "message": f"Sizing outcome #{outcome.id} created successfully with {outcome.total_beams} beam(s).",
                "data": out.data,
            },
            status=status.HTTP_201_CREATED,
        )

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = SizingOutcomeSerializer(instance, context={"request": request})
        return Response({"success": True, "data": serializer.data})

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = SizingOutcomeSerializer(
            instance, data=request.data, partial=partial, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()

        if updated.yarn_outcome:
            sync_yarn_outcome_status(updated.yarn_outcome)
            sync_sizing_outcome_to_intake(updated.yarn_outcome)

        log_activity(
            request=request,
            action="Update Sizing Outcome",
            description=f"Updated Sizing Outcome #{updated.id}.",
            module="Yarn – Sizing",
            status="Success",
        )
        return Response({
            "success": True,
            "message": "Sizing outcome updated successfully.",
            "data": SizingOutcomeSerializer(updated, context={"request": request}).data,
        })

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        oid = instance.id

        # Check if there are active assignments
        active_assignments = (
            instance.beam_assignments.filter(
                status__in=[
                    SizingBeamAssignment.StatusChoices.ASSIGNED,
                    SizingBeamAssignment.StatusChoices.IN_USE,
                    SizingBeamAssignment.StatusChoices.RECEIVED,
                ]
            )
            if hasattr(instance, "beam_assignments")
            else SizingBeamAssignment.objects.none()
        )
        if active_assignments.exists():
            return Response(
                {
                    "success": False,
                    "message": "Cannot delete sizing outcome with active beam assignments. Release or complete assignments first.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        yarn_outcome = instance.yarn_outcome
        with transaction.atomic():
            instance.delete()
            # Returned beams go back to 'Sizing' so they can be returned again
            revert_returned_beams_to_sizing(yarn_outcome, user=request.user)
        if yarn_outcome:
            sync_yarn_outcome_status(yarn_outcome)
            sync_sizing_outcome_to_intake(yarn_outcome)

        log_activity(
            request=request,
            action="Delete Sizing Outcome",
            description=f"Deleted Sizing Outcome #{oid}.",
            module="Yarn – Sizing",
            status="Success",
        )
        return Response(
            {"success": True, "message": "Sizing outcome deleted successfully."},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="assign-beams")
    def assign_beams(self, request, pk=None):
        """
        Assigns additional existing Beams to this SizingOutcome.
        Payload:
            { "beam_ids": [101, 102] } or { "beamIds": [101, 102] }
        """
        if not request.user.is_superuser and not (
            request.user.has_perm_code("beams.assign")
            or request.user.has_perm_code("sizing.edit")
        ):
            raise PermissionDenied("You do not have permission to assign beams.")

        outcome = self.get_object()
        serializer = AssignBeamsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        beam_ids = serializer.validated_data["beam_ids"]
        created_assignments = assign_beams_to_outcome(
            sizing_outcome=outcome,
            beam_ids=beam_ids,
            beam_yarn_length=serializer.validated_data.get("beam_yarn_length"),
            user=request.user,
            request=request,
        )

        out_serializer = SizingBeamAssignmentSerializer(
            created_assignments, many=True, context={"request": request}
        )
        total_assigned = (
            Beam.objects.filter(sizing_assignments__yarn_outcome_id=outcome.yarn_outcome_id).distinct().count()
            if outcome.yarn_outcome_id else 0
        )
        return Response(
            {
                "success": True,
                "message": f"Successfully assigned {len(beam_ids)} beam(s) to Sizing Outcome #{outcome.id}.",
                "data": {
                    "sizingOutcomeId": outcome.id,
                    "totalBeamsAssigned": total_assigned,
                    "assignments": out_serializer.data,
                },
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get"], url_path="beams")
    def beams(self, request, pk=None):
        """Lists all Beams assigned to this SizingOutcome."""
        outcome = self.get_object()
        q_filter = models.Q(yarn_outcome_id=outcome.yarn_outcome_id) if outcome.yarn_outcome_id else models.Q()
        if outcome.sizing_id:
            q_filter |= models.Q(yarn_outcome__sizing_id=outcome.sizing_id)
        assignments = (
            SizingBeamAssignment.objects
            .filter(q_filter)
            .select_related("created_by", "updated_by")
            .prefetch_related("beam")
            .all()
        )
        serializer = SizingBeamAssignmentSerializer(assignments, many=True, context={"request": request})
        total_beams_count = sum(a.beam.count() for a in assignments)
        return Response({
            "success": True,
            "data": {
                "sizingOutcomeId": outcome.id,
                "outcomeDate": outcome.outcome_date,
                "totalBeams": total_beams_count,
                "assignments": serializer.data,
            }
        })

    @action(detail=True, methods=["post"], url_path="release-beam")
    def release_beam(self, request, pk=None):
        """
        Releases a specific assigned Beam from this SizingOutcome.
        Payload:
            { "beam_id": 101 } or { "assignment_id": 55 }
        """
        if not request.user.is_superuser and not (
            request.user.has_perm_code("beams.assign")
            or request.user.has_perm_code("beams.edit")
        ):
            raise PermissionDenied("You do not have permission to release beams.")

        outcome = self.get_object()
        req_serializer = ReleaseBeamRequestSerializer(data=request.data)
        req_serializer.is_valid(raise_exception=True)

        bid = req_serializer.validated_data.get("resolved_beam_id")
        aid = req_serializer.validated_data.get("resolved_assignment_id")

        q_base = models.Q(yarn_outcome_id=outcome.yarn_outcome_id) if outcome.yarn_outcome_id else models.Q()
        if outcome.sizing_id:
            q_base |= models.Q(yarn_outcome__sizing_id=outcome.sizing_id)

        if aid:
            assignment = SizingBeamAssignment.objects.filter(
                q_base, id=aid
            ).first()
        else:
            assignment = SizingBeamAssignment.objects.filter(
                q_base, beam=bid
            ).exclude(status=SizingBeamAssignment.StatusChoices.RELEASED).first()

        if not assignment:
            return Response(
                {
                    "success": False,
                    "message": "No matching active/unreleased assignment found in this sizing outcome.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        released = release_beam_assignment(
            assignment=assignment,
            user=request.user,
            request=request,
        )

        beam_names = ", ".join(b.beam_number for b in released.beam.all())
        return Response({
            "success": True,
            "message": f"Beam(s) '{beam_names}' have been released and are now Available.",
            "data": SizingBeamAssignmentSerializer(released, context={"request": request}).data,
        })


class SizingBeamAssignmentViewSet(ModelViewSet):
    """
    ViewSet for viewing, creating, updating, transitioning, and releasing Beam Sizing Assignments.

    Endpoints:
        GET    /sizing-beam-assignments/       – list all assignments (filter by beam, outcome, status)
        POST   /sizing-beam-assignments/       – create assignment with beam and beam_yarn_length
        GET    /sizing-beam-assignments/{id}/  – get assignment detail
        PUT    /sizing-beam-assignments/{id}/  – update assignment
        PATCH  /sizing-beam-assignments/{id}/  – partial update assignment
        DELETE /sizing-beam-assignments/{id}/  – delete assignment
        POST   /sizing-beam-assignments/{id}/transition/ – transition assignment status
        POST   /sizing-beam-assignments/{id}/release/    – release assignment & make beam Available
    """

    queryset = (
        SizingBeamAssignment.objects
        .select_related("yarn_outcome", "yarn_outcome__sizing", "created_by", "updated_by")
        .prefetch_related("beam", "yarn_outcome__items__yarn_intake")
        .all()
    )
    serializer_class = SizingBeamAssignmentSerializer
    permission_classes = [IsAuthenticated, HasERPModulePermission]
    pagination_class = StandardResultsSetPagination

    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = SizingBeamAssignmentFilter
    search_fields = ["beam__beam_number", "yarn_outcome__yarn_intakes__yarn_name__name"]
    ordering_fields = ["assigned_at", "released_at", "status"]
    ordering = ["-assigned_at", "-id"]

    permission_map = {
        "GET": "beams.view",
        "POST": "beams.assign",
        "PUT": "beams.edit",
        "PATCH": "beams.edit",
        "DELETE": "beams.delete",
    }

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        log_activity(
            request=request,
            action="Create Beam Assignment",
            description=f"Created beam assignment #{instance.id} with status '{instance.status}'.",
            module="Beams – Assignment",
            status="Success",
        )
        return Response(
            {
                "success": True,
                "message": f"Beam assignment #{instance.id} created successfully.",
                "data": serializer.data,
            },
            status=status.HTTP_201_CREATED,
        )

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, context={"request": request})
        return Response({"success": True, "data": serializer.data})

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(
            instance, data=request.data, partial=partial, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()

        log_activity(
            request=request,
            action="Update Beam Assignment",
            description=f"Updated beam assignment #{updated.id}.",
            module="Beams – Assignment",
            status="Success",
        )
        return Response(
            {
                "success": True,
                "message": f"Beam assignment #{updated.id} updated successfully.",
                "data": serializer.data,
            }
        )

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        assignment_id = instance.id

        # If active, release beams back to AVAILABLE before deleting
        if instance.is_active:
            for b in instance.beam.all():
                if b.status == Beam.StatusChoices.IN_USE:
                    b.status = Beam.StatusChoices.AVAILABLE
                    b.save(update_fields=["status", "updated_at"])

        instance.delete()

        log_activity(
            request=request,
            action="Delete Beam Assignment",
            description=f"Deleted beam assignment #{assignment_id}.",
            module="Beams – Assignment",
            status="Success",
        )
        return Response(
            {"success": True, "message": f"Beam assignment #{assignment_id} deleted successfully."},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="transition")
    def transition(self, request, pk=None):
        """
        Transitions assignment status (e.g. IN_USE, COMPLETED, RELEASED).
        Payload:
            { "status": "IN_USE" }
        """
        if not request.user.is_superuser and not (
            request.user.has_perm_code("beams.assign")
            or request.user.has_perm_code("beams.edit")
        ):
            raise PermissionDenied("You do not have permission to transition beam assignments.")

        assignment = self.get_object()
        req_serializer = TransitionAssignmentSerializer(data=request.data)
        req_serializer.is_valid(raise_exception=True)

        new_status = req_serializer.validated_data["status"]
        updated = transition_beam_assignment(
            assignment=assignment,
            new_status=new_status,
            user=request.user,
            request=request,
        )

        return Response({
            "success": True,
            "message": f"Assignment #{updated.id} transitioned to '{new_status}'.",
            "data": SizingBeamAssignmentSerializer(updated, context={"request": request}).data,
        })

    @action(detail=True, methods=["post"], url_path="release")
    def release(self, request, pk=None):
        """
        Releases this assignment, sets released_at, and marks physical Beam as AVAILABLE.
        """
        if not request.user.is_superuser and not (
            request.user.has_perm_code("beams.assign")
            or request.user.has_perm_code("beams.edit")
        ):
            raise PermissionDenied("You do not have permission to release beam assignments.")

        assignment = self.get_object()
        released = release_beam_assignment(
            assignment=assignment,
            user=request.user,
            request=request,
        )

        beam_names = ", ".join(b.beam_number for b in released.beam.all())
        return Response({
            "success": True,
            "message": f"Beam(s) '{beam_names}' released and marked Available.",
            "data": SizingBeamAssignmentSerializer(released, context={"request": request}).data,
        })
