"""
Services for Sizing Outcome and Beam Assignment workflow.
Encapsulates transaction-safe business logic, row locking, status transitions,
and audit logging.
"""

import logging
from decimal import Decimal
from django.db import transaction, IntegrityError
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from factory.beam.models import Beam
from factory.yarn.sizing.models import Sizing, SizingOutcome, SizingBeamAssignment
from audit_logs.utils import log_activity

logger = logging.getLogger(__name__)


def assign_beams_to_outcome(outcome=None, beam_ids=None, user=None, request=None, **kwargs):
    """
    Atomically assign a list of existing Beams to a YarnOutcome or SizingOutcome.

    Validates:
      - beam_ids is non-empty
      - No duplicates within beam_ids
      - All Beams exist
      - Physical status:
        * If assigning to SizingOutcome: only Beams with status == SIZING are allowed.
        * If assigning to YarnOutcome: only Beams with status == AVAILABLE are allowed.
      - No Beam has an active sizing assignment in another outcome.
      - The YarnOutcome is valid

    Updates:
      - Attaches Beams to the SizingBeamAssignment
      - Updates each Beam's status to SIZING
      - Emits audit log entry
    """
    sizing_outcome = kwargs.get("sizing_outcome")
    if sizing_outcome is None and isinstance(outcome, SizingOutcome):
        sizing_outcome = outcome

    is_sizing_outcome = kwargs.get("is_sizing_outcome", False) or (sizing_outcome is not None)

    if sizing_outcome:
        yarn_outcome = getattr(sizing_outcome, "yarn_outcome", None)
        if not yarn_outcome and hasattr(sizing_outcome, "sizing") and sizing_outcome.sizing:
            yo = sizing_outcome.sizing.yarn_outcomes.filter(outcome_type="Sizing").first()
            if not yo:
                from django.utils import timezone
                from factory.yarn.yarn_intake.models import YarnIntake, Supplier, YarnOutcome
                intake = YarnIntake.objects.first()
                if not intake:
                    supplier = Supplier.objects.first()
                    if not supplier:
                        supplier = Supplier.objects.create(supplier_name="Auto Supplier", status="Active")
                    intake = YarnIntake.objects.create(
                        yarn_name="Default Intake",
                        supplier=supplier,
                        bags=0,
                        cones_per_bag=0,
                        weight_per_bag_kg=0,
                        rate_per_lb=0,
                        intake_date=getattr(sizing_outcome, "outcome_date", None) or timezone.now().date(),
                    )
                yo = YarnOutcome.objects.create(
                    yarn_intake=intake,
                    outcome_type=YarnOutcome.OutcomeTypeChoices.SIZING,
                    sizing=sizing_outcome.sizing,
                    outcome_bags=0,
                    outcome_weight_per_bag_kg=0,
                    outcome_date=getattr(sizing_outcome, "outcome_date", None) or timezone.now().date(),
                    notes=f"Auto-created for Sizing Outcome #{sizing_outcome.id}",
                )
            yarn_outcome = yo
    else:
        yarn_outcome = outcome or kwargs.get("yarn_outcome")
        if yarn_outcome and hasattr(yarn_outcome, "sizing") and not hasattr(yarn_outcome, "yarn_intake"):
            sizing_outcome = yarn_outcome
            is_sizing_outcome = True
            yo = getattr(sizing_outcome, "yarn_outcome", None)
            if not yo and sizing_outcome.sizing:
                yo = sizing_outcome.sizing.yarn_outcomes.filter(outcome_type="Sizing").first()
            yarn_outcome = yo

    if not beam_ids:
        raise ValidationError({"beam_ids": ["At least one beam ID must be provided."]})

    # Check for duplicates in the submitted list
    seen = set()
    duplicates = set()
    for bid in beam_ids:
        if bid in seen:
            duplicates.add(bid)
        seen.add(bid)
    if duplicates:
        raise ValidationError({
            "beam_ids": [f"Duplicate beam IDs submitted: {sorted(list(duplicates))}."]
        })

    try:
        with transaction.atomic():
            # Lock the target Beam rows using select_for_update to avoid concurrency race conditions
            locked_beams = list(
                Beam.objects.select_for_update().filter(id__in=beam_ids)
            )

            # Check that all requested Beams exist
            found_ids = {b.id for b in locked_beams}
            missing_ids = set(beam_ids) - found_ids
            if missing_ids:
                raise ValidationError({
                    "beam_ids": [f"Beam with ID {mid} does not exist." for mid in sorted(list(missing_ids))]
                })

            # Preserve the order of beam_ids as requested
            beam_map = {b.id: b for b in locked_beams}
            ordered_beams = [beam_map[bid] for bid in beam_ids]

            # On return from sizing, every beam needs its returned length
            if is_sizing_outcome:
                provided_lengths = kwargs.get("beam_yarn_length")
                provided_lengths = provided_lengths if isinstance(provided_lengths, dict) else {}
                missing_len = [
                    b.beam_number for b in ordered_beams
                    if provided_lengths.get(str(b.id), provided_lengths.get(b.id)) in (None, "")
                ]
                if missing_len:
                    raise ValidationError({
                        "beam_yarn_length": [
                            f"Length is required for beam(s): {', '.join(missing_len)}."
                        ]
                    })

            is_warping = False
            if yarn_outcome:
                is_warping = (
                    getattr(yarn_outcome, "outcome_type", None) == "Warping"
                    or getattr(yarn_outcome, "warping_id", None) is not None
                    or getattr(yarn_outcome, "warping", None) is not None
                )
            if not is_warping and sizing_outcome:
                yo = getattr(sizing_outcome, "yarn_outcome", None)
                if yo:
                    is_warping = (
                        getattr(yo, "outcome_type", None) == "Warping"
                        or getattr(yo, "warping_id", None) is not None
                        or getattr(yo, "warping", None) is not None
                    )
                if not is_warping:
                    is_warping = (
                        getattr(sizing_outcome, "warping_id", None) is not None
                        or getattr(sizing_outcome, "warping", None) is not None
                    )

            if is_sizing_outcome:
                default_allowed = (
                    (Beam.StatusChoices.WARPING, Beam.StatusChoices.AVAILABLE)
                    if is_warping
                    else Beam.StatusChoices.SIZING
                )
            else:
                default_allowed = Beam.StatusChoices.AVAILABLE

            expected_status = kwargs.get("allowed_status") or default_allowed
            if isinstance(expected_status, (list, tuple, set)):
                allowed_statuses = tuple(expected_status)
            else:
                allowed_statuses = (expected_status,)

            # Validate each beam's physical status and existing active assignments
            for beam in ordered_beams:
                if beam.status not in allowed_statuses:
                    if len(allowed_statuses) == 1:
                        status_desc = f"'{allowed_statuses[0]}'"
                    else:
                        status_desc = f"'{allowed_statuses[0]}' or '{allowed_statuses[1]}'"
                    raise ValidationError({
                        "beam_ids": [
                            f"Beam '{beam.beam_number}' cannot be assigned because its status is "
                            f"'{beam.status}'. Only {status_desc} beams can be assigned."
                        ]
                    })

                # Check if beam already has an active assignment in another outcome
                active_assignment = SizingBeamAssignment.objects.filter(
                    beam=beam,
                    status__in=[
                        SizingBeamAssignment.StatusChoices.ASSIGNED,
                        SizingBeamAssignment.StatusChoices.IN_USE,
                        SizingBeamAssignment.StatusChoices.RECEIVED,
                    ],
                ).first()

                if active_assignment:
                    # If this is sizing outcome and the active assignment belongs to this same yarn_outcome
                    # and is currently waiting to be received (ASSIGNED or IN_USE):
                    if (
                        is_sizing_outcome
                        and yarn_outcome
                        and active_assignment.yarn_outcome_id == yarn_outcome.id
                        and active_assignment.status in [
                            SizingBeamAssignment.StatusChoices.ASSIGNED,
                            SizingBeamAssignment.StatusChoices.IN_USE,
                        ]
                    ):
                        pass
                    elif beam.status in (Beam.StatusChoices.AVAILABLE, Beam.StatusChoices.WARPING):
                        # Physical beam is available/warping; auto-release previous sizing cycle assignment
                        active_assignment.status = SizingBeamAssignment.StatusChoices.RELEASED
                        active_assignment.released_at = timezone.now()
                        active_assignment.save(update_fields=["status", "released_at", "updated_at"])
                    elif beam.status == Beam.StatusChoices.SIZING and beam.dispatched_yarn_outcome_id == getattr(yarn_outcome, "id", None):
                        active_assignment.status = SizingBeamAssignment.StatusChoices.RELEASED
                        active_assignment.released_at = timezone.now()
                        active_assignment.save(update_fields=["status", "released_at", "updated_at"])
                    else:
                        raise ValidationError({
                            "beam_ids": [
                                f"Beam '{beam.beam_number}' already has an active sizing assignment "
                                f"(Assignment #{active_assignment.id} in Outcome #{active_assignment.yarn_outcome_id})."
                            ]
                        })

            target_status = (
                SizingBeamAssignment.StatusChoices.RECEIVED
                if is_sizing_outcome
                else SizingBeamAssignment.StatusChoices.ASSIGNED
            )

            # Check if an active/matching SizingBeamAssignment already exists for this outcome, else create one
            assignment = SizingBeamAssignment.objects.filter(
                yarn_outcome=yarn_outcome,
                status__in=[
                    SizingBeamAssignment.StatusChoices.ASSIGNED,
                    SizingBeamAssignment.StatusChoices.IN_USE,
                    SizingBeamAssignment.StatusChoices.RECEIVED,
                ],
            ).first()
            if not assignment:
                assignment = SizingBeamAssignment.objects.create(
                    yarn_outcome=yarn_outcome,
                    status=target_status,
                    created_by=user,
                    updated_by=user,
                )
            else:
                if is_sizing_outcome and assignment.status != target_status:
                    assignment.status = target_status
                    assignment.updated_by = user
                    assignment.save(update_fields=["status", "updated_by", "updated_at"])

            assignment.beam.add(*ordered_beams)

            # Store beam_yarn_length if provided
            beam_yarn_length = kwargs.get("beam_yarn_length")
            if beam_yarn_length and isinstance(beam_yarn_length, dict):
                current_byl = assignment.beam_yarn_length.copy() if isinstance(assignment.beam_yarn_length, dict) else {}
                for k, v in beam_yarn_length.items():
                    try:
                        num_v = float(v)
                        current_byl[str(k)] = int(num_v) if num_v.is_integer() else num_v
                    except (ValueError, TypeError):
                        current_byl[str(k)] = v
                assignment.beam_yarn_length = current_byl
                assignment.save(update_fields=["beam_yarn_length", "updated_at"])

            for beam in ordered_beams:
                beam.status = Beam.StatusChoices.LOADED if is_sizing_outcome else (
                    Beam.StatusChoices.WARPING if is_warping else Beam.StatusChoices.SIZING
                )
                if is_sizing_outcome:
                    # Beam has come back from sizing/warping; it is no longer pending on a dispatch
                    beam.dispatched_yarn_outcome = None
                    beam.sizing = None
                    beam.warping = None
                else:
                    beam.dispatched_yarn_outcome = yarn_outcome
                    beam.sizing = getattr(yarn_outcome, "sizing", None)
                    beam.warping = getattr(yarn_outcome, "warping", None)
                beam.updated_by = user
                beam.save(update_fields=[
                    "status", "dispatched_yarn_outcome", "sizing", "warping", "updated_by", "updated_at"
                ])

            created_assignments = [assignment]

            # Audit log
            beam_numbers = ", ".join(b.beam_number for b in ordered_beams)
            if is_warping:
                warping_unit = getattr(yarn_outcome, "warping", None) if yarn_outcome else None
                warping_name = warping_unit.warping_name if warping_unit else "N/A"
                unit_label = f"Warping: {warping_name}"
                action_name = "Receive Beams from Warping Outcome" if is_sizing_outcome else "Assign Beams to Warping Outcome"
                mod_name = "Yarn – Warping"
            else:
                sizing_unit = getattr(yarn_outcome, "sizing", None) if yarn_outcome else None
                sizing_name = sizing_unit.sizing_name if sizing_unit else "N/A"
                unit_label = f"Sizing: {sizing_name}"
                action_name = "Receive Beams from Sizing Outcome" if is_sizing_outcome else "Assign Beams to Sizing Outcome"
                mod_name = "Yarn – Sizing"

            log_activity(
                request=request,
                action=action_name,
                description=(
                    f"Recorded {len(ordered_beams)} beam(s) [{beam_numbers}] in "
                    f"Outcome #{getattr(yarn_outcome, 'id', '')} ({unit_label}) with status '{target_status}'."
                ),
                module=mod_name,
                status="Success",
                user=user,
            )

            return created_assignments

    except IntegrityError as exc:
        logger.error(f"IntegrityError during beam assignment: {exc}")
        raise ValidationError({
            "beam_ids": ["One or more beams already have an active sizing assignment."]
        })


def normalize_beam_ids(raw_beam_ids):
    """Coerce a mixed list of ids into unique ints, preserving order."""
    result = []
    for bid in raw_beam_ids or []:
        try:
            bid = int(bid)
        except (TypeError, ValueError):
            raise ValidationError({"beam_ids": [f"Invalid beam id '{bid}'."]})
        if bid not in result:
            result.append(bid)
    return result


def mark_beams_as_sizing(yarn_outcome, beam_ids, user=None, request=None):
    """
    Dispatch step: mark Available beams as 'Sizing' and remember which yarn
    outcome they were sent under. No SizingBeamAssignment is created here;
    that happens when the set is returned (SizingOutcome).
    """
    beam_ids = normalize_beam_ids(beam_ids)
    if not beam_ids:
        return []

    with transaction.atomic():
        locked = list(Beam.objects.select_for_update().filter(id__in=beam_ids))
        beam_map = {b.id: b for b in locked}
        missing = [bid for bid in beam_ids if bid not in beam_map]
        if missing:
            raise ValidationError({
                "beam_ids": [f"Beam with ID {m} does not exist." for m in missing]
            })

        ordered = [beam_map[bid] for bid in beam_ids]
        for beam in ordered:
            if beam.status != Beam.StatusChoices.AVAILABLE:
                raise ValidationError({
                    "beam_ids": [
                        f"Beam '{beam.beam_number}' cannot be sent to sizing because its status is "
                        f"'{beam.status}'. Only 'Available' beams can be sent."
                    ]
                })

        profile = getattr(yarn_outcome, "processing_profile", None)
        target_status = profile.beam_status if profile else Beam.StatusChoices.SIZING
        label = profile.label if profile else "Sizing"
        module = profile.module if profile else "Yarn – Sizing"

        for beam in ordered:
            # A free beam may still carry the assignment from its previous sizing cycle
            # (e.g. if its loom loading was deleted). Close it so the beam starts a fresh cycle.
            SizingBeamAssignment.objects.filter(
                beam=beam,
                status__in=[
                    SizingBeamAssignment.StatusChoices.ASSIGNED,
                    SizingBeamAssignment.StatusChoices.IN_USE,
                    SizingBeamAssignment.StatusChoices.RECEIVED,
                    SizingBeamAssignment.StatusChoices.COMPLETED,
                ],
            ).update(
                status=SizingBeamAssignment.StatusChoices.RELEASED,
                released_at=timezone.now(),
            )

            beam.status = target_status
            beam.dispatched_yarn_outcome = yarn_outcome
            beam.sizing = getattr(yarn_outcome, "sizing", None)
            beam.warping = getattr(yarn_outcome, "warping", None)
            beam.updated_by = user
            beam.save(update_fields=[
                "status", "dispatched_yarn_outcome", "sizing", "warping", "updated_by", "updated_at"
            ])

        log_activity(
            request=request,
            action=f"Send Beams to {label}",
            description=(
                f"Marked {len(ordered)} beam(s) [{', '.join(b.beam_number for b in ordered)}] "
                f"as {label} for Yarn Outcome #{getattr(yarn_outcome, 'id', '')}."
            ),
            module=module,
            status="Success",
            user=user,
        )
        return ordered


def revert_returned_beams_to_sizing(yarn_outcome, user=None):
    """
    Used when a SizingOutcome (return) is deleted: its returned beams go back to
    'Sizing' (re-linked to the dispatch) and the return assignment is removed.
    Beams already past 'Loaded' (on a loom etc.) are not touched.
    """
    if not yarn_outcome:
        return
    profile = getattr(yarn_outcome, "processing_profile", None)
    target_status = profile.beam_status if profile else Beam.StatusChoices.SIZING
    assignments = SizingBeamAssignment.objects.filter(
        yarn_outcome=yarn_outcome,
        status=SizingBeamAssignment.StatusChoices.RECEIVED,
    )
    for assignment in assignments:
        for beam in assignment.beam.all():
            if beam.status == Beam.StatusChoices.LOADED:
                beam.status = target_status
                beam.dispatched_yarn_outcome = yarn_outcome
                beam.sizing = getattr(yarn_outcome, "sizing", None)
                beam.warping = getattr(yarn_outcome, "warping", None)
                beam.updated_by = user
                beam.save(update_fields=[
                    "status", "dispatched_yarn_outcome", "sizing", "warping", "updated_by", "updated_at"
                ])
        assignment.delete()


def sync_yarn_outcome_status(yarn_outcome):
    """
    Synchronizes the status of a YarnOutcome based on its linked SizingOutcome returns.
    Rules:
      - If no sizing outcomes exist -> 'In Sizing'
      - If remaining bags on sizing stock > 0, OR sum of lagat bags + return bags is less than outcome_bags
        (and outcome_bags > 0) -> 'Partially Received'
      - If all sent bags are consumed/received (sum of lagat_bags + return_bags >= outcome_bags and remaining_bags_on_sizing_stock == 0) -> 'Received'
    """
    if not yarn_outcome:
        return None

    from factory.yarn.yarn_intake.models import YarnOutcome
    if isinstance(yarn_outcome, (int, str)):
        yarn_outcome = YarnOutcome.objects.filter(id=yarn_outcome).first()
        if not yarn_outcome:
            return None

    profile = getattr(yarn_outcome, "processing_profile", None)
    if not profile:
        return yarn_outcome.status

    if hasattr(yarn_outcome, "_prefetched_objects_cache") and "sizing_outcomes" in yarn_outcome._prefetched_objects_cache:
        so_list = yarn_outcome._prefetched_objects_cache["sizing_outcomes"]
        if not so_list:
            new_status = profile.in_progress_status
        else:
            total_lagat = sum((Decimal(str(so.lagat_bags or 0)) for so in so_list), Decimal("0"))
            total_returned = sum((Decimal(str(so.return_bags or 0)) for so in so_list), Decimal("0"))
            total_accounted = total_lagat + total_returned
            sent_bags = Decimal(str(getattr(yarn_outcome, "total_set_bags", yarn_outcome.outcome_bags) or 0))
            sorted_so = sorted(so_list, key=lambda s: (str(s.outcome_date or ""), s.id or 0), reverse=True)
            latest_so = sorted_so[0] if sorted_so else None
            latest_remaining_stock = (
                latest_so.remaining_bags_on_sizing_stock
                if latest_so and latest_so.remaining_bags_on_sizing_stock is not None
                else 0
            )

            if total_accounted <= Decimal("0") and latest_remaining_stock == 0:
                new_status = profile.in_progress_status
            elif latest_remaining_stock > 0 or (sent_bags > Decimal("0") and total_accounted < sent_bags):
                new_status = YarnOutcome.StatusChoices.PARTIALLY_RECEIVED
            else:
                new_status = YarnOutcome.StatusChoices.RECEIVED
    else:
        sizing_outcomes = yarn_outcome.sizing_outcomes.all()
        if not sizing_outcomes.exists():
            new_status = profile.in_progress_status
        else:
            total_lagat = sizing_outcomes.aggregate(total=Sum("lagat_bags"))["total"] or Decimal("0")
            total_returned = sizing_outcomes.aggregate(total=Sum("return_bags"))["total"] or Decimal("0")
            total_accounted = total_lagat + total_returned
            sent_bags = Decimal(str(getattr(yarn_outcome, "total_set_bags", yarn_outcome.outcome_bags) or 0))

            # Check the latest sizing outcome for remaining bags on sizing stock
            latest_so = sizing_outcomes.order_by("-outcome_date", "-id").first()
            latest_remaining_stock = (
                latest_so.remaining_bags_on_sizing_stock
                if latest_so and latest_so.remaining_bags_on_sizing_stock is not None
                else 0
            )

            if total_accounted <= Decimal("0") and latest_remaining_stock == 0:
                new_status = profile.in_progress_status
            elif latest_remaining_stock > 0 or (sent_bags > Decimal("0") and total_accounted < sent_bags):
                new_status = YarnOutcome.StatusChoices.PARTIALLY_RECEIVED
            else:
                new_status = YarnOutcome.StatusChoices.RECEIVED

    if yarn_outcome.status != new_status:
        yarn_outcome.status = new_status
        yarn_outcome.save(update_fields=["status", "updated_at"])

    return new_status


def calculate_sizing_outcome_return_metrics(sizing_outcome, yarn_outcome=None):
    """
    Compute bags, cones, and merged return price for a SizingOutcome:
      - Bags Return Price  = (return_bags * outcome_weight_per_bag_kg * 2.20462262) * rate_per_lb
      - Cones Return Price = returned_cones_yarn_weight_lb * rate_per_lb
      - Merged Return Price = Bags Return Price + Cones Return Price
    """
    from factory.yarn.yarn_intake.serializers import resolve_yarn_outcome_rate_per_lb
    from factory.yarn.yarn_stock.models import LB_PER_KG

    yo = yarn_outcome or getattr(sizing_outcome, "yarn_outcome", None)
    rate_per_lb = resolve_yarn_outcome_rate_per_lb(yo) if yo else Decimal("0.000000")

    ret_bags = Decimal(str(getattr(sizing_outcome, "return_bags", 0) or 0))
    ret_cones = Decimal(str(getattr(sizing_outcome, "return_cones", 0) or 0))
    wpb = Decimal(str(getattr(yo, "outcome_weight_per_bag_kg", 0) or 0)) if yo else Decimal("0")
    cpb = Decimal(str(getattr(yo, "outcome_cones_per_bag", 0) or 0)) if yo else Decimal("0")
    wpc = (wpb / cpb) if cpb > 0 else Decimal("0.000000")

    bags_weight_kg = (ret_bags * wpb).quantize(Decimal("0.000001"))
    bags_weight_lb = (bags_weight_kg * LB_PER_KG).quantize(Decimal("0.000001"))
    bags_return_price = (bags_weight_lb * rate_per_lb).quantize(Decimal("0.000001"))

    one_empty = Decimal(str(getattr(sizing_outcome, "one_empty_cone_weight", 0) or 0))
    with_yarn = Decimal(str(getattr(sizing_outcome, "return_cones_weight_with_yarn", 0) or 0))
    stored_cones_kg = Decimal(str(getattr(sizing_outcome, "returned_cones_yarn_weight_kg", 0) or 0))
    stored_cones_lb = Decimal(str(getattr(sizing_outcome, "returned_cones_yarn_weight_lb", 0) or 0))

    if with_yarn > Decimal("0") or one_empty > Decimal("0"):
        without_yarn = (one_empty * ret_cones).quantize(Decimal("0.000001"))
        cones_weight_kg = max(Decimal("0.000000"), (with_yarn - without_yarn).quantize(Decimal("0.000001")))
        cones_weight_lb = (cones_weight_kg * LB_PER_KG).quantize(Decimal("0.000001"))
        has_measured_cones = True
    elif stored_cones_lb > Decimal("0") or stored_cones_kg > Decimal("0"):
        without_yarn = Decimal(str(getattr(sizing_outcome, "return_cones_weight_without_yarn", 0) or 0))
        cones_weight_kg = stored_cones_kg
        cones_weight_lb = (
            stored_cones_lb if stored_cones_lb > Decimal("0") else (cones_weight_kg * LB_PER_KG).quantize(Decimal("0.000001"))
        )
        has_measured_cones = True
    else:
        without_yarn = Decimal("0.000000")
        cones_weight_kg = (ret_cones * wpc).quantize(Decimal("0.000001"))
        cones_weight_lb = (cones_weight_kg * LB_PER_KG).quantize(Decimal("0.000001"))
        has_measured_cones = False

    cones_return_price = (cones_weight_lb * rate_per_lb).quantize(Decimal("0.000001"))
    merged_return_price = (bags_return_price + cones_return_price).quantize(Decimal("0.000001"))

    return {
        "rate_per_lb": rate_per_lb,
        "bags_weight_kg": bags_weight_kg,
        "bags_weight_lb": bags_weight_lb,
        "bags_return_price": bags_return_price,
        "return_cones_weight_without_yarn": without_yarn,
        "cones_weight_kg": cones_weight_kg,
        "cones_weight_lb": cones_weight_lb,
        "cones_return_price": cones_return_price,
        "merged_return_price": merged_return_price,
        "has_measured_cones": has_measured_cones,
    }


def apply_sizing_outcome_return_metrics(sizing_outcome, save=False):
    """Populate computed returned-cones weights and merged return_price on SizingOutcome."""
    metrics = calculate_sizing_outcome_return_metrics(sizing_outcome)
    sizing_outcome.return_cones_weight_without_yarn = metrics["return_cones_weight_without_yarn"]
    if metrics["has_measured_cones"]:
        sizing_outcome.returned_cones_yarn_weight_kg = metrics["cones_weight_kg"]
        sizing_outcome.returned_cones_yarn_weight_lb = metrics["cones_weight_lb"]
    else:
        sizing_outcome.returned_cones_yarn_weight_kg = Decimal("0.000000")
        sizing_outcome.returned_cones_yarn_weight_lb = Decimal("0.000000")
    sizing_outcome.return_price = metrics["merged_return_price"]
    if save and getattr(sizing_outcome, "pk", None):
        sizing_outcome.save(update_fields=[
            "return_cones_weight_without_yarn",
            "returned_cones_yarn_weight_kg",
            "returned_cones_yarn_weight_lb",
            "return_price",
            "updated_at",
        ])
    return metrics


def sync_sizing_outcome_to_intake(outcome_or_yarn_outcome):
    """
    Recalculates the parent YarnIntake (and shared YarnStock)
    when a SizingOutcome is created, updated, or deleted.
    """
    if not outcome_or_yarn_outcome:
        return

    from factory.yarn.yarn_intake.models import YarnOutcome
    if hasattr(outcome_or_yarn_outcome, "yarn_outcome"):
        yarn_outcome = outcome_or_yarn_outcome.yarn_outcome
    elif isinstance(outcome_or_yarn_outcome, YarnOutcome):
        yarn_outcome = outcome_or_yarn_outcome
    elif isinstance(outcome_or_yarn_outcome, (int, str)):
        yarn_outcome = YarnOutcome.objects.filter(id=outcome_or_yarn_outcome).first()
    else:
        yarn_outcome = None

    if not yarn_outcome:
        return

    intake_ids = set()
    if hasattr(yarn_outcome, "items") and yarn_outcome.items.exists():
        intake_ids.update(yarn_outcome.items.values_list("yarn_intake_id", flat=True))
    elif hasattr(yarn_outcome, "yarn_intakes") and yarn_outcome.yarn_intakes.exists():
        intake_ids.update(yarn_outcome.yarn_intakes.values_list("id", flat=True))

    if intake_ids:
        from factory.yarn.yarn_intake.services import recalculate_yarn_intake_stock
        from factory.yarn.yarn_intake.models import YarnIntake
        for intake in YarnIntake.objects.filter(id__in=intake_ids):
            recalculate_yarn_intake_stock(intake)

    if yarn_outcome.stock_id:
        from factory.yarn.yarn_stock.services import recalculate_yarn_stock
        from factory.yarn.yarn_stock.models import YarnStock
        stock = YarnStock.objects.filter(pk=yarn_outcome.stock_id).first()
        if stock:
            recalculate_yarn_stock(stock)

    sync_sizing_outcome_to_b_grade_stock(yarn_outcome)


def sync_sizing_outcome_to_b_grade_stock(outcome_or_yarn_outcome):
    """
    Synchronizes returned B-grade cones from Warping/Sizing outcome(s)
    back into the respective B-Grade Yarn stock batch entry (BGradeYarn).
    Calculates exact cone and weight deltas so that B-grade stock is updated
    idempotently and accurately.
    """
    if not outcome_or_yarn_outcome:
        return

    from factory.yarn.yarn_intake.models import YarnOutcome, YarnOutcomeBGradeItem
    from factory.yarn.b_grade_yarn.models import BGradeYarn, LB_PER_KG
    from factory.yarn.sizing.models import SizingOutcome

    if hasattr(outcome_or_yarn_outcome, "yarn_outcome") and outcome_or_yarn_outcome.yarn_outcome:
        yarn_outcome = outcome_or_yarn_outcome.yarn_outcome
    elif isinstance(outcome_or_yarn_outcome, YarnOutcome):
        yarn_outcome = outcome_or_yarn_outcome
    elif isinstance(outcome_or_yarn_outcome, (int, str)):
        yarn_outcome = YarnOutcome.objects.filter(id=outcome_or_yarn_outcome).first()
    else:
        yarn_outcome = None

    if not yarn_outcome:
        return

    with transaction.atomic():
        # Sum all returned B-grade cones across all SizingOutcomes linked to this YarnOutcome
        total_returned_bg_cones = (
            SizingOutcome.objects.filter(yarn_outcome=yarn_outcome)
            .aggregate(total=Sum("return_b_grade_cones"))["total"] or 0
        )

        remaining_to_return = total_returned_bg_cones
        bg_items = list(yarn_outcome.b_grade_items.select_for_update().all())

        if bg_items:
            for idx, item in enumerate(bg_items):
                # Allocate returned cones up to the item's dispatched cones
                if idx == len(bg_items) - 1:
                    item_target_returned = remaining_to_return
                else:
                    item_target_returned = min(item.cones, remaining_to_return)
                remaining_to_return = max(0, remaining_to_return - item_target_returned)

                curr_returned = item.returned_cones or 0
                delta_cones = item_target_returned - curr_returned

                if delta_cones != 0 or item.returned_cones != item_target_returned:
                    if item.cones > 0 and item.weight_kg > 0:
                        unit_weight_kg = Decimal(str(item.weight_kg)) / Decimal(str(item.cones))
                    else:
                        unit_weight_kg = Decimal("0.000000")

                    delta_weight_kg = (Decimal(str(delta_cones)) * unit_weight_kg).quantize(Decimal("0.000001"))
                    delta_weight_lb = (delta_weight_kg * LB_PER_KG).quantize(Decimal("0.000001"))

                    # Lock and update the respective BGradeYarn batch
                    try:
                        locked_bg = BGradeYarn.objects.select_for_update().get(pk=item.b_grade_yarn_id)
                        locked_bg.cones = max(0, locked_bg.cones + delta_cones)
                        locked_bg.weight_kg = max(Decimal("0.000000"), locked_bg.weight_kg + delta_weight_kg)
                        locked_bg.weight_lb = (locked_bg.weight_kg * LB_PER_KG).quantize(Decimal("0.000001"))
                        locked_bg.save(update_fields=["cones", "weight_kg", "weight_lb", "updated_at"])
                    except BGradeYarn.DoesNotExist:
                        pass

                    item.returned_cones = item_target_returned
                    item.returned_weight_kg = (Decimal(str(item_target_returned)) * unit_weight_kg).quantize(Decimal("0.000001"))
                    item.returned_weight_lb = (item.returned_weight_kg * LB_PER_KG).quantize(Decimal("0.000001"))
                    item.save(update_fields=["returned_cones", "returned_weight_kg", "returned_weight_lb", "updated_at"])

        elif total_returned_bg_cones > 0:
            # Fallback if outcome had no b_grade_items but had B-grade cones returned
            yarn_name = getattr(yarn_outcome, "yarn_name", None)
            yarn_type = getattr(yarn_outcome, "yarn_type", None)
            yarn_count = getattr(yarn_outcome, "yarn_count", None)
            if not yarn_name and yarn_outcome.items.exists():
                first_intake = yarn_outcome.items.first().yarn_intake
                yarn_name = first_intake.yarn_name
                yarn_type = first_intake.yarn_type
                yarn_count = first_intake.yarn_count

            if yarn_name and yarn_type and yarn_count:
                bg_yarn = BGradeYarn.objects.filter(
                    yarn_name=yarn_name,
                    yarn_type=yarn_type,
                    yarn_count=yarn_count,
                ).first()
                if not bg_yarn:
                    bg_yarn = BGradeYarn.objects.create(
                        yarn_name=yarn_name,
                        yarn_type=yarn_type,
                        yarn_count=yarn_count,
                        cones=0,
                        weight_kg=Decimal("0.000000"),
                        weight_lb=Decimal("0.000000"),
                        remarks=f"Auto-created from Warping/Sizing Return for Outcome #{yarn_outcome.id}",
                    )

                item = YarnOutcomeBGradeItem.objects.create(
                    yarn_outcome=yarn_outcome,
                    b_grade_yarn=bg_yarn,
                    cones=total_returned_bg_cones,
                    returned_cones=total_returned_bg_cones,
                )
                item.calculate_weights()
                item.returned_weight_kg = item.weight_kg
                item.returned_weight_lb = item.weight_lb
                item.save(update_fields=["returned_cones", "returned_weight_kg", "returned_weight_lb", "updated_at"])

                locked_bg = BGradeYarn.objects.select_for_update().get(pk=bg_yarn.pk)
                locked_bg.cones += total_returned_bg_cones
                locked_bg.weight_kg += item.returned_weight_kg
                locked_bg.weight_lb += item.returned_weight_lb
                locked_bg.save(update_fields=["cones", "weight_kg", "weight_lb", "updated_at"])


def create_sizing_outcome(yarn_outcome=None, outcome_date=None, remarks="", beam_ids=None, user=None, request=None, **extra_fields):
    """
    Creates a new SizingOutcome and optionally assigns a batch of Beams atomically.
    Supports either yarn_outcome (preferred) or legacy sizing reference.
    """
    beam_yarn_length = extra_fields.pop("beam_yarn_length", None)
    sizing = extra_fields.pop("sizing", None)
    warping = extra_fields.pop("warping", None)
    if not yarn_outcome and (sizing or warping):
        from factory.yarn.yarn_intake.models import YarnIntake, Supplier, YarnOutcome
        from django.utils import timezone
        if sizing:
            unit_filter = {"sizing": sizing, "outcome_type": YarnOutcome.OutcomeTypeChoices.SIZING}
        else:
            unit_filter = {"warping": warping, "outcome_type": YarnOutcome.OutcomeTypeChoices.WARPING}

        yarn_outcome = YarnOutcome.objects.filter(**unit_filter).first()
        if not yarn_outcome:
            intake = YarnIntake.objects.first()
            if not intake:
                supplier = Supplier.objects.first()
                if not supplier:
                    supplier = Supplier.objects.create(supplier_name="Auto Supplier", status="Active")
                intake = YarnIntake.objects.create(
                    yarn_name="Default Intake",
                    supplier=supplier,
                    bags=0,
                    cones_per_bag=0,
                    weight_per_bag_kg=0,
                    rate_per_lb=0,
                    intake_date=outcome_date or timezone.now().date(),
                )
            yarn_outcome = YarnOutcome.objects.create(
                yarn_intake=intake,
                outcome_bags=0,
                outcome_weight_per_bag_kg=0,
                outcome_date=outcome_date or timezone.now().date(),
                **unit_filter,
            )

    with transaction.atomic():
        outcome = SizingOutcome.objects.create(
            yarn_outcome=yarn_outcome,
            outcome_date=outcome_date,
            remarks=remarks or "",
            created_by=user,
            updated_by=user,
            **extra_fields,
        )
        apply_sizing_outcome_return_metrics(outcome, save=True)

        if yarn_outcome:
            sync_yarn_outcome_status(yarn_outcome)
            sync_sizing_outcome_to_intake(yarn_outcome)

        assignments = []
        if beam_ids:
            assignments = assign_beams_to_outcome(
                sizing_outcome=outcome,
                beam_ids=beam_ids,
                beam_yarn_length=beam_yarn_length,
                user=user,
                request=request,
            )

        is_warping_outcome = False
        if yarn_outcome:
            is_warping_outcome = (
                getattr(yarn_outcome, "outcome_type", None) == "Warping"
                or getattr(yarn_outcome, "warping_id", None) is not None
                or getattr(yarn_outcome, "warping", None) is not None
            )

        if is_warping_outcome:
            warping_title = (
                yarn_outcome.warping.warping_name
                if yarn_outcome and hasattr(yarn_outcome, "warping") and yarn_outcome.warping
                else (warping.warping_name if warping else "N/A")
            )
            log_activity(
                request=request,
                action="Create Warping Outcome",
                description=(
                    f"Created Warping Outcome #{outcome.id} for warping '{warping_title}' "
                    f"with {len(assignments)} initial beam assignment(s)."
                ),
                module="Yarn – Warping",
                status="Success",
                user=user,
            )
        else:
            sizing_title = (
                yarn_outcome.sizing.sizing_name
                if yarn_outcome and hasattr(yarn_outcome, "sizing") and yarn_outcome.sizing
                else (sizing.sizing_name if sizing else "N/A")
            )
            log_activity(
                request=request,
                action="Create Sizing Outcome",
                description=(
                    f"Created Sizing Outcome #{outcome.id} for sizing '{sizing_title}' "
                    f"with {len(assignments)} initial beam assignment(s)."
                ),
                module="Yarn – Sizing",
                status="Success",
                user=user,
            )

        return outcome


def transition_beam_assignment(assignment, new_status, user=None, request=None):
    """
    Transition a SizingBeamAssignment to a new status according to the valid workflow:
      ASSIGNED -> IN_USE, COMPLETED, RELEASED
      IN_USE   -> COMPLETED, RELEASED
      COMPLETED -> RELEASED
      RELEASED  -> Terminal (no further transitions)

    Synchronizes physical Beam status:
      - RELEASED: sets released_at = now(), beam.status = AVAILABLE
      - IN_USE: if beam is SIZING, sets beam.status = LOADED
      - COMPLETED: sets beam.status = COMPLETED
    """
    valid_transitions = {
        SizingBeamAssignment.StatusChoices.ASSIGNED: [
            SizingBeamAssignment.StatusChoices.IN_USE,
            SizingBeamAssignment.StatusChoices.RECEIVED,
            SizingBeamAssignment.StatusChoices.COMPLETED,
            SizingBeamAssignment.StatusChoices.RELEASED,
        ],
        SizingBeamAssignment.StatusChoices.IN_USE: [
            SizingBeamAssignment.StatusChoices.RECEIVED,
            SizingBeamAssignment.StatusChoices.COMPLETED,
            SizingBeamAssignment.StatusChoices.RELEASED,
        ],
        SizingBeamAssignment.StatusChoices.RECEIVED: [
            SizingBeamAssignment.StatusChoices.IN_USE,
            SizingBeamAssignment.StatusChoices.COMPLETED,
            SizingBeamAssignment.StatusChoices.RELEASED,
        ],
        SizingBeamAssignment.StatusChoices.COMPLETED: [
            SizingBeamAssignment.StatusChoices.RELEASED,
        ],
        SizingBeamAssignment.StatusChoices.RELEASED: [],
    }

    with transaction.atomic():
        assignment = (
            SizingBeamAssignment.objects
            .select_for_update()
            .get(id=assignment.id if hasattr(assignment, "id") else assignment)
        )
        beam_ids = list(assignment.beam.values_list("id", flat=True))
        beams = list(Beam.objects.select_for_update().filter(id__in=beam_ids))

        if new_status == assignment.status:
            return assignment

        allowed = valid_transitions.get(assignment.status, [])
        if new_status not in allowed:
            raise ValidationError({
                "status": [
                    f"Cannot transition assignment from '{assignment.status}' to '{new_status}'. "
                    f"Allowed transitions: {allowed}."
                ]
            })

        old_status = assignment.status
        assignment.status = new_status
        assignment.updated_by = user

        for beam in beams:
            if new_status == SizingBeamAssignment.StatusChoices.RELEASED:
                beam.status = Beam.StatusChoices.AVAILABLE
            elif new_status == SizingBeamAssignment.StatusChoices.IN_USE:
                beam.status = Beam.StatusChoices.LOADED
            elif new_status == SizingBeamAssignment.StatusChoices.RECEIVED:
                beam.status = Beam.StatusChoices.LOADED
            elif new_status == SizingBeamAssignment.StatusChoices.COMPLETED:
                beam.status = Beam.StatusChoices.COMPLETED

            beam.updated_by = user
            beam.save(update_fields=["status", "updated_by", "updated_at"])

        if new_status == SizingBeamAssignment.StatusChoices.RELEASED:
            assignment.released_at = timezone.now()

        assignment.save(update_fields=["status", "released_at", "updated_by", "updated_at"])

        beam_numbers = ", ".join(b.beam_number for b in beams)
        log_activity(
            request=request,
            action="Transition Beam Assignment",
            description=(
                f"Transitioned Assignment #{assignment.id} for Beam(s) [{beam_numbers}] "
                f"from '{old_status}' to '{new_status}'."
            ),
            module="Factory – Beams",
            status="Success",
            user=user,
        )

        return assignment


def release_beam_assignment(assignment, user=None, request=None):
    """
    Release a specific SizingBeamAssignment.
    Marks assignment as RELEASED, records released_at, sets Beam back to AVAILABLE.
    Preserves all historical records.
    """
    assignment_obj = (
        assignment if hasattr(assignment, "status")
        else SizingBeamAssignment.objects.get(id=assignment)
    )
    if assignment_obj.status == SizingBeamAssignment.StatusChoices.RELEASED:
        raise ValidationError({
            "detail": f"Assignment #{assignment_obj.id} is already released."
        })

    return transition_beam_assignment(
        assignment=assignment_obj,
        new_status=SizingBeamAssignment.StatusChoices.RELEASED,
        user=user,
        request=request,
    )


def release_beam_active_assignment(beam_or_id, user=None, request=None):
    """
    Finds the active or unreleased sizing assignment for a Beam and releases it.
    """
    beam_id = beam_or_id.id if hasattr(beam_or_id, "id") else beam_or_id
    beam = Beam.objects.get(id=beam_id)

    assignment = (
        SizingBeamAssignment.objects
        .filter(beam=beam_id)
        .exclude(status=SizingBeamAssignment.StatusChoices.RELEASED)
        .order_by("-assigned_at", "-id")
        .first()
    )

    if not assignment:
        raise ValidationError({
            "detail": f"Beam '{beam.beam_number}' has no active or unreleased sizing assignment to release."
        })

    return release_beam_assignment(
        assignment=assignment,
        user=user,
        request=request,
    )


def get_beam_sizing_history(beam_id):
    """
    Retrieves the complete sizing history for a Beam.
    Uses select_related for optimal database query performance.
    """
    return (
        SizingBeamAssignment.objects
        .filter(beam=beam_id)
        .select_related(
            "yarn_outcome",
            "yarn_outcome__sizing",
            "created_by",
            "updated_by",
        )
        .prefetch_related("beam", "yarn_outcome__items__yarn_intake")
        .order_by("-assigned_at", "-id")
    )


def get_beam_active_assignment(beam_id):
    """
    Retrieves the currently active (ASSIGNED, IN_USE, or RECEIVED) sizing assignment for a Beam.
    """
    return (
        SizingBeamAssignment.objects
        .filter(
            beam=beam_id,
            status__in=[
                SizingBeamAssignment.StatusChoices.ASSIGNED,
                SizingBeamAssignment.StatusChoices.IN_USE,
                SizingBeamAssignment.StatusChoices.RECEIVED,
            ],
        )
        .select_related(
            "yarn_outcome",
            "yarn_outcome__sizing",
            "created_by",
            "updated_by",
        )
        .prefetch_related("beam", "yarn_outcome__items__yarn_intake")
        .first()
    )
