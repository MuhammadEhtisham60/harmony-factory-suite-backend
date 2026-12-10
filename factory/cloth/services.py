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
from django.db.models import Sum
from rest_framework.exceptions import ValidationError

from factory.beam.models import Beam, BeamLoading
from factory.loom.models import Loom, LoomFloorSetting
from audit_logs.utils import log_activity
from .models import (
    ClothName,
    ClothPatch,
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

    already_classified = current_clean + current_defected
    proposed_total = already_classified + alloc_dec

    if proposed_total > cloth_patch.productive_length:
        remaining = cloth_patch.productive_length - already_classified
        if remaining < Decimal("0"):
            remaining = Decimal("0.000000")
        raise ValidationError({
            "total_length": [
                f"Proposed allocation of {alloc_dec}m exceeds available patch productive length. "
                f"Patch productive length: {cloth_patch.productive_length}m. "
                f"Already classified: {already_classified}m (Clean: {current_clean}m, Defected: {current_defected}m). "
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
      Unit Cost / m = Lakhai / m + Warping/Sizing Cost / m + Warp Rate / m + Weft Rate / m
    Falls back to legacy BeamLoading.cost_per_meter / BeamLoading.weft_rate_per_meter when
    neither per-meter base fields nor patch.weft_rate_per_meter are set.
    """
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


def resolve_patch_clean_unit_cost_per_meter(cloth_patch):
    """
    Effective unit cost per meter (Rs./m) for the clean/usable cloth of a ClothPatch.
    Merges any defected cloth cost into the usable clean meters so that 0 cost stays
    on defected cloth and full patch production cost stays on clean cloth:
      effective_clean_unit_cost = (productive_length * patch_unit_cost) / (productive_length - defected_length)
    """
    base_unit_cost = resolve_patch_unit_cost_per_meter(cloth_patch)
    productive = Decimal(str(getattr(cloth_patch, "productive_length", None) or 0))
    defected = Decimal(str(getattr(cloth_patch, "defected_allocated_length", None) or 0))
    if defected < Decimal("0"):
        defected = Decimal("0")
    usable = productive - defected
    if defected > Decimal("0") and productive > Decimal("0") and usable > Decimal("0"):
        full_cost = productive * base_unit_cost
        return (full_cost / usable).quantize(Decimal("0.000001"))
    return base_unit_cost


def sync_patch_clean_stock_costs(cloth_patch_or_id):
    """
    Transactionally resynchronizes all CleanClothStock rows linked to a ClothPatch
    so the full patch production cost (including defected meters' cost) is absorbed
    into its clean cloth stock, then resynchronizes affected ClothStock masters.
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

        base_unit_cost = resolve_patch_unit_cost_per_meter(patch)
        productive = Decimal(str(patch.productive_length or 0))
        defected = Decimal(str(patch.defected_allocated_length or 0))
        if defected < Decimal("0"):
            defected = Decimal("0")
        usable = max(Decimal("0"), productive - defected)
        full_patch_cost = (productive * base_unit_cost).quantize(Decimal("0.000001"))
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
    In-Stock CleanClothStock records (excluding Sold / outgoing patches):
      - total_length = SUM(clean.total_length) where cloth_patch.status != 'Sold'
      - total_stock_cost = SUM(clean.total_cost) where cloth_patch.status != 'Sold'
      - average_cost_per_meter = total_stock_cost / total_length (0 if total_length <= 0)
    Never includes defected stock or sold patches in total_length or total_stock_cost.
    """
    stock_id = cloth_stock_or_id.id if hasattr(cloth_stock_or_id, "id") else cloth_stock_or_id
    with transaction.atomic():
        stock = ClothStock.objects.select_for_update().get(id=stock_id)
        agg = (
            CleanClothStock.objects
            .filter(cloth_stock=stock)
            .exclude(cloth_patch__status=ClothPatch.StatusChoices.SOLD)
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

        if cloth_patch.status == ClothPatch.StatusChoices.SOLD:
            raise ValidationError({
                "cloth_patch": [
                    f"ClothPatch '{cloth_patch.patch_number}' is already Sold / dispatched and cannot be added to Clean stock."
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

        if cloth_patch.status == ClothPatch.StatusChoices.SOLD:
            raise ValidationError({
                "cloth_patch": [
                    f"ClothPatch '{cloth_patch.patch_number}' is already Sold / dispatched and cannot be marked Defected."
                ]
            })

        if cloth_patch.status == ClothPatch.StatusChoices.SOLD:
            raise ValidationError({
                "cloth_patch": [
                    f"ClothPatch '{cloth_patch.patch_number}' is already Sold / dispatched and cannot be added to Clean stock."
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

        already_sold = [p.patch_number for p in ordered_patches if p.status == ClothPatch.StatusChoices.SOLD]
        if already_sold:
            raise ValidationError({
                "patch_ids": [
                    f"Patch(es) already marked Sold and cannot be dispatched again: {', '.join(already_sold)}."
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
            defected = Decimal(str(p.defected_allocated_length or 0))
            usable_meters = max(Decimal("0.000000"), (productive - defected).quantize(Decimal("0.000000")))
            if usable_meters <= Decimal("0.000000"):
                raise ValidationError({
                    "patch_ids": [
                        f"Patch '{p.patch_number}' has 0 usable meters remaining (100% defected) and cannot be dispatched."
                    ]
                })
            unit_cost = resolve_patch_clean_unit_cost_per_meter(p)
            line_cost = (productive * resolve_patch_unit_cost_per_meter(p)).quantize(Decimal("0.000000"))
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




