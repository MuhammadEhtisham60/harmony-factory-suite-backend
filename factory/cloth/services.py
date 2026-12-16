"""
Service layer for Cloth Production and Inventory.

Encapsulates:
- Atomic patch creation and beam-loading lifecycle advances.
- Atomic stock allocation invariant enforcement:
    clean_length + defected_length <= patch.productive_length
- Database locking with select_for_update() to prevent race conditions.
- Automatic transactional synchronization of ClothStock.total_length (clean stock only).
"""

import logging
from datetime import timedelta
from decimal import Decimal
from django.db import transaction, IntegrityError
from django.db.models import Count, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from factory.beam.models import Beam, BeamLoading
from factory.loom.models import Loom, LoomFloorSetting
from audit_logs.utils import log_activity
from .models import (
    ClothName,
    ClothPatch,
    ClothPatchSample,
    ClothStock,
    CleanClothStock,
    DefectedClothStock,
    ClothOutgoing,
    ClothOutgoingItem,
)

logger = logging.getLogger(__name__)


def _parse_weft_knot_decimal(raw_val):
    """
    Parse weft count / knot string (e.g. '40/1' -> 40, '40/2' -> 20, '40' -> 40) to positive Decimal.
    """
    if raw_val is None:
        return None
    s = str(raw_val).strip()
    if not s:
        return None
    try:
        if "/" in s:
            parts = [p.strip() for p in s.split("/")]
            num = Decimal(parts[0])
            ply = Decimal(parts[1]) if len(parts) > 1 and parts[1] else Decimal("1")
            if num > Decimal("0") and ply > Decimal("0"):
                return (num / ply) if ply > Decimal("1") else num
            return None
        val = Decimal(s)
        return val if val > Decimal("0") else None
    except Exception:
        return None


def calculate_patch_weft_metrics(
    loading,
    cloth_name_obj,
    productive_length,
    weft_yarn_rate_per_lb=None,
    weft_weight_per_meter=None,
    weft_rate_per_meter=None,
):
    """
    Compute weft weight/m, weft rate/m, and total weft cost for a cut patch:
      Wazan of Weft / m = ((Pick * Arz) / Knot) * 0.00062 * 2.2046
      Weft Rate / m     = Wazan of Weft / m * Weft Yarn Rate / lb
      Patch Weft Cost   = Weft Rate / m * Productive Length
    Defaults weft_yarn_rate_per_lb from LoomFloorSetting when omitted.
    """
    length_dec = Decimal(str(productive_length or 0))
    if length_dec < Decimal("0"):
        length_dec = Decimal("0")

    rate_per_lb_dec = None
    if weft_yarn_rate_per_lb is not None and str(weft_yarn_rate_per_lb).strip() != "":
        try:
            rate_per_lb_dec = Decimal(str(weft_yarn_rate_per_lb)).quantize(Decimal("0.000001"))
        except Exception:
            rate_per_lb_dec = None

    if rate_per_lb_dec is None:
        floor_setting = LoomFloorSetting.get_solo()
        rate_per_lb_dec = Decimal(str(floor_setting.weft_yarn_rate_per_lb or 0)).quantize(Decimal("0.000001"))

    if rate_per_lb_dec < Decimal("0"):
        rate_per_lb_dec = Decimal("0.000000")

    weight_dec = None
    if weft_weight_per_meter is not None and str(weft_weight_per_meter).strip() != "":
        try:
            weight_dec = Decimal(str(weft_weight_per_meter)).quantize(Decimal("0.000001"))
        except Exception:
            weight_dec = None

    if weight_dec is None or weight_dec <= Decimal("0"):
        pick_raw = (
            getattr(cloth_name_obj, "pick_count", None)
            or getattr(loading, "pick_count", None)
            or getattr(loading, "pick", None)
        )
        arz_raw = (
            getattr(cloth_name_obj, "reed_width", None)
            or getattr(loading, "reed_width", None)
            or getattr(loading, "width", None)
        )
        knot_raw = (
            getattr(cloth_name_obj, "weft_count", None)
            or getattr(loading, "weft_count", None)
        )
        try:
            pick_dec = Decimal(str(pick_raw)) if pick_raw else Decimal("0")
            arz_dec = Decimal(str(arz_raw)) if arz_raw else Decimal("0")
            knot_dec = _parse_weft_knot_decimal(knot_raw) or Decimal("0")
            if pick_dec > Decimal("0") and arz_dec > Decimal("0") and knot_dec > Decimal("0"):
                weight_dec = (
                    ((pick_dec * arz_dec) / knot_dec) * Decimal("0.00062") * Decimal("2.2046")
                ).quantize(Decimal("0.000001"))
            else:
                weight_dec = Decimal("0.000000")
        except Exception:
            weight_dec = Decimal("0.000000")

    rate_pm_dec = None
    if weft_rate_per_meter is not None and str(weft_rate_per_meter).strip() != "":
        try:
            rate_pm_dec = Decimal(str(weft_rate_per_meter)).quantize(Decimal("0.000001"))
        except Exception:
            rate_pm_dec = None

    if rate_pm_dec is None:
        if weight_dec > Decimal("0") and rate_per_lb_dec > Decimal("0"):
            rate_pm_dec = (weight_dec * rate_per_lb_dec).quantize(Decimal("0.000001"))
        else:
            rate_pm_dec = Decimal("0.000000")

    if rate_pm_dec < Decimal("0"):
        rate_pm_dec = Decimal("0.000000")

    weft_cost_dec = (rate_pm_dec * length_dec).quantize(Decimal("0.000001"))

    return {
        "weft_yarn_rate_per_lb": rate_per_lb_dec,
        "weft_weight_per_meter": weight_dec,
        "weft_rate_per_meter": rate_pm_dec,
        "weft_cost": weft_cost_dec,
    }


def _resolve_optional_decimal(explicit_val, fallback_val):
    for candidate in (explicit_val, fallback_val):
        if candidate is not None and str(candidate).strip() != "":
            try:
                val = Decimal(str(candidate)).quantize(Decimal("0.000001"))
                return val if val >= Decimal("0") else Decimal("0.000000")
            except Exception:
                continue
    return None


def create_cloth_patch(
    beam_loading_or_id,
    patch_number,
    cloth_name_or_id,
    patch_date,
    productive_length,
    bundle_count=1,
    loom_or_id=None,
    beam_or_id=None,
    remarks="",
    weft_yarn_rate_per_lb=None,
    weft_weight_per_meter=None,
    weft_rate_per_meter=None,
    lakhai_cost_per_meter=None,
    warping_sizing_cost_per_meter=None,
    warp_rate_per_meter=None,
    user=None,
    request=None,
):
    """
    Atomically records a cloth patch cut from a loom:
      1. Locks BeamLoading with select_for_update().
      2. Validates BeamLoading is active (Loaded or In Production).
      3. Validates/derives Beam and Loom matches.
      4. Advances BeamLoading and Beam to In Production if currently Loaded.
      5. Validates productive_length > 0.
      6. Creates ClothPatch record.
      7. Automatically ensures a ClothStock master exists for cloth_name.
    """
    loading_id = beam_loading_or_id.id if hasattr(beam_loading_or_id, "id") else beam_loading_or_id

    try:
        length_dec = Decimal(str(productive_length))
    except Exception:
        raise ValidationError({"productive_length": ["Invalid productive_length value."]})

    if length_dec <= Decimal("0.000000"):
        raise ValidationError({"productive_length": ["Productive length must be strictly positive (> 0)."]})

    with transaction.atomic():
        try:
            loading = (
                BeamLoading.objects
                .select_for_update()
                .select_related("beam", "loom")
                .get(id=loading_id)
            )
        except BeamLoading.DoesNotExist:
            raise ValidationError({"beam_loading": [f"BeamLoading #{loading_id} does not exist."]})

        if loading.status in [BeamLoading.StatusChoices.COMPLETED, BeamLoading.StatusChoices.EMPTY]:
            raise ValidationError({
                "beam_loading": [
                    f"BeamLoading #{loading.id} is already '{loading.status}'. "
                    f"Patches can only be recorded against active loading cycles."
                ]
            })

        # Resolve and validate Beam
        beam_id = beam_or_id.id if hasattr(beam_or_id, "id") else (beam_or_id or loading.beam_id)
        if beam_id != loading.beam_id:
            raise ValidationError({
                "beam": [
                    f"Selected Beam #{beam_id} does not match Beam #{loading.beam_id} "
                    f"mounted on BeamLoading #{loading.id}."
                ]
            })
        beam = Beam.objects.select_for_update().get(id=loading.beam_id)

        # Resolve and validate Loom
        loom_id = loom_or_id.id if hasattr(loom_or_id, "id") else (loom_or_id or loading.loom_id)
        if loom_id != loading.loom_id:
            raise ValidationError({
                "loom": [
                    f"Selected Loom #{loom_id} does not match Loom #{loading.loom_id} "
                    f"associated with BeamLoading #{loading.id}."
                ]
            })
        loom = Loom.objects.select_for_update().get(id=loading.loom_id)

        # Resolve ClothName
        if isinstance(cloth_name_or_id, ClothName):
            cloth_name_obj = cloth_name_or_id
        elif cloth_name_or_id:
            try:
                cloth_name_obj = ClothName.objects.get(id=cloth_name_or_id)
            except (ClothName.DoesNotExist, ValueError):
                # Check by name string or create on the fly
                cloth_name_obj = ClothName.objects.filter(name__iexact=str(cloth_name_or_id).strip()).first()
                if not cloth_name_obj:
                    cloth_name_obj = ClothName.objects.create(name=str(cloth_name_or_id).strip(), created_by=user)
        elif getattr(loading, "cloth_name", None):
            cloth_name_obj = loading.cloth_name
        elif getattr(loading, "cloth_quality", None) and str(loading.cloth_quality).strip():
            cloth_name_obj, _ = ClothName.objects.get_or_create(name=loading.cloth_quality.strip(), defaults={"created_by": user})
        else:
            raise ValidationError({"cloth_name": ["Cloth quality / name could not be resolved from active loading."]})

        # Advance BeamLoading and Beam to IN_PRODUCTION if currently LOADED
        if loading.status == BeamLoading.StatusChoices.LOADED:
            loading.status = BeamLoading.StatusChoices.IN_PRODUCTION
            loading.updated_by = user
            loading.save(update_fields=["status", "updated_by", "updated_at"])

        if beam.status != Beam.StatusChoices.IN_PRODUCTION:
            beam.status = Beam.StatusChoices.IN_PRODUCTION
            beam.updated_by = user
            beam.save(update_fields=["status", "updated_by", "updated_at"])

        if loom.status != Loom.StatusChoices.PRODUCTION:
            loom.status = Loom.StatusChoices.PRODUCTION
            loom.updated_by = user
            loom.save(update_fields=["status", "updated_by", "updated_at"])

        # Resolve target patch_number: if duplicate sequential roll code is submitted,
        # auto-increment sequence so multiple pieces cut from the same loom/beam cycle succeed seamlessly.
        import re
        target_patch_number = str(patch_number).strip() if patch_number else ""
        if target_patch_number and ClothPatch.objects.filter(patch_number=target_patch_number).exists():
            m = re.match(r"^(.*--)(\d+)$", target_patch_number)
            if m:
                prefix, num_str = m.group(1), m.group(2)
                seq = int(num_str) + 1
                while ClothPatch.objects.filter(patch_number=f"{prefix}{str(seq).zfill(len(num_str))}").exists():
                    seq += 1
                target_patch_number = f"{prefix}{str(seq).zfill(len(num_str))}"

        # Compute Cut-Patch Weft Rate per Meter & Weft Cost (using Loom Floor daily rate if omitted)
        weft_metrics = calculate_patch_weft_metrics(
            loading=loading,
            cloth_name_obj=cloth_name_obj,
            productive_length=length_dec,
            weft_yarn_rate_per_lb=weft_yarn_rate_per_lb,
            weft_weight_per_meter=weft_weight_per_meter,
            weft_rate_per_meter=weft_rate_per_meter,
        )

        resolved_lakhai_pm = _resolve_optional_decimal(lakhai_cost_per_meter, getattr(loading, "lakhai", None))
        resolved_warping_sizing_pm = _resolve_optional_decimal(
            warping_sizing_cost_per_meter,
            getattr(loading, "warping_sizing_cost_per_meter", None),
        )
        resolved_warp_rpm = _resolve_optional_decimal(
            warp_rate_per_meter,
            getattr(loading, "warp_rate_per_meter", None),
        )

        # Create ClothPatch
        try:
            patch = ClothPatch.objects.create(
                loom=loom,
                beam=beam,
                beam_loading=loading,
                patch_number=target_patch_number,
                cloth_name=cloth_name_obj,
                patch_date=patch_date,
                bundle_count=int(bundle_count or 1),
                productive_length=length_dec,
                weft_yarn_rate_per_lb=weft_metrics["weft_yarn_rate_per_lb"],
                weft_weight_per_meter=weft_metrics["weft_weight_per_meter"],
                weft_rate_per_meter=weft_metrics["weft_rate_per_meter"],
                weft_cost=weft_metrics["weft_cost"],
                lakhai_cost_per_meter=resolved_lakhai_pm,
                warping_sizing_cost_per_meter=resolved_warping_sizing_pm,
                warp_rate_per_meter=resolved_warp_rpm,
                remarks=remarks or "",
                created_by=user,
                updated_by=user,
            )
        except IntegrityError as exc:
            logger.error(f"IntegrityError creating ClothPatch: {exc}")
            raise ValidationError({"patch_number": [f"Patch number '{target_patch_number}' already exists."]})

        # Ensure ClothStock master row exists
        ClothStock.objects.get_or_create(
            cloth_name=cloth_name_obj,
            defaults={
                "total_length": Decimal("0.000000"),
                "created_by": user,
                "updated_by": user,
            }
        )

        log_activity(
            request=request,
            action="Create Cloth Patch",
            description=(
                f"Recorded ClothPatch '{patch.patch_number}' ({cloth_name_obj.name}, {patch.productive_length}m) "
                f"on Loom '{loom.loom_code}' from Beam '{beam.beam_number}' (Loading #{loading.id})."
            ),
            module="Factory – Cloth Production",
            status="Success",
            user=user,
        )

        return patch


def validate_patch_allocation(
    cloth_patch,
    new_length,
    cloth_stock=None,
    exclude_clean_id=None,
    exclude_defected_id=None,
):
    """
    Validates that:
      1. new_length is strictly positive (> 0).
      2. If cloth_stock is provided, its cloth_name matches cloth_patch.cloth_name.
      3. Total classified length (existing clean + existing defected + new_length)
         does not exceed cloth_patch.productive_length.
    """
    try:
        alloc_dec = Decimal(str(new_length))
    except Exception:
        raise ValidationError({"total_length": ["Invalid length value."]})

    if alloc_dec <= Decimal("0.000000"):
        raise ValidationError({"total_length": ["Allocated length must be strictly positive (> 0)."]})

    # Validate cloth_name consistency
    if cloth_stock:
        if cloth_stock.cloth_name_id != cloth_patch.cloth_name_id:
            raise ValidationError({
                "cloth_stock": [
                    f"Cloth stock cloth name '{cloth_stock.cloth_name.name}' does not match "
                    f"patch cloth name '{cloth_patch.cloth_name.name}'."
                ]
            })

    # Compute clean allocations for this patch
    clean_qs = CleanClothStock.objects.filter(cloth_patch=cloth_patch)
    if exclude_clean_id:
        clean_qs = clean_qs.exclude(id=exclude_clean_id)
    current_clean = clean_qs.aggregate(s=Sum("total_length"))["s"] or Decimal("0.000000")

    # Compute defected allocations for this patch
    defected_qs = DefectedClothStock.objects.filter(cloth_patch=cloth_patch)
    if exclude_defected_id:
        defected_qs = defected_qs.exclude(id=exclude_defected_id)
    current_defected = defected_qs.aggregate(s=Sum("total_length"))["s"] or Decimal("0.000000")

    current_sampled = max(Decimal("0.000000"), Decimal(str(getattr(cloth_patch, "sample_length", None) or 0)))

    already_classified = current_clean + current_defected + current_sampled
    proposed_total = already_classified + alloc_dec

    if proposed_total > cloth_patch.productive_length:
        remaining = cloth_patch.productive_length - already_classified
        if remaining < Decimal("0"):
            remaining = Decimal("0.000000")
        raise ValidationError({
            "total_length": [
                f"Proposed allocation of {alloc_dec}m exceeds available patch productive length. "
                f"Patch productive length: {cloth_patch.productive_length}m. "
                f"Already classified: {already_classified}m (Clean: {current_clean}m, Defected: {current_defected}m, Sample: {current_sampled}m). "
                f"Remaining unallocated: {remaining}m."
            ]
        })

    return alloc_dec


def resolve_loading_base_cost_per_meter(loading):
    """
    Resolve base cost per meter (Rs./m) for a BeamLoading excluding weft_rate_per_meter:
      Base Set Cost = Yarn Bags Cost (weft_cost) + Sizing Bill + Likhai Cost
      Base Cost Per Meter = Base Set Cost / Production Meters
    """
    if not loading:
        return Decimal("0.000000")

    weft = Decimal(str(loading.weft_cost or 0))
    sizing = Decimal(str(loading.sizing_bill or 0))
    likhai = Decimal(str(loading.likhai_cost or loading.lakhai or 0))
    so = getattr(loading, "sizing_outcome", None)
    if weft <= Decimal("0") and so and getattr(so, "yarn_outcome", None):
        weft = Decimal(str(getattr(so.yarn_outcome, "total_price", None) or 0))
    if sizing <= Decimal("0") and so:
        sizing = Decimal(str(getattr(so, "total_rate", None) or 0))

    if weft < Decimal("0"):
        weft = Decimal("0")
    if sizing < Decimal("0"):
        sizing = Decimal("0")
    if likhai < Decimal("0"):
        likhai = Decimal("0")

    base_total = weft + sizing + likhai

    meters = Decimal(str(loading.production_meters or 0))
    if meters <= Decimal("0") and loading.expected_length is not None and Decimal(str(loading.expected_length)) > Decimal("0"):
        meters = Decimal(str(loading.expected_length))
    if meters <= Decimal("0"):
        patch_sum = (
            ClothPatch.objects.filter(beam_loading=loading)
            .aggregate(s=Sum("productive_length"))["s"]
            or Decimal("0")
        )
        meters = patch_sum

    if base_total <= Decimal("0") or meters <= Decimal("0"):
        return Decimal("0.000000")

    return (base_total / meters).quantize(Decimal("0.000001"))


def resolve_patch_base_cost_per_meter(cloth_patch):
    """
    Resolve the non-weft base cost per meter (Rs./m) for a ClothPatch:
      Uses the 3 mounted per-meter components (Lakhai + Warping/Sizing Cost PM + Warp Rate PM)
      from the ClothPatch snapshot (falling back to BeamLoading fields).
      Falls back to total base set cost / meters only if none of those 3 per-meter rates exist.
    """
    loading = getattr(cloth_patch, "beam_loading", None)

    lakhai_pm = _resolve_optional_decimal(
        getattr(cloth_patch, "lakhai_cost_per_meter", None),
        getattr(loading, "lakhai", None) if loading else None,
    ) or Decimal("0.000000")
    warping_sizing_pm = _resolve_optional_decimal(
        getattr(cloth_patch, "warping_sizing_cost_per_meter", None),
        getattr(loading, "warping_sizing_cost_per_meter", None) if loading else None,
    ) or Decimal("0.000000")
    warp_pm = _resolve_optional_decimal(
        getattr(cloth_patch, "warp_rate_per_meter", None),
        getattr(loading, "warp_rate_per_meter", None) if loading else None,
    ) or Decimal("0.000000")

    direct_base_sum = (lakhai_pm + warping_sizing_pm + warp_pm).quantize(Decimal("0.000001"))
    if direct_base_sum > Decimal("0"):
        return direct_base_sum

    return resolve_loading_base_cost_per_meter(loading)


def resolve_patch_unit_cost_per_meter(cloth_patch):
    """
    Resolve the authoritative cost per meter (Rs./m) for a ClothPatch:
      If total_cost_override is set (from a split), returns total_cost_override / productive_length.
      Otherwise: Lakhai / m + Warping/Sizing Cost / m + Warp Rate / m + Weft Rate / m
    Falls back to legacy BeamLoading.cost_per_meter / BeamLoading.weft_rate_per_meter when
    neither per-meter base fields nor patch.weft_rate_per_meter are set.
    """
    cost_override = getattr(cloth_patch, "total_cost_override", None)
    productive = Decimal(str(getattr(cloth_patch, "productive_length", None) or 0))
    if cost_override is not None and productive > Decimal("0"):
        return (Decimal(str(cost_override)) / productive).quantize(Decimal("0.000001"))

    loading = getattr(cloth_patch, "beam_loading", None)
    patch_weft_rpm = Decimal(str(getattr(cloth_patch, "weft_rate_per_meter", None) or 0))
    if patch_weft_rpm < Decimal("0"):
        patch_weft_rpm = Decimal("0")

    base_cpm = resolve_patch_base_cost_per_meter(cloth_patch)

    if patch_weft_rpm > Decimal("0"):
        return (base_cpm + patch_weft_rpm).quantize(Decimal("0.000001"))

    if not loading:
        return base_cpm

    # Check if per-meter components exist directly on loading
    loading_lakhai = Decimal(str(getattr(loading, "lakhai", None) or 0))
    loading_ws = Decimal(str(getattr(loading, "warping_sizing_cost_per_meter", None) or 0))
    loading_warp = Decimal(str(getattr(loading, "warp_rate_per_meter", None) or 0))
    loading_weft_rpm = Decimal(str(getattr(loading, "weft_rate_per_meter", None) or 0))
    if loading_lakhai > Decimal("0") or loading_ws > Decimal("0") or loading_warp > Decimal("0"):
        return (base_cpm + max(Decimal("0"), loading_weft_rpm)).quantize(Decimal("0.000001"))

    if loading.cost_per_meter is not None and Decimal(str(loading.cost_per_meter)) > Decimal("0"):
        return Decimal(str(loading.cost_per_meter)).quantize(Decimal("0.000001"))

    if loading_weft_rpm > Decimal("0"):
        return (base_cpm + loading_weft_rpm).quantize(Decimal("0.000001"))

    return base_cpm


def resolve_patch_full_cost(cloth_patch):
    """
    Resolve the total original production cost (Rs.) carried by a ClothPatch.
    Honors total_cost_override for split child patches so divided costs sum cleanly.
    """
    cost_override = getattr(cloth_patch, "total_cost_override", None)
    if cost_override is not None:
        return Decimal(str(cost_override)).quantize(Decimal("0.000001"))
    productive = Decimal(str(getattr(cloth_patch, "productive_length", None) or 0))
    unit_cost = resolve_patch_unit_cost_per_meter(cloth_patch)
    return (productive * unit_cost).quantize(Decimal("0.000001"))


def resolve_patch_clean_unit_cost_per_meter(cloth_patch):
    """
    Effective unit cost per meter (Rs./m) for the clean/usable cloth of a ClothPatch.
    Merges defected and sample cloth cost into the remaining usable meters so 0 cost
    stays on defected/sampled cloth and full patch production cost is borne by clean cloth:
      effective_clean_unit_cost = full_patch_cost / (productive_length - defected_length - sample_length)
    """
    base_unit_cost = resolve_patch_unit_cost_per_meter(cloth_patch)
    productive = Decimal(str(getattr(cloth_patch, "productive_length", None) or 0))
    defected = max(Decimal("0"), Decimal(str(getattr(cloth_patch, "defected_allocated_length", None) or 0)))
    sampled = max(Decimal("0"), Decimal(str(getattr(cloth_patch, "sample_length", None) or 0)))
    usable = productive - defected - sampled
    if (defected > Decimal("0") or sampled > Decimal("0")) and productive > Decimal("0") and usable > Decimal("0"):
        full_cost = resolve_patch_full_cost(cloth_patch)
        return (full_cost / usable).quantize(Decimal("0.000001"))
    return base_unit_cost


def sync_patch_clean_stock_costs(cloth_patch_or_id):
    """
    Transactionally resynchronizes all CleanClothStock rows linked to a ClothPatch
    so the full patch production cost (including defected and sample meters' cost)
    is absorbed into its clean cloth stock, then resynchronizes affected ClothStock masters.
    """
    patch_id = cloth_patch_or_id.id if hasattr(cloth_patch_or_id, "id") else cloth_patch_or_id
    with transaction.atomic():
        patch = (
            ClothPatch.objects
            .select_for_update()
            .select_related("beam_loading__sizing_outcome__yarn_outcome")
            .get(id=patch_id)
        )
        clean_records = list(
            CleanClothStock.objects
            .select_for_update()
            .filter(cloth_patch=patch)
            .order_by("id")
        )
        if not clean_records:
            return

        productive = Decimal(str(patch.productive_length or 0))
        defected = max(Decimal("0"), Decimal(str(patch.defected_allocated_length or 0)))
        sampled = max(Decimal("0"), Decimal(str(patch.sample_length or 0)))
        usable = max(Decimal("0"), productive - defected - sampled)
        full_patch_cost = resolve_patch_full_cost(patch)
        clean_unit_cost = resolve_patch_clean_unit_cost_per_meter(patch)

        total_clean_alloc = sum(Decimal(str(r.total_length or 0)) for r in clean_records)
        is_fully_cleaned = usable > Decimal("0") and abs(total_clean_alloc - usable) <= Decimal("0.000001")

        running_cost = Decimal("0.000000")
        affected_stock_ids = set()
        last_idx = len(clean_records) - 1

        for idx, rec in enumerate(clean_records):
            rec_len = Decimal(str(rec.total_length or 0))
            if is_fully_cleaned and idx == last_idx and rec_len > Decimal("0"):
                line_cost = max(Decimal("0.000000"), (full_patch_cost - running_cost).quantize(Decimal("0.000001")))
                rec_unit = (line_cost / rec_len).quantize(Decimal("0.000001"))
            else:
                rec_unit = clean_unit_cost
                line_cost = (rec_len * rec_unit).quantize(Decimal("0.000001"))
                running_cost += line_cost

            rec.unit_cost_per_meter = rec_unit
            rec.total_cost = line_cost
            rec.save(update_fields=["unit_cost_per_meter", "total_cost", "updated_at"])
            affected_stock_ids.add(rec.cloth_stock_id)

        for sid in affected_stock_ids:
            sync_cloth_stock_clean_total(sid)


def sync_cloth_stock_clean_total(cloth_stock_or_id):
    """
    Transactionally recalculates ClothStock cumulative totals from all linked
    In-Stock CleanClothStock records (excluding Sold / Split patches):
      - total_length = SUM(clean.total_length) where cloth_patch.status not in ('Sold', 'Split')
      - total_stock_cost = SUM(clean.total_cost) where cloth_patch.status not in ('Sold', 'Split')
      - average_cost_per_meter = total_stock_cost / total_length (0 if total_length <= 0)
    Never includes defected, split, or sold patches in total_length or total_stock_cost.
    """
    stock_id = cloth_stock_or_id.id if hasattr(cloth_stock_or_id, "id") else cloth_stock_or_id
    with transaction.atomic():
        stock = ClothStock.objects.select_for_update().get(id=stock_id)
        agg = (
            CleanClothStock.objects
            .filter(cloth_stock=stock)
            .exclude(
                cloth_patch__status__in=[
                    ClothPatch.StatusChoices.SOLD,
                    ClothPatch.StatusChoices.SPLIT,
                ]
            )
            .aggregate(
                total_len=Sum("total_length"),
                total_cost=Sum("total_cost"),
            )
        )
        clean_sum = agg["total_len"] or Decimal("0.000000")
        cost_sum = agg["total_cost"] or Decimal("0.000000")
        if clean_sum > Decimal("0"):
            avg_cost = (cost_sum / clean_sum).quantize(Decimal("0.000001"))
        else:
            avg_cost = Decimal("0.000000")

        stock.total_length = clean_sum
        stock.total_stock_cost = cost_sum.quantize(Decimal("0.000001"))
        stock.average_cost_per_meter = avg_cost
        stock.save(update_fields=["total_length", "total_stock_cost", "average_cost_per_meter", "updated_at"])
        return stock


def sync_beam_loading_stock_costs(beam_loading_or_id):
    """
    When a BeamLoading's production set costs are edited, atomically resynchronize
    all linked CleanClothStock records and their consolidated ClothStock totals.
    Prevents duplicate cost additions or stale weighted averages.
    """
    loading_id = beam_loading_or_id.id if hasattr(beam_loading_or_id, "id") else beam_loading_or_id
    with transaction.atomic():
        patch_ids = list(
            CleanClothStock.objects
            .filter(cloth_patch__beam_loading_id=loading_id)
            .values_list("cloth_patch_id", flat=True)
            .distinct()
        )
        for pid in patch_ids:
            sync_patch_clean_stock_costs(pid)


def create_clean_cloth_stock(
    cloth_stock_or_id,
    cloth_patch_or_id,
    total_length,
    stock_date,
    remarks="",
    user=None,
    request=None,
):
    """
    Atomically allocates clean cloth stock from a patch.
    """
    stock_id = cloth_stock_or_id.id if hasattr(cloth_stock_or_id, "id") else cloth_stock_or_id
    patch_id = cloth_patch_or_id.id if hasattr(cloth_patch_or_id, "id") else cloth_patch_or_id

    with transaction.atomic():
        try:
            cloth_stock = ClothStock.objects.select_for_update().select_related("cloth_name").get(id=stock_id)
        except ClothStock.DoesNotExist:
            raise ValidationError({"cloth_stock": [f"ClothStock #{stock_id} does not exist."]})

        try:
            cloth_patch = (
                ClothPatch.objects
                .select_for_update()
                .select_related("cloth_name", "beam_loading__sizing_outcome__yarn_outcome")
                .get(id=patch_id)
            )
        except ClothPatch.DoesNotExist:
            raise ValidationError({"cloth_patch": [f"ClothPatch #{patch_id} does not exist."]})

        if cloth_patch.status in [ClothPatch.StatusChoices.SOLD, ClothPatch.StatusChoices.SPLIT]:
            raise ValidationError({
                "cloth_patch": [
                    f"ClothPatch '{cloth_patch.patch_number}' is '{cloth_patch.status}' and cannot be added to Clean stock."
                ]
            })

        alloc_dec = validate_patch_allocation(
            cloth_patch=cloth_patch,
            new_length=total_length,
            cloth_stock=cloth_stock,
        )

        unit_cost = resolve_patch_clean_unit_cost_per_meter(cloth_patch)
        line_cost = (alloc_dec * unit_cost).quantize(Decimal("0.000001"))

        clean_record = CleanClothStock.objects.create(
            cloth_stock=cloth_stock,
            cloth_patch=cloth_patch,
            total_length=alloc_dec,
            unit_cost_per_meter=unit_cost,
            total_cost=line_cost,
            stock_date=stock_date,
            remarks=remarks or "",
            created_by=user,
            updated_by=user,
        )

        sync_patch_clean_stock_costs(cloth_patch)
        clean_record.refresh_from_db()

        log_activity(
            request=request,
            action="Add Clean Cloth Stock",
            description=(
                f"Allocated {clean_record.total_length}m clean cloth to stock for '{cloth_stock.cloth_name.name}' "
                f"from Patch #{cloth_patch.patch_number}."
            ),
            module="Factory – Cloth Stock",
            status="Success",
            user=user,
        )

        return clean_record


def update_clean_cloth_stock(
    clean_stock_or_id,
    total_length=None,
    stock_date=None,
    remarks=None,
    user=None,
    request=None,
):
    """
    Atomically updates a clean cloth stock record.
    """
    rec_id = clean_stock_or_id.id if hasattr(clean_stock_or_id, "id") else clean_stock_or_id

    with transaction.atomic():
        try:
            clean_rec = (
                CleanClothStock.objects
                .select_for_update()
                .select_related("cloth_stock", "cloth_patch")
                .get(id=rec_id)
            )
        except CleanClothStock.DoesNotExist:
            raise ValidationError({"detail": f"CleanClothStock #{rec_id} does not exist."})

        # Lock the patch
        patch = ClothPatch.objects.select_for_update().get(id=clean_rec.cloth_patch_id)

        update_fields = ["updated_at"]
        if total_length is not None:
            alloc_dec = validate_patch_allocation(
                cloth_patch=patch,
                new_length=total_length,
                cloth_stock=clean_rec.cloth_stock,
                exclude_clean_id=clean_rec.id,
            )
            clean_rec.total_length = alloc_dec
            unit_cost = resolve_patch_clean_unit_cost_per_meter(patch)
            clean_rec.unit_cost_per_meter = unit_cost
            clean_rec.total_cost = (alloc_dec * unit_cost).quantize(Decimal("0.000001"))
            update_fields.extend(["total_length", "unit_cost_per_meter", "total_cost"])

        if stock_date is not None:
            clean_rec.stock_date = stock_date
            update_fields.append("stock_date")

        if remarks is not None:
            clean_rec.remarks = remarks
            update_fields.append("remarks")

        if user:
            clean_rec.updated_by = user
            update_fields.append("updated_by")

        clean_rec.save(update_fields=update_fields)

        sync_patch_clean_stock_costs(patch)
        clean_rec.refresh_from_db()

        log_activity(
            request=request,
            action="Update Clean Cloth Stock",
            description=f"Updated CleanClothStock #{clean_rec.id} ({clean_rec.total_length}m).",
            module="Factory – Cloth Stock",
            status="Success",
            user=user,
        )

        return clean_rec


def delete_clean_cloth_stock(clean_stock_or_id, user=None, request=None):
    """
    Atomically deletes a clean cloth stock record and resynchronizes total_length.
    """
    rec_id = clean_stock_or_id.id if hasattr(clean_stock_or_id, "id") else clean_stock_or_id

    with transaction.atomic():
        try:
            clean_rec = (
                CleanClothStock.objects
                .select_for_update()
                .select_related("cloth_stock")
                .get(id=rec_id)
            )
        except CleanClothStock.DoesNotExist:
            raise ValidationError({"detail": f"CleanClothStock #{rec_id} does not exist."})

        stock = clean_rec.cloth_stock
        patch_id = clean_rec.cloth_patch_id
        clean_rec.delete()
        sync_cloth_stock_clean_total(stock)
        if patch_id:
            sync_patch_clean_stock_costs(patch_id)

        log_activity(
            request=request,
            action="Delete Clean Cloth Stock",
            description=f"Deleted CleanClothStock #{rec_id}.",
            module="Factory – Cloth Stock",
            status="Success",
            user=user,
        )


def create_defected_cloth_stock(
    cloth_stock_or_id,
    cloth_patch_or_id,
    defect_type,
    total_length,
    stock_date,
    defect_description="",
    remarks="",
    user=None,
    request=None,
):
    """
    Atomically records a defected cloth stock record linked to a patch.
    """
    stock_id = cloth_stock_or_id.id if hasattr(cloth_stock_or_id, "id") else cloth_stock_or_id
    patch_id = cloth_patch_or_id.id if hasattr(cloth_patch_or_id, "id") else cloth_patch_or_id

    if not str(defect_type or "").strip():
        raise ValidationError({"defect_type": ["Defect type cannot be blank."]})

    with transaction.atomic():
        try:
            cloth_stock = ClothStock.objects.select_for_update().select_related("cloth_name").get(id=stock_id)
        except ClothStock.DoesNotExist:
            raise ValidationError({"cloth_stock": [f"ClothStock #{stock_id} does not exist."]})

        try:
            cloth_patch = ClothPatch.objects.select_for_update().select_related("cloth_name").get(id=patch_id)
        except ClothPatch.DoesNotExist:
            raise ValidationError({"cloth_patch": [f"ClothPatch #{patch_id} does not exist."]})

        if cloth_patch.status in [ClothPatch.StatusChoices.SOLD, ClothPatch.StatusChoices.SPLIT]:
            raise ValidationError({
                "cloth_patch": [
                    f"ClothPatch '{cloth_patch.patch_number}' is '{cloth_patch.status}' and cannot be marked Defected."
                ]
            })

        alloc_dec = validate_patch_allocation(
            cloth_patch=cloth_patch,
            new_length=total_length,
            cloth_stock=cloth_stock,
        )

        defected_record = DefectedClothStock.objects.create(
            cloth_stock=cloth_stock,
            cloth_patch=cloth_patch,
            defect_type=str(defect_type).strip(),
            defect_description=defect_description or "",
            total_length=alloc_dec,
            stock_date=stock_date,
            remarks=remarks or "",
            created_by=user,
            updated_by=user,
        )

        # Merge defected cloth cost into any clean stock allocated from this patch
        sync_patch_clean_stock_costs(cloth_patch)

        log_activity(
            request=request,
            action="Add Defected Cloth Stock",
            description=(
                f"Recorded defect '{defected_record.defect_type}' ({defected_record.total_length}m) "
                f"for '{cloth_stock.cloth_name.name}' from Patch #{cloth_patch.patch_number}."
            ),
            module="Factory – Defected Stock",
            status="Success",
            user=user,
        )

        return defected_record


def update_defected_cloth_stock(
    defected_stock_or_id,
    defect_type=None,
    total_length=None,
    stock_date=None,
    defect_description=None,
    remarks=None,
    user=None,
    request=None,
):
    """
    Atomically updates a defected cloth stock record.
    """
    rec_id = defected_stock_or_id.id if hasattr(defected_stock_or_id, "id") else defected_stock_or_id

    with transaction.atomic():
        try:
            defected_rec = (
                DefectedClothStock.objects
                .select_for_update()
                .select_related("cloth_stock", "cloth_patch")
                .get(id=rec_id)
            )
        except DefectedClothStock.DoesNotExist:
            raise ValidationError({"detail": f"DefectedClothStock #{rec_id} does not exist."})

        patch = ClothPatch.objects.select_for_update().get(id=defected_rec.cloth_patch_id)

        update_fields = ["updated_at"]
        if defect_type is not None:
            if not str(defect_type).strip():
                raise ValidationError({"defect_type": ["Defect type cannot be blank."]})
            defected_rec.defect_type = str(defect_type).strip()
            update_fields.append("defect_type")

        if defect_description is not None:
            defected_rec.defect_description = defect_description
            update_fields.append("defect_description")

        if total_length is not None:
            alloc_dec = validate_patch_allocation(
                cloth_patch=patch,
                new_length=total_length,
                cloth_stock=defected_rec.cloth_stock,
                exclude_defected_id=defected_rec.id,
            )
            defected_rec.total_length = alloc_dec
            update_fields.append("total_length")

        if stock_date is not None:
            defected_rec.stock_date = stock_date
            update_fields.append("stock_date")

        if remarks is not None:
            defected_rec.remarks = remarks
            update_fields.append("remarks")

        if user:
            defected_rec.updated_by = user
            update_fields.append("updated_by")

        defected_rec.save(update_fields=update_fields)

        # Re-sync clean stock costs on this patch if defect length changed
        sync_patch_clean_stock_costs(patch)

        log_activity(
            request=request,
            action="Update Defected Cloth Stock",
            description=f"Updated DefectedClothStock #{defected_rec.id} ({defected_rec.total_length}m).",
            module="Factory – Defected Stock",
            status="Success",
            user=user,
        )

        return defected_rec


def delete_defected_cloth_stock(defected_stock_or_id, user=None, request=None):
    """
    Atomically deletes a defected cloth stock record.
    """
    rec_id = defected_stock_or_id.id if hasattr(defected_stock_or_id, "id") else defected_stock_or_id

    with transaction.atomic():
        try:
            defected_rec = DefectedClothStock.objects.select_for_update().get(id=rec_id)
        except DefectedClothStock.DoesNotExist:
            raise ValidationError({"detail": f"DefectedClothStock #{rec_id} does not exist."})

        patch_id = defected_rec.cloth_patch_id
        defected_rec.delete()
        if patch_id:
            sync_patch_clean_stock_costs(patch_id)

        log_activity(
            request=request,
            action="Delete Defected Cloth Stock",
            description=f"Deleted DefectedClothStock #{rec_id}.",
            module="Factory – Defected Stock",
            status="Success",
            user=user,
        )


def create_cloth_outgoing(
    cloth_name_or_id,
    patch_ids,
    outgoing_date,
    customer_or_id=None,
    rate_per_meter=None,
    payment_type=ClothOutgoing.PaymentTypeChoices.CASH,
    credit_days=None,
    due_date=None,
    payment_method="Cash",
    bank_account_or_id=None,
    reference_number="",
    vehicle_no="",
    remarks="",
    user=None,
    request=None,
):
    """
    Atomically creates a ClothOutgoing dispatch from selected ClothPatch rolls (Thans)
    for a single Cloth Quality, snapshots itemized Than records, marks all selected
    ClothPatch rows as Sold, syncs ClothStock, and posts to Customer Ledger (ClothSale
    + optional Cash ClothCustomerPayment with BankAccount credit sync).
    """
    if not patch_ids:
        raise ValidationError({"patch_ids": ["Please select at least one cloth patch to dispatch."]})

    seen_ids = []
    seen_set = set()
    for raw_pid in patch_ids:
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            raise ValidationError({"patch_ids": [f"Invalid patch ID '{raw_pid}'."]})
        if pid not in seen_set:
            seen_set.add(pid)
            seen_ids.append(pid)

    cloth_id = cloth_name_or_id.id if hasattr(cloth_name_or_id, "id") else cloth_name_or_id
    try:
        cloth_name_obj = ClothName.objects.get(id=cloth_id)
    except (ClothName.DoesNotExist, TypeError, ValueError):
        raise ValidationError({"cloth_name": ["Please select a valid cloth quality."]})

    customer_obj = None
    if customer_or_id:
        from factory.sales.customer.models import Customer
        cust_id = customer_or_id.id if hasattr(customer_or_id, "id") else customer_or_id
        try:
            customer_obj = Customer.objects.get(id=cust_id)
        except (Customer.DoesNotExist, TypeError, ValueError):
            raise ValidationError({"customer": [f"Customer #{cust_id} does not exist."]})

    raw_pt = str(payment_type or "Cash").strip().lower()
    if raw_pt == "credit":
        resolved_payment_type = ClothOutgoing.PaymentTypeChoices.CREDIT
    elif raw_pt == "cash":
        resolved_payment_type = ClothOutgoing.PaymentTypeChoices.CASH
    else:
        raise ValidationError({"payment_type": ["Payment type must be either 'Cash' or 'Credit'."]})

    resolved_credit_days = None
    resolved_due_date = outgoing_date
    if resolved_payment_type == ClothOutgoing.PaymentTypeChoices.CREDIT:
        if not customer_obj:
            raise ValidationError({"customer": ["Customer is required when selling on Credit."]})
        if credit_days in (None, ""):
            raise ValidationError({"credit_days": ["Credit days (after how many days payment is due) is required for Credit sales."]})
        try:
            resolved_credit_days = int(credit_days)
        except (TypeError, ValueError):
            raise ValidationError({"credit_days": ["Credit days must be a whole number of days."]})
        if resolved_credit_days <= 0:
            raise ValidationError({"credit_days": ["Credit days must be greater than 0."]})
        if due_date:
            resolved_due_date = due_date
        elif outgoing_date:
            resolved_due_date = outgoing_date + timedelta(days=resolved_credit_days)

    rate_dec = None
    if rate_per_meter is not None and str(rate_per_meter).strip() != "":
        try:
            rate_dec = Decimal(str(rate_per_meter)).quantize(Decimal("0.000001"))
        except Exception:
            raise ValidationError({"rate_per_meter": ["Invalid sell price per meter value."]})
        if rate_dec < Decimal("0"):
            raise ValidationError({"rate_per_meter": ["Sell price per meter cannot be negative."]})

    if (customer_obj or resolved_payment_type == ClothOutgoing.PaymentTypeChoices.CREDIT) and (
        rate_dec is None or rate_dec <= Decimal("0")
    ):
        raise ValidationError({"rate_per_meter": ["Please enter sell price per meter (> 0) for customer outgoing."]})

    bank_account_obj = None
    if bank_account_or_id and resolved_payment_type == ClothOutgoing.PaymentTypeChoices.CASH:
        from factory.bank_account.models import BankAccount
        ba_id = bank_account_or_id.id if hasattr(bank_account_or_id, "id") else bank_account_or_id
        try:
            bank_account_obj = BankAccount.objects.get(id=ba_id)
        except (BankAccount.DoesNotExist, TypeError, ValueError):
            raise ValidationError({"bank_account": [f"Bank Account #{ba_id} does not exist."]})

    with transaction.atomic():
        patches_qs = (
            ClothPatch.objects
            .select_for_update()
            .select_related("cloth_name", "loom", "beam", "beam_loading__sizing_outcome")
            .filter(id__in=seen_ids)
        )
        patches_by_id = {p.id: p for p in patches_qs}
        missing_ids = [pid for pid in seen_ids if pid not in patches_by_id]
        if missing_ids:
            raise ValidationError({"patch_ids": [f"Cloth patches not found: {missing_ids}"]})

        ordered_patches = [patches_by_id[pid] for pid in seen_ids]

        already_sold = [
            p.patch_number
            for p in ordered_patches
            if p.status in [ClothPatch.StatusChoices.SOLD, ClothPatch.StatusChoices.SPLIT]
        ]
        if already_sold:
            raise ValidationError({
                "patch_ids": [
                    f"Patch(es) are already Sold or Split and cannot be dispatched: {', '.join(already_sold)}."
                ]
            })

        wrong_quality = [p.patch_number for p in ordered_patches if p.cloth_name_id != cloth_name_obj.id]
        if wrong_quality:
            raise ValidationError({
                "patch_ids": [
                    f"Patch(es) do not belong to quality '{cloth_name_obj.name}': {', '.join(wrong_quality)}."
                ]
            })

        item_rows = []
        total_meters = Decimal("0.000000")
        for idx, p in enumerate(ordered_patches, start=1):
            productive = Decimal(str(p.productive_length or 0))
            defected = max(Decimal("0"), Decimal(str(p.defected_allocated_length or 0)))
            sampled = max(Decimal("0"), Decimal(str(p.sample_length or 0)))
            usable_meters = max(
                Decimal("0.000000"),
                (productive - defected - sampled).quantize(Decimal("0.000000")),
            )
            if usable_meters <= Decimal("0.000000"):
                raise ValidationError({
                    "patch_ids": [
                        f"Patch '{p.patch_number}' has 0 usable meters remaining and cannot be dispatched."
                    ]
                })
            unit_cost = resolve_patch_clean_unit_cost_per_meter(p)
            line_cost = resolve_patch_full_cost(p)
            total_meters += usable_meters
            set_no = ""
            if p.beam_loading and p.beam_loading.sizing_outcome:
                set_no = p.beam_loading.sizing_outcome.set_no or ""
            item_rows.append({
                "cloth_patch": p,
                "than_number": idx,
                "patch_number": p.patch_number,
                "set_no": set_no,
                "loom_code": p.loom.loom_code if p.loom else "",
                "beam_number": p.beam.beam_number if p.beam else "",
                "patch_date": p.patch_date,
                "meters": usable_meters,
                "unit_cost_per_meter": unit_cost,
                "total_cost": line_cost,
            })

        total_amount = (
            (total_meters * rate_dec).quantize(Decimal("0.01"))
            if rate_dec is not None and rate_dec > Decimal("0")
            else Decimal("0.00")
        )

        outgoing = ClothOutgoing.objects.create(
            cloth_name=cloth_name_obj,
            customer=customer_obj,
            outgoing_date=outgoing_date,
            no_of_patches=len(item_rows),
            total_meters=total_meters.quantize(Decimal("0.000000")),
            rate_per_meter=rate_dec,
            total_amount=total_amount,
            payment_type=resolved_payment_type,
            credit_days=resolved_credit_days,
            due_date=resolved_due_date,
            vehicle_no=(vehicle_no or "").strip(),
            remarks=(remarks or "").strip(),
            created_by=user,
            updated_by=user,
        )

        # Sync to Customer Ledger (ClothSale + immediate ClothCustomerPayment if Cash)
        if customer_obj and rate_dec is not None and total_amount > Decimal("0.00"):
            from factory.sales.customer_ledger.models import ClothSale, ClothCustomerPayment

            sale = ClothSale.objects.create(
                customer=customer_obj,
                cloth_name=cloth_name_obj,
                sale_date=outgoing_date,
                quantity_meters=total_meters.quantize(Decimal("0.0001")),
                rate_per_meter=rate_dec.quantize(Decimal("0.0001")),
                total_amount=total_amount,
                payment_type=resolved_payment_type,
                credit_days=resolved_credit_days,
                due_date=resolved_due_date,
                status=ClothSale.StatusChoices.DISPATCHED,
                delivery_challan_no=outgoing.outgoing_number,
                vehicle_no=outgoing.vehicle_no,
                notes=outgoing.remarks or f"Cloth Outgoing {outgoing.outgoing_number} ({outgoing.no_of_patches} Thans)",
                deduct_from_stock=False,
                created_by=user,
                updated_by=user,
            )
            outgoing.cloth_sale = sale
            outgoing.save(update_fields=["cloth_sale"])

            if resolved_payment_type == ClothOutgoing.PaymentTypeChoices.CASH:
                pm = (payment_method or ClothCustomerPayment.PaymentMethod.CASH).strip()
                valid_pms = dict(ClothCustomerPayment.PaymentMethod.choices)
                if pm not in valid_pms:
                    pm = ClothCustomerPayment.PaymentMethod.CASH
                ClothCustomerPayment.objects.create(
                    customer=customer_obj,
                    cloth_sale=sale,
                    bank_account=bank_account_obj,
                    amount=total_amount,
                    payment_date=outgoing_date,
                    payment_method=pm,
                    reference_number=(reference_number or "").strip() or outgoing.outgoing_number,
                    cheque_status=ClothCustomerPayment.ChequeStatus.APPROVED,
                    notes=f"Cash payment for Cloth Outgoing {outgoing.outgoing_number}",
                    created_by=user,
                )

        for row in item_rows:
            ClothOutgoingItem.objects.create(outgoing=outgoing, **row)
            p = row["cloth_patch"]
            p.status = ClothPatch.StatusChoices.SOLD
            p.updated_by = user
            p.save(update_fields=["status", "updated_by", "updated_at"])

        # Minus sold CleanClothStock meters & cost from consolidated ClothStock
        affected_stock_ids = set(
            ClothStock.objects.filter(cloth_name=cloth_name_obj).values_list("id", flat=True)
        )
        affected_stock_ids.update(
            CleanClothStock.objects.filter(cloth_patch_id__in=seen_ids).values_list("cloth_stock_id", flat=True)
        )
        for sid in affected_stock_ids:
            sync_cloth_stock_clean_total(sid)

        log_activity(
            request=request,
            action="Create Cloth Outgoing",
            description=(
                f"Dispatched Cloth Outgoing {outgoing.outgoing_number}: "
                f"{outgoing.no_of_patches} patches / {outgoing.total_meters}m ({cloth_name_obj.name})."
            ),
            module="Factory – Cloth Outgoing",
            status="Success",
            user=user,
        )

        return outgoing


def delete_cloth_outgoing(outgoing_or_id, user=None, request=None):
    """
    Atomically deletes a ClothOutgoing dispatch and reverts linked ClothPatch statuses
    back to In Stock.
    """
    out_id = outgoing_or_id.id if hasattr(outgoing_or_id, "id") else outgoing_or_id
    with transaction.atomic():
        try:
            outgoing = ClothOutgoing.objects.select_for_update().get(id=out_id)
        except ClothOutgoing.DoesNotExist:
            raise ValidationError({"detail": f"ClothOutgoing #{out_id} does not exist."})

        patch_ids = list(outgoing.items.values_list("cloth_patch_id", flat=True))
        cloth_name_id = outgoing.cloth_name_id
        if patch_ids:
            patches = list(ClothPatch.objects.select_for_update().filter(id__in=patch_ids))
            for p in patches:
                p.status = ClothPatch.StatusChoices.IN_STOCK
                p.updated_by = user
                p.save(update_fields=["status", "updated_by", "updated_at"])

        affected_stock_ids = set(
            ClothStock.objects.filter(cloth_name_id=cloth_name_id).values_list("id", flat=True)
        )
        if patch_ids:
            affected_stock_ids.update(
                CleanClothStock.objects.filter(cloth_patch_id__in=patch_ids).values_list("cloth_stock_id", flat=True)
            )
        for sid in affected_stock_ids:
            sync_cloth_stock_clean_total(sid)

        if outgoing.cloth_sale_id:
            sale = outgoing.cloth_sale
            outgoing.cloth_sale = None
            outgoing.save(update_fields=["cloth_sale"])
            for pay in list(sale.payments.all()):
                pay.delete()
            sale.delete()

        out_no = outgoing.outgoing_number
        outgoing.delete()

        log_activity(
            request=request,
            action="Delete Cloth Outgoing",
            description=f"Cancelled/deleted Cloth Outgoing {out_no} and restored {len(patch_ids)} patches to In Stock.",
            module="Factory – Cloth Outgoing",
            status="Success",
            user=user,
        )


def sample_cloth_patch(
    cloth_patch_or_id,
    sample_length,
    sample_date=None,
    recipient="",
    remarks="",
    user=None,
    request=None,
):
    """
    Atomically deducts a sample cut from a ClothPatch so remaining usable cloth
    bears the entire original production cost:
      - Example: 10m patch (cost Rs. 100 -> Rs. 10/m), remove 2m sample ->
        usable cloth becomes 8m bearing full Rs. 100 (Rs. 12.50/m).
      - Automatically trims existing CleanClothStock allocations if sample eats into
        already-cleaned meters, and resynchronizes unit/total costs & ClothStock.
    """
    patch_id = cloth_patch_or_id.id if hasattr(cloth_patch_or_id, "id") else cloth_patch_or_id

    try:
        sample_dec = Decimal(str(sample_length)).quantize(Decimal("0.000000"))
    except Exception:
        raise ValidationError({"sample_length": ["Invalid sample length value."]})

    if sample_dec <= Decimal("0"):
        raise ValidationError({"sample_length": ["Sample length must be greater than 0."]})

    with transaction.atomic():
        try:
            patch = (
                ClothPatch.objects
                .select_for_update()
                .select_related("cloth_name", "beam_loading__sizing_outcome__yarn_outcome")
                .get(id=patch_id)
            )
        except ClothPatch.DoesNotExist:
            raise ValidationError({"cloth_patch": [f"ClothPatch #{patch_id} does not exist."]})

        if patch.status != ClothPatch.StatusChoices.IN_STOCK:
            raise ValidationError({
                "cloth_patch": [
                    f"Cannot take a sample from Patch '{patch.patch_number}' because its status is '{patch.status}'."
                ]
            })

        productive = Decimal(str(patch.productive_length or 0))
        defected = max(Decimal("0"), Decimal(str(patch.defected_allocated_length or 0)))
        already_sampled = max(Decimal("0"), Decimal(str(patch.sample_length or 0)))
        usable_before = max(Decimal("0"), productive - defected - already_sampled)

        if sample_dec >= usable_before:
            raise ValidationError({
                "sample_length": [
                    f"Sample length ({sample_dec}m) must be strictly less than remaining usable cloth "
                    f"({usable_before}m) so remaining fabric can bear the patch cost."
                ]
            })

        s_date = sample_date or timezone.localdate()
        sample_rec = ClothPatchSample.objects.create(
            cloth_patch=patch,
            sample_length=sample_dec,
            sample_date=s_date,
            recipient=(recipient or "").strip(),
            remarks=(remarks or "").strip(),
            created_by=user,
        )

        patch.sample_length = (already_sampled + sample_dec).quantize(Decimal("0.000000"))
        if user:
            patch.updated_by = user
            patch.save(update_fields=["sample_length", "updated_by", "updated_at"])
        else:
            patch.save(update_fields=["sample_length", "updated_at"])

        clean_records = list(
            CleanClothStock.objects
            .select_for_update()
            .filter(cloth_patch=patch)
            .order_by("-id")
        )
        clean_total_before = sum(Decimal(str(r.total_length or 0)) for r in clean_records)
        usable_after = usable_before - sample_dec
        affected_stock_ids = set(
            ClothStock.objects.filter(cloth_name=patch.cloth_name).values_list("id", flat=True)
        )
        for rec in clean_records:
            affected_stock_ids.add(rec.cloth_stock_id)

        if clean_total_before > usable_after:
            to_trim = clean_total_before - usable_after
            for rec in clean_records:
                if to_trim <= Decimal("0.000000"):
                    break
                rec_len = Decimal(str(rec.total_length or 0))
                if rec_len <= to_trim + Decimal("0.000001"):
                    to_trim -= rec_len
                    rec.delete()
                else:
                    rec.total_length = (rec_len - to_trim).quantize(Decimal("0.000000"))
                    to_trim = Decimal("0.000000")
                    if user:
                        rec.updated_by = user
                        rec.save(update_fields=["total_length", "updated_by", "updated_at"])
                    else:
                        rec.save(update_fields=["total_length", "updated_at"])

        sync_patch_clean_stock_costs(patch)
        for sid in affected_stock_ids:
            sync_cloth_stock_clean_total(sid)

        log_activity(
            request=request,
            action="Sample Cloth Patch",
            description=(
                f"Removed {sample_dec}m sample from Patch '{patch.patch_number}' "
                f"(usable remaining: {usable_after}m bearing full patch cost)."
            ),
            module="Factory – Cloth Stock",
            status="Success",
            user=user,
        )

        patch.refresh_from_db()
        return patch, sample_rec


def _generate_split_child_patch_number(parent_patch_number, index, custom_number=""):
    candidate = (custom_number or "").strip()
    if candidate:
        if ClothPatch.objects.filter(patch_number=candidate).exists():
            raise ValidationError({"parts": [f"Patch number '{candidate}' already exists."]})
        return candidate

    suffix_char = chr(65 + index) if index < 26 else f"P{index + 1}"
    candidate = f"{parent_patch_number}-{suffix_char}"
    counter = 2
    while ClothPatch.objects.filter(patch_number=candidate).exists():
        candidate = f"{parent_patch_number}-{suffix_char}{counter}"
        counter += 1
    return candidate


def split_cloth_patch(
    cloth_patch_or_id,
    parts,
    split_date=None,
    remarks="",
    user=None,
    request=None,
):
    """
    Atomically splits a ClothPatch into 2 or more smaller ClothPatch rolls whose
    lengths sum to the original patch's remaining usable cloth, dividing the parent's
    full production cost proportionally across each child roll:
      - Example: 10m patch (cost Rs. 100) split into 5m + 5m ->
        creates two 5m child patches each bearing Rs. 50 (Rs. 10/m).
      - Parent patch is marked status = 'Split' (preserving loom/beam production record).
      - Any CleanClothStock on the parent is transferred proportionally to the children
        and ClothStock totals are resynchronized.
    """
    patch_id = cloth_patch_or_id.id if hasattr(cloth_patch_or_id, "id") else cloth_patch_or_id

    if not isinstance(parts, list) or len(parts) < 2:
        raise ValidationError({"parts": ["Please provide at least 2 piece lengths to split the patch."]})

    parsed_parts = []
    total_split_len = Decimal("0.000000")
    for idx, raw in enumerate(parts):
        if isinstance(raw, dict):
            raw_len = raw.get("length", raw.get("meters", raw.get("productive_length")))
            custom_no = raw.get("patch_number") or raw.get("patchNumber") or ""
            part_remarks = raw.get("remarks") or ""
        else:
            raw_len = raw
            custom_no = ""
            part_remarks = ""

        try:
            part_len = Decimal(str(raw_len)).quantize(Decimal("0.000000"))
        except Exception:
            raise ValidationError({"parts": [f"Invalid length in split part #{idx + 1}."]})

        if part_len <= Decimal("0.000000"):
            raise ValidationError({"parts": [f"Split piece #{idx + 1} must be greater than 0 meters."]})

        parsed_parts.append({
            "length": part_len,
            "custom_no": custom_no,
            "remarks": part_remarks,
        })
        total_split_len += part_len

    with transaction.atomic():
        try:
            patch = (
                ClothPatch.objects
                .select_for_update()
                .select_related("loom", "beam", "beam_loading__sizing_outcome__yarn_outcome", "cloth_name")
                .get(id=patch_id)
            )
        except ClothPatch.DoesNotExist:
            raise ValidationError({"cloth_patch": [f"ClothPatch #{patch_id} does not exist."]})

        if patch.status != ClothPatch.StatusChoices.IN_STOCK:
            raise ValidationError({
                "cloth_patch": [
                    f"Cannot split Patch '{patch.patch_number}' because its status is '{patch.status}'."
                ]
            })

        productive = Decimal(str(patch.productive_length or 0))
        defected = max(Decimal("0"), Decimal(str(patch.defected_allocated_length or 0)))
        sampled = max(Decimal("0"), Decimal(str(patch.sample_length or 0)))
        usable_before = max(Decimal("0"), productive - defected - sampled)

        if usable_before <= Decimal("0"):
            raise ValidationError({"cloth_patch": ["This patch has 0 usable meters remaining to split."]})

        if abs(total_split_len - usable_before) > Decimal("0.000100"):
            raise ValidationError({
                "parts": [
                    f"Split piece lengths sum to {total_split_len}m, which must equal the patch's usable length ({usable_before}m)."
                ]
            })

        full_parent_cost = resolve_patch_full_cost(patch)
        effective_unit_cost = (full_parent_cost / total_split_len).quantize(Decimal("0.000001"))

        parent_weft_cost = Decimal(str(patch.weft_cost or 0))
        parent_clean_records = list(
            CleanClothStock.objects
            .select_for_update()
            .filter(cloth_patch=patch)
            .order_by("id")
        )
        total_parent_clean = sum(Decimal(str(r.total_length or 0)) for r in parent_clean_records)
        target_stock = (
            parent_clean_records[0].cloth_stock
            if parent_clean_records
            else ClothStock.objects.filter(cloth_name=patch.cloth_name).first()
        )
        if not target_stock:
            target_stock, _ = ClothStock.objects.get_or_create(
                cloth_name=patch.cloth_name,
                defaults={"total_length": Decimal("0.000000"), "created_by": user, "updated_by": user},
            )
        clean_stock_date = (
            split_date
            or (parent_clean_records[0].stock_date if parent_clean_records else None)
            or patch.patch_date
        )

        affected_stock_ids = {target_stock.id}
        for rec in parent_clean_records:
            affected_stock_ids.add(rec.cloth_stock_id)
            rec.delete()

        remaining_clean_to_assign = min(usable_before, total_parent_clean)
        is_fully_clean_split = abs(total_parent_clean - usable_before) <= Decimal("0.000100")

        children = []
        running_cost = Decimal("0.000000")
        running_weft_cost = Decimal("0.000000")
        last_idx = len(parsed_parts) - 1

        for idx, p_info in enumerate(parsed_parts):
            c_len = p_info["length"]
            if idx == last_idx:
                c_total_cost = max(Decimal("0.000000"), (full_parent_cost - running_cost).quantize(Decimal("0.000001")))
                c_weft_cost = max(Decimal("0.000000"), (parent_weft_cost - running_weft_cost).quantize(Decimal("0.000001")))
            else:
                ratio = c_len / total_split_len
                c_total_cost = (full_parent_cost * ratio).quantize(Decimal("0.000001"))
                c_weft_cost = (parent_weft_cost * ratio).quantize(Decimal("0.000001"))
                running_cost += c_total_cost
                running_weft_cost += c_weft_cost

            c_patch_no = _generate_split_child_patch_number(patch.patch_number, idx, p_info["custom_no"])
            c_note = p_info["remarks"] or (
                f"{remarks.strip()} | " if remarks and remarks.strip() else ""
            ) + f"Split from {patch.patch_number} ({c_len}m of {usable_before}m)"

            child = ClothPatch.objects.create(
                parent_patch=patch,
                loom=patch.loom,
                beam=patch.beam,
                beam_loading=patch.beam_loading,
                patch_number=c_patch_no,
                cloth_name=patch.cloth_name,
                patch_date=patch.patch_date,
                bundle_count=1,
                productive_length=c_len,
                weft_yarn_rate_per_lb=patch.weft_yarn_rate_per_lb,
                weft_weight_per_meter=patch.weft_weight_per_meter,
                weft_rate_per_meter=patch.weft_rate_per_meter,
                weft_cost=c_weft_cost,
                lakhai_cost_per_meter=patch.lakhai_cost_per_meter,
                warping_sizing_cost_per_meter=patch.warping_sizing_cost_per_meter,
                warp_rate_per_meter=patch.warp_rate_per_meter,
                total_cost_override=c_total_cost,
                status=ClothPatch.StatusChoices.IN_STOCK,
                remarks=c_note,
                created_by=user,
                updated_by=user,
            )
            children.append(child)

            if is_fully_clean_split:
                alloc_clean = c_len
            elif remaining_clean_to_assign > Decimal("0.000000"):
                alloc_clean = min(c_len, remaining_clean_to_assign).quantize(Decimal("0.000000"))
                remaining_clean_to_assign -= alloc_clean
            else:
                alloc_clean = Decimal("0.000000")

            if alloc_clean > Decimal("0.000000"):
                c_unit = (c_total_cost / c_len).quantize(Decimal("0.000001")) if c_len > Decimal("0") else effective_unit_cost
                alloc_cost = c_total_cost if alloc_clean == c_len else (alloc_clean * c_unit).quantize(Decimal("0.000001"))
                CleanClothStock.objects.create(
                    cloth_stock=target_stock,
                    cloth_patch=child,
                    total_length=alloc_clean,
                    unit_cost_per_meter=c_unit,
                    total_cost=alloc_cost,
                    stock_date=clean_stock_date,
                    remarks=f"Split from {patch.patch_number}",
                    created_by=user,
                    updated_by=user,
                )

        patch.status = ClothPatch.StatusChoices.SPLIT
        child_list_str = ", ".join(f"{c.patch_number} ({c.productive_length}m)" for c in children)
        split_note = f"Split into {len(children)} patches: {child_list_str}"
        patch.remarks = f"{patch.remarks} | {split_note}".strip(" |") if patch.remarks else split_note
        if user:
            patch.updated_by = user
            patch.save(update_fields=["status", "remarks", "updated_by", "updated_at"])
        else:
            patch.save(update_fields=["status", "remarks", "updated_at"])

        for sid in affected_stock_ids:
            sync_cloth_stock_clean_total(sid)

        log_activity(
            request=request,
            action="Split Cloth Patch",
            description=(
                f"Split Patch '{patch.patch_number}' ({usable_before}m, cost Rs. {full_parent_cost}) "
                f"into {len(children)} patches: {child_list_str}."
            ),
            module="Factory – Cloth Stock",
            status="Success",
            user=user,
        )

        return patch, children


def _prev_year_month(year, month):
    return (year - 1, 12) if month == 1 else (year, month - 1)


def _next_year_month(year, month):
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _ym_str(year, month):
    return f"{year:04d}-{month:02d}"


def _ym_label(year, month):
    from datetime import date
    return date(year, month, 1).strftime("%B %Y")


def build_month_expense_allocation_map():
    """
    Build a cached mapping {(year, month): allocation_dict} across all active
    expense/production months where Finance Expenses from the PREVIOUS month
    (e.g. January expenses) apply onto the TARGET month's fabric production
    (e.g. February production):
      expense_cost_per_meter = prev_month_expense_total / denominator_meters
    where denominator_meters = target_month_produced_meters if > 0 else prev_month_produced_meters.
    """
    from django.db.models.functions import TruncMonth
    from factory.expense.models import Expense

    expense_rows = (
        Expense.objects
        .annotate(m=TruncMonth("date"))
        .values("m")
        .annotate(total=Sum("amount"))
    )
    expense_by_ym = {}
    for row in expense_rows:
        m_dt = row.get("m")
        if not m_dt:
            continue
        expense_by_ym[(m_dt.year, m_dt.month)] = Decimal(str(row.get("total") or 0))

    patch_rows = (
        ClothPatch.objects
        .exclude(status=ClothPatch.StatusChoices.SPLIT)
        .annotate(m=TruncMonth("patch_date"))
        .values("m")
        .annotate(meters=Sum("productive_length"))
    )
    meters_by_ym = {}
    for row in patch_rows:
        m_dt = row.get("m")
        if not m_dt:
            continue
        meters_by_ym[(m_dt.year, m_dt.month)] = Decimal(str(row.get("meters") or 0))

    target_yms = set(meters_by_ym.keys()) | set(expense_by_ym.keys())
    for ey, em in list(expense_by_ym.keys()):
        target_yms.add(_next_year_month(ey, em))
    today = timezone.localdate()
    target_yms.add((today.year, today.month))

    alloc_map = {}
    for year, month in sorted(target_yms):
        prev_y, prev_m = _prev_year_month(year, month)
        prev_expense = expense_by_ym.get((prev_y, prev_m), Decimal("0.00"))
        cur_meters = meters_by_ym.get((year, month), Decimal("0"))
        prev_meters = meters_by_ym.get((prev_y, prev_m), Decimal("0"))

        if cur_meters > Decimal("0"):
            denom = cur_meters
            denom_src = "current_month"
        elif prev_meters > Decimal("0"):
            denom = prev_meters
            denom_src = "previous_month"
        else:
            denom = Decimal("0")
            denom_src = "none"

        if prev_expense > Decimal("0") and denom > Decimal("0"):
            rate_pm = (prev_expense / denom).quantize(Decimal("0.000001"))
        else:
            rate_pm = Decimal("0.000000")

        alloc_map[(year, month)] = {
            "production_year": year,
            "production_month": _ym_str(year, month),
            "production_month_label": _ym_label(year, month),
            "source_expense_year": prev_y,
            "source_expense_month": _ym_str(prev_y, prev_m),
            "source_expense_month_label": _ym_label(prev_y, prev_m),
            "source_expense_total": prev_expense.quantize(Decimal("0.01")),
            "current_month_meters": cur_meters.quantize(Decimal("0.000000")),
            "previous_month_meters": prev_meters.quantize(Decimal("0.000000")),
            "denominator_meters": denom.quantize(Decimal("0.000000")),
            "denominator_source": denom_src,
            "expense_cost_per_meter": rate_pm,
        }
    return alloc_map


def resolve_date_expense_allocation(target_date, cache_map=None):
    if cache_map is None:
        cache_map = build_month_expense_allocation_map()
    if not target_date:
        target_date = timezone.localdate()
    key = (target_date.year, target_date.month)
    if key in cache_map:
        return cache_map[key]
    prev_y, prev_m = _prev_year_month(target_date.year, target_date.month)
    return {
        "production_year": target_date.year,
        "production_month": _ym_str(target_date.year, target_date.month),
        "production_month_label": _ym_label(target_date.year, target_date.month),
        "source_expense_year": prev_y,
        "source_expense_month": _ym_str(prev_y, prev_m),
        "source_expense_month_label": _ym_label(prev_y, prev_m),
        "source_expense_total": Decimal("0.00"),
        "current_month_meters": Decimal("0.000000"),
        "previous_month_meters": Decimal("0.000000"),
        "denominator_meters": Decimal("0.000000"),
        "denominator_source": "none",
        "expense_cost_per_meter": Decimal("0.000000"),
    }


def resolve_patch_expense_metrics(cloth_patch, cache_map=None):
    """
    Resolve applied Finance Expense overhead for a ClothPatch based on its patch_date
    (previous month's expenses allocated onto target month's produced meters).
    """
    alloc = resolve_date_expense_allocation(getattr(cloth_patch, "patch_date", None), cache_map)
    rate_pm = alloc["expense_cost_per_meter"]
    productive = Decimal(str(getattr(cloth_patch, "productive_length", None) or 0))
    defected = max(Decimal("0"), Decimal(str(getattr(cloth_patch, "defected_allocated_length", None) or 0)))
    sampled = max(Decimal("0"), Decimal(str(getattr(cloth_patch, "sample_length", None) or 0)))
    usable = max(Decimal("0"), productive - defected - sampled)

    if str(getattr(cloth_patch, "status", "")) == ClothPatch.StatusChoices.SPLIT or usable <= Decimal("0"):
        return {
            "alloc": alloc,
            "expense_cost_per_meter": rate_pm,
            "clean_expense_unit_cost_per_meter": rate_pm,
            "expense_cost": Decimal("0.000000"),
        }

    total_patch_expense = (productive * rate_pm).quantize(Decimal("0.000001"))
    clean_expense_pm = (
        (total_patch_expense / usable).quantize(Decimal("0.000001"))
        if usable > Decimal("0")
        else rate_pm
    )
    return {
        "alloc": alloc,
        "expense_cost_per_meter": rate_pm,
        "clean_expense_unit_cost_per_meter": clean_expense_pm,
        "expense_cost": total_patch_expense,
    }


def compute_cloth_expense_allocation_report(month_str=None, cloth_name_id=None):
    """
    Build Daily & Monthly Expense Cost allocation report for Cloth Stock:
      - Selected production month's previous-month Finance Expense pool & category breakdown
      - Daily breakdown of cloth production, base fabric cost, applied expense cost,
        daily overhead benchmark, and total cost per meter
      - Monthly breakdown across all active months
    """
    import calendar
    from datetime import date as dt_date
    from factory.expense.models import Expense

    alloc_map = build_month_expense_allocation_map()
    today = timezone.localdate()

    target_year, target_month = today.year, today.month
    if month_str and "-" in str(month_str):
        try:
            parts = str(month_str).strip().split("-")
            y_val, m_val = int(parts[0]), int(parts[1])
            if 1 <= m_val <= 12 and 2000 <= y_val <= 2100:
                target_year, target_month = y_val, m_val
        except Exception:
            pass

    selected_alloc = resolve_date_expense_allocation(dt_date(target_year, target_month, 1), alloc_map)
    prev_y, prev_m = selected_alloc["source_expense_year"], selected_alloc["source_expense_month"]
    prev_month_int = int(prev_m.split("-")[1])

    # Category breakdown for the source (previous) month
    prev_cat_rows = (
        Expense.objects
        .filter(date__year=prev_y, date__month=prev_month_int)
        .values("category")
        .annotate(total=Sum("amount"), count=Count("id"))
    )
    source_by_category = {
        cat: "0.00" for cat, _ in Expense.Category.choices
    }
    source_expense_count = 0
    for row in prev_cat_rows:
        cat_name = row.get("category") or "Other"
        source_by_category[cat_name] = str(Decimal(str(row.get("total") or 0)).quantize(Decimal("0.01")))
        source_expense_count += int(row.get("count") or 0)

    # Expenses logged on individual dates in target month (informational daily spend)
    target_month_exp_by_date = {
        row["date"]: Decimal(str(row["total"] or 0)).quantize(Decimal("0.01"))
        for row in (
            Expense.objects
            .filter(date__year=target_year, date__month=target_month)
            .values("date")
            .annotate(total=Sum("amount"))
        )
    }

    days_in_month = calendar.monthrange(target_year, target_month)[1]
    daily_overhead_budget = (
        (selected_alloc["source_expense_total"] / Decimal(days_in_month)).quantize(Decimal("0.01"))
        if days_in_month > 0
        else Decimal("0.00")
    )

    # Fetch non-split patches for all months (for monthly summary) and target month (for daily rows)
    base_patch_qs = (
        ClothPatch.objects
        .exclude(status=ClothPatch.StatusChoices.SPLIT)
        .select_related("cloth_name", "beam_loading", "beam_loading__sizing_outcome", "beam_loading__sizing_outcome__yarn_outcome")
    )
    if cloth_name_id:
        base_patch_qs = base_patch_qs.filter(cloth_name_id=cloth_name_id)

    month_stats = {}
    daily_map = {}

    for p in base_patch_qs.order_by("patch_date", "id"):
        if not p.patch_date:
            continue
        ym_key = (p.patch_date.year, p.patch_date.month)
        p_meters = Decimal(str(p.productive_length or 0))
        p_base_cost = resolve_patch_full_cost(p)
        p_alloc = resolve_date_expense_allocation(p.patch_date, alloc_map)
        p_exp_rate = p_alloc["expense_cost_per_meter"]
        p_exp_cost = (p_meters * p_exp_rate).quantize(Decimal("0.000001"))

        ms = month_stats.setdefault(
            ym_key,
            {
                "meters": Decimal("0"),
                "base_cost": Decimal("0"),
                "applied_expense": Decimal("0"),
                "patches_count": 0,
            },
        )
        ms["meters"] += p_meters
        ms["base_cost"] += p_base_cost
        ms["applied_expense"] += p_exp_cost
        ms["patches_count"] += 1

        if ym_key == (target_year, target_month):
            d_entry = daily_map.setdefault(
                p.patch_date,
                {
                    "date": p.patch_date,
                    "patches_count": 0,
                    "produced_meters": Decimal("0"),
                    "base_cost": Decimal("0"),
                    "applied_expense": Decimal("0"),
                    "qualities": set(),
                },
            )
            d_entry["patches_count"] += 1
            d_entry["produced_meters"] += p_meters
            d_entry["base_cost"] += p_base_cost
            d_entry["applied_expense"] += p_exp_cost
            if p.cloth_name:
                d_entry["qualities"].add(p.cloth_name.name)

    daily_rows = []
    for d_key in sorted(daily_map.keys(), reverse=True):
        item = daily_map[d_key]
        meters = item["produced_meters"]
        base_cost = item["base_cost"].quantize(Decimal("0.01"))
        applied_exp = item["applied_expense"].quantize(Decimal("0.01"))
        tot_cost = (base_cost + applied_exp).quantize(Decimal("0.01"))
        base_cpm = (base_cost / meters).quantize(Decimal("0.0001")) if meters > Decimal("0") else Decimal("0.0000")
        tot_cpm = (tot_cost / meters).quantize(Decimal("0.0001")) if meters > Decimal("0") else Decimal("0.0000")
        daily_rows.append({
            "date": str(d_key),
            "patchesCount": item["patches_count"],
            "producedMeters": str(meters.quantize(Decimal("0.01"))),
            "qualities": sorted(item["qualities"]),
            "baseFabricCost": str(base_cost),
            "expenseCostPerMeter": str(selected_alloc["expense_cost_per_meter"]),
            "appliedExpenseCost": str(applied_exp),
            "dailyOverheadBudget": str(daily_overhead_budget),
            "expenseLoggedOnDate": str(target_month_exp_by_date.get(d_key, Decimal("0.00"))),
            "totalProductionCost": str(tot_cost),
            "baseCostPerMeter": str(base_cpm),
            "costPerMeterWithExpense": str(tot_cpm),
        })

    monthly_rows = []
    available_months = []
    for ym_key in sorted(alloc_map.keys(), reverse=True):
        a = alloc_map[ym_key]
        ms = month_stats.get(ym_key, {
            "meters": Decimal("0"),
            "base_cost": Decimal("0"),
            "applied_expense": Decimal("0"),
            "patches_count": 0,
        })
        m_meters = ms["meters"]
        m_base = ms["base_cost"].quantize(Decimal("0.01"))
        m_exp = ms["applied_expense"].quantize(Decimal("0.01"))
        m_tot = (m_base + m_exp).quantize(Decimal("0.01"))
        m_base_cpm = (m_base / m_meters).quantize(Decimal("0.0001")) if m_meters > Decimal("0") else Decimal("0.0000")
        m_tot_cpm = (m_tot / m_meters).quantize(Decimal("0.0001")) if m_meters > Decimal("0") else Decimal("0.0000")
        monthly_rows.append({
            "productionMonth": a["production_month"],
            "productionMonthLabel": a["production_month_label"],
            "sourceExpenseMonth": a["source_expense_month"],
            "sourceExpenseMonthLabel": a["source_expense_month_label"],
            "sourceExpenseTotal": str(a["source_expense_total"]),
            "producedMeters": str(m_meters.quantize(Decimal("0.01"))),
            "denominatorMeters": str(a["denominator_meters"].quantize(Decimal("0.01"))),
            "denominatorSource": a["denominator_source"],
            "expenseCostPerMeter": str(a["expense_cost_per_meter"]),
            "appliedExpenseCost": str(m_exp),
            "baseFabricCost": str(m_base),
            "totalProductionCost": str(m_tot),
            "baseCostPerMeter": str(m_base_cpm),
            "costPerMeterWithExpense": str(m_tot_cpm),
            "patchesCount": ms["patches_count"],
        })
        available_months.append({
            "value": a["production_month"],
            "label": a["production_month_label"],
        })

    sel_ms = month_stats.get((target_year, target_month), {
        "meters": Decimal("0"),
        "base_cost": Decimal("0"),
        "applied_expense": Decimal("0"),
        "patches_count": 0,
    })
    sel_meters = sel_ms["meters"]
    sel_base = sel_ms["base_cost"].quantize(Decimal("0.01"))
    sel_exp = sel_ms["applied_expense"].quantize(Decimal("0.01"))
    sel_tot = (sel_base + sel_exp).quantize(Decimal("0.01"))
    sel_base_cpm = (sel_base / sel_meters).quantize(Decimal("0.0001")) if sel_meters > Decimal("0") else Decimal("0.0000")
    sel_tot_cpm = (sel_tot / sel_meters).quantize(Decimal("0.0001")) if sel_meters > Decimal("0") else Decimal("0.0000")

    return {
        "selectedMonth": {
            "productionMonth": selected_alloc["production_month"],
            "productionMonthLabel": selected_alloc["production_month_label"],
            "sourceExpenseMonth": selected_alloc["source_expense_month"],
            "sourceExpenseMonthLabel": selected_alloc["source_expense_month_label"],
            "sourceExpenseTotal": str(selected_alloc["source_expense_total"]),
            "sourceExpenseCount": source_expense_count,
            "sourceExpenseByCategory": source_by_category,
            "currentMonthProducedMeters": str(selected_alloc["current_month_meters"].quantize(Decimal("0.01"))),
            "previousMonthProducedMeters": str(selected_alloc["previous_month_meters"].quantize(Decimal("0.01"))),
            "denominatorMeters": str(selected_alloc["denominator_meters"].quantize(Decimal("0.01"))),
            "denominatorSource": selected_alloc["denominator_source"],
            "expenseCostPerMeter": str(selected_alloc["expense_cost_per_meter"]),
            "daysInMonth": days_in_month,
            "dailyOverheadBudget": str(daily_overhead_budget),
            "selectedScopeMeters": str(sel_meters.quantize(Decimal("0.01"))),
            "selectedScopeBaseCost": str(sel_base),
            "selectedScopeAppliedExpense": str(sel_exp),
            "selectedScopeTotalCost": str(sel_tot),
            "selectedScopeAvgBaseCostPerMeter": str(sel_base_cpm),
            "selectedScopeAvgTotalCostPerMeter": str(sel_tot_cpm),
            "patchesCount": sel_ms["patches_count"],
        },
        "dailyBreakdown": daily_rows,
        "monthlyBreakdown": monthly_rows,
        "availableMonths": available_months,
    }





