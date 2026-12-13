"""
Serializers for the Beam module.
"""

from rest_framework import serializers
from factory.cloth.models import ClothName
from .models import Beam


def _resolve_beam_rate_per_lb(beam):
    """Resolve the yarn rate per lb for a Beam from its linked YarnOutcome or SizingOutcome."""
    from decimal import Decimal
    from factory.yarn.yarn_intake.serializers import resolve_yarn_outcome_rate_per_lb

    if not beam:
        return "0.000000"
    if hasattr(beam, "_cached_rate_per_lb"):
        return beam._cached_rate_per_lb
    yo = getattr(beam, "dispatched_yarn_outcome", None)
    if yo:
        rate = resolve_yarn_outcome_rate_per_lb(yo)
        if rate > Decimal("0"):
            res = str(rate)
            beam._cached_rate_per_lb = res
            return res
    if hasattr(beam, "_prefetched_objects_cache") and "sizing_assignments" in beam._prefetched_objects_cache:
        sa_list = beam._prefetched_objects_cache["sizing_assignments"]
        if sa_list:
            sa = sorted(sa_list, key=lambda x: (str(getattr(x, "assigned_at", "")), x.id or 0), reverse=True)[0]
            if sa and getattr(sa, "yarn_outcome", None):
                rate = resolve_yarn_outcome_rate_per_lb(sa.yarn_outcome)
                if rate > Decimal("0"):
                    res = str(rate)
                    beam._cached_rate_per_lb = res
                    return res
    elif hasattr(beam, "sizing_assignments"):
        assignment = beam.sizing_assignments.select_related("yarn_outcome").order_by("-assigned_at", "-id").first()
        if assignment and assignment.yarn_outcome:
            rate = resolve_yarn_outcome_rate_per_lb(assignment.yarn_outcome)
            if rate > Decimal("0"):
                res = str(rate)
                beam._cached_rate_per_lb = res
                return res
    if hasattr(beam, "_prefetched_objects_cache") and "loadings" in beam._prefetched_objects_cache:
        bl_list = beam._prefetched_objects_cache["loadings"]
        if bl_list:
            bl = sorted(bl_list, key=lambda x: x.id or 0, reverse=True)[0]
            if bl and getattr(bl, "sizing_outcome", None) and getattr(bl.sizing_outcome, "yarn_outcome", None):
                rate = resolve_yarn_outcome_rate_per_lb(bl.sizing_outcome.yarn_outcome)
                if rate > Decimal("0"):
                    res = str(rate)
                    beam._cached_rate_per_lb = res
                    return res
    elif hasattr(beam, "loadings"):
        loading = beam.loadings.select_related("sizing_outcome__yarn_outcome").order_by("-id").first()
        if loading and loading.sizing_outcome and loading.sizing_outcome.yarn_outcome:
            rate = resolve_yarn_outcome_rate_per_lb(loading.sizing_outcome.yarn_outcome)
            if rate > Decimal("0"):
                res = str(rate)
                beam._cached_rate_per_lb = res
                return res
    res = "0.000000"
    beam._cached_rate_per_lb = res
    return res


def _apply_dispatched_unit_fallback(obj, ret):
    """Fill sizing/warping fields from dispatched_yarn_outcome when not set directly on the beam."""
    yo = getattr(obj, "dispatched_yarn_outcome", None)
    if not yo:
        return ret
    if ret.get("sizing") is None and yo.sizing_id:
        ret["sizing"] = yo.sizing_id
        ret["sizingName"] = yo.sizing.sizing_name if yo.sizing else ""
    if ret.get("warping") is None and yo.warping_id:
        ret["warping"] = yo.warping_id
        ret["warpingName"] = yo.warping.warping_name if yo.warping else ""
    return ret


class BeamListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for list / table views.
    """
    beamName = serializers.CharField(
        source="beam_name", required=False, allow_blank=True
    )
    beamNumber = serializers.CharField(source="beam_number")
    yarnCount = serializers.CharField(
        source="yarn_count", required=False, allow_blank=True
    )
    warpCount = serializers.IntegerField(
        source="warp_count", required=False, allow_null=True
    )
    totalEnds = serializers.IntegerField(
        source="total_ends", required=False, allow_null=True
    )
    productionOrder = serializers.CharField(
        source="production_order", required=False, allow_blank=True
    )
    ratePerLb = serializers.SerializerMethodField()
    rate_per_lb = serializers.SerializerMethodField()
    sizingName = serializers.CharField(source="sizing.sizing_name", read_only=True, default="")
    warpingName = serializers.CharField(source="warping.warping_name", read_only=True, default="")
    dispatchedYarnOutcome = serializers.IntegerField(source="dispatched_yarn_outcome_id", read_only=True)
    dispatched_yarn_outcome = serializers.IntegerField(source="dispatched_yarn_outcome_id", read_only=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        model = Beam
        fields = [
            "id",
            "beamName",
            "beamNumber",
            "yarnCount",
            "warpCount",
            "totalEnds",
            "length",
            "width",
            "weight",
            "productionOrder",
            "ratePerLb",
            "rate_per_lb",
            "sizing",
            "sizingName",
            "warping",
            "warpingName",
            "dispatchedYarnOutcome",
            "dispatched_yarn_outcome",
            "status",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]

    def get_ratePerLb(self, obj):
        return _resolve_beam_rate_per_lb(obj)

    def get_rate_per_lb(self, obj):
        return self.get_ratePerLb(obj)

    def get_createdBy(self, obj):
        if obj.created_by:
            return {
                "id": obj.created_by.id,
                "username": obj.created_by.username,
                "fullName": getattr(obj.created_by, "full_name", obj.created_by.username),
            }
        return None

    def get_updatedBy(self, obj):
        if obj.updated_by:
            return {
                "id": obj.updated_by.id,
                "username": obj.updated_by.username,
                "fullName": getattr(obj.updated_by, "full_name", obj.updated_by.username),
            }
        return None

    def to_representation(self, instance):
        return _apply_dispatched_unit_fallback(instance, super().to_representation(instance))


class BeamDetailSerializer(serializers.ModelSerializer):
    """
    Full serializer for create / retrieve / update operations.
    Includes notes field not shown in list view.
    """
    beamName = serializers.CharField(
        source="beam_name", required=False, allow_blank=True, default=""
    )
    beamNumber = serializers.CharField(source="beam_number")
    yarnCount = serializers.CharField(
        source="yarn_count", required=False, allow_blank=True, default=""
    )
    warpCount = serializers.IntegerField(
        source="warp_count", required=False, allow_null=True
    )
    totalEnds = serializers.IntegerField(
        source="total_ends", required=False, allow_null=True
    )
    length = serializers.DecimalField(
        max_digits=15, decimal_places=6, required=False, allow_null=True
    )
    width = serializers.DecimalField(
        max_digits=15, decimal_places=6, required=False, allow_null=True
    )
    weight = serializers.DecimalField(
        max_digits=15, decimal_places=6, required=False, allow_null=True
    )
    productionOrder = serializers.CharField(
        source="production_order", required=False, allow_blank=True, default=""
    )
    ratePerLb = serializers.SerializerMethodField()
    rate_per_lb = serializers.SerializerMethodField()
    sizingName = serializers.CharField(source="sizing.sizing_name", read_only=True, default="")
    warpingName = serializers.CharField(source="warping.warping_name", read_only=True, default="")
    dispatchedYarnOutcome = serializers.IntegerField(source="dispatched_yarn_outcome_id", read_only=True)
    dispatched_yarn_outcome = serializers.IntegerField(source="dispatched_yarn_outcome_id", read_only=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        model = Beam
        fields = [
            "id",
            "beamName",
            "beamNumber",
            "yarnCount",
            "warpCount",
            "totalEnds",
            "length",
            "width",
            "weight",
            "productionOrder",
            "ratePerLb",
            "rate_per_lb",
            "sizing",
            "sizingName",
            "warping",
            "warpingName",
            "dispatchedYarnOutcome",
            "dispatched_yarn_outcome",
            "status",
            "notes",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]
        read_only_fields = ["id", "createdAt", "updatedAt", "createdBy", "updatedBy"]

    def get_ratePerLb(self, obj):
        return _resolve_beam_rate_per_lb(obj)

    def get_rate_per_lb(self, obj):
        return self.get_ratePerLb(obj)

    def get_createdBy(self, obj):
        if obj.created_by:
            return {
                "id": obj.created_by.id,
                "username": obj.created_by.username,
                "fullName": getattr(obj.created_by, "full_name", obj.created_by.username),
            }
        return None

    def get_updatedBy(self, obj):
        if obj.updated_by:
            return {
                "id": obj.updated_by.id,
                "username": obj.updated_by.username,
                "fullName": getattr(obj.updated_by, "full_name", obj.updated_by.username),
            }
        return None

    def to_representation(self, instance):
        return _apply_dispatched_unit_fallback(instance, super().to_representation(instance))

    # ------------------------------------------------------------------ #
    # Validation
    # ------------------------------------------------------------------ #

    def validate_beamNumber(self, value):  # noqa: N802
        beam_id = self.instance.id if self.instance else None
        if (
            Beam.objects
            .filter(beam_number__iexact=value)
            .exclude(id=beam_id)
            .exists()
        ):
            raise serializers.ValidationError(
                "A beam with this number already exists."
            )
        return value

    def validate_status(self, value):
        if value == Beam.StatusChoices.AVAILABLE and self.instance:
            from factory.yarn.sizing.models import SizingBeamAssignment
            has_active = SizingBeamAssignment.objects.filter(
                beam=self.instance,
                status__in=[
                    SizingBeamAssignment.StatusChoices.ASSIGNED,
                    SizingBeamAssignment.StatusChoices.IN_USE,
                    SizingBeamAssignment.StatusChoices.RECEIVED,
                ]
            ).exists()
            if has_active:
                raise serializers.ValidationError(
                    "Cannot set beam status directly to 'Available' while it has an active sizing assignment. "
                    "Use the release endpoint to release the beam when it is emptied."
                )
        return value


    # ------------------------------------------------------------------ #
    # Create / Update (auto-assign created_by / updated_by)
    # ------------------------------------------------------------------ #

    def create(self, validated_data):
        request = self.context.get("request")
        if request and request.user and request.user.is_authenticated:
            validated_data["created_by"] = request.user
            validated_data["updated_by"] = request.user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        request = self.context.get("request")
        if request and request.user and request.user.is_authenticated:
            validated_data["updated_by"] = request.user
        return super().update(instance, validated_data)


# ── Loom Minimal Serializer ──────────────────────────────────────────────────


class LoomMinSerializer(serializers.ModelSerializer):
    loomCode = serializers.CharField(source="loom_code")
    loomName = serializers.CharField(source="loom_name")

    class Meta:
        from factory.loom.models import Loom
        model = Loom
        fields = ["id", "loomCode", "loomName", "status"]


# ── Beam Dismount Reconciliation Serializer ──────────────────────────────────

class BeamDismountReconciliationSerializer(serializers.ModelSerializer):
    """
    Authoritative reconciliation serializer for BeamLoading dismount.
    Provides dual camelCase and snake_case keys for frontend compatibility.
    """
    loadingId = serializers.IntegerField(source="beam_loading_id", read_only=True)
    loading_id = serializers.IntegerField(source="beam_loading_id", read_only=True)
    beam = serializers.SerializerMethodField()
    loom = serializers.SerializerMethodField()
    expectedLength = serializers.DecimalField(source="expected_length", max_digits=15, decimal_places=6, read_only=True)
    expected_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    actualLength = serializers.DecimalField(source="actual_length", max_digits=15, decimal_places=6, read_only=True)
    actual_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    difference = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    productionPercentage = serializers.DecimalField(source="production_percentage", max_digits=10, decimal_places=4, read_only=True)
    production_percentage = serializers.DecimalField(max_digits=10, decimal_places=4, read_only=True)
    isBeamFinished = serializers.BooleanField(source="is_beam_finished", read_only=True)
    is_beam_finished = serializers.BooleanField(read_only=True)
    remainingBeamLength = serializers.DecimalField(source="remaining_beam_length", max_digits=15, decimal_places=6, read_only=True)
    remaining_beam_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    dismountDate = serializers.DateField(source="dismount_date", read_only=True)
    dismount_date = serializers.DateField(read_only=True)
    loadingStatus = serializers.SerializerMethodField()
    loading_status = serializers.SerializerMethodField()
    dismountedBy = serializers.SerializerMethodField()
    dismounted_by = serializers.SerializerMethodField()
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)

    class Meta:
        from .models import BeamDismountReconciliation
        model = BeamDismountReconciliation
        fields = [
            "id",
            "loadingId",
            "loading_id",
            "beam",
            "loom",
            "expectedLength",
            "expected_length",
            "actualLength",
            "actual_length",
            "difference",
            "productionPercentage",
            "production_percentage",
            "isBeamFinished",
            "is_beam_finished",
            "remainingBeamLength",
            "remaining_beam_length",
            "dismountDate",
            "dismount_date",
            "loadingStatus",
            "loading_status",
            "remarks",
            "dismountedBy",
            "dismounted_by",
            "createdAt",
            "updatedAt",
        ]

    def get_beam(self, obj):
        beam = obj.beam_loading.beam if obj.beam_loading else None
        if beam:
            return {
                "id": beam.id,
                "beamNumber": beam.beam_number,
                "beam_number": beam.beam_number,
                "beamName": beam.beam_name,
                "beam_name": beam.beam_name,
                "status": beam.status,
            }
        return None

    def get_loom(self, obj):
        loom = obj.beam_loading.loom if obj.beam_loading else None
        if loom:
            return {
                "id": loom.id,
                "loomCode": loom.loom_code,
                "loom_code": loom.loom_code,
                "loomName": loom.loom_name,
                "loom_name": loom.loom_name,
                "status": loom.status,
            }
        return None

    def get_loadingStatus(self, obj):
        return obj.beam_loading.status if obj.beam_loading else ""

    def get_loading_status(self, obj):
        return self.get_loadingStatus(obj)

    def get_dismountedBy(self, obj):
        if obj.dismounted_by:
            return {"id": obj.dismounted_by.id, "username": obj.dismounted_by.username}
        return None

    def get_dismounted_by(self, obj):
        return self.get_dismountedBy(obj)


# ── BeamLoading Serializers ──────────────────────────────────────────────────

class BeamLoadingSerializer(serializers.ModelSerializer):
    """
    Serializer for BeamLoading: "Loading the returned Sizing Set onto an existing Beam
    and installing that Beam onto a Loom."
    """
    from factory.yarn.sizing.models import SizingOutcome
    from factory.loom.models import Loom
    from .models import BeamLoading

    sizingOutcome = serializers.PrimaryKeyRelatedField(
        source="sizing_outcome",
        queryset=SizingOutcome.objects.all(),
        required=False,
    )
    sizingOutcomeId = serializers.IntegerField(source="sizing_outcome_id", required=False, write_only=True)

    beam = serializers.PrimaryKeyRelatedField(
        queryset=Beam.objects.all(),
        required=False,
    )
    beamId = serializers.IntegerField(source="beam_id", required=False, write_only=True)

    loom = serializers.PrimaryKeyRelatedField(
        queryset=Loom.objects.all(),
        required=False,
    )
    loomId = serializers.IntegerField(source="loom_id", required=False, write_only=True)

    # Flat convenience fields
    setNo = serializers.SerializerMethodField()
    billNumber = serializers.SerializerMethodField()
    bill_number = serializers.SerializerMethodField()
    beamNumber = serializers.SerializerMethodField()
    loomNumber = serializers.SerializerMethodField()
    loomCode = serializers.SerializerMethodField()

    # Rich nested details
    sizingOutcomeDetail = serializers.SerializerMethodField()
    beamDetail = serializers.SerializerMethodField()
    loomDetail = serializers.SerializerMethodField()

    # Spec fields (derived from linked cloth_name model)
    warpCount = serializers.CharField(source="warp_count", read_only=True)
    warp_count = serializers.CharField(read_only=True)
    weftCount = serializers.CharField(source="weft_count", read_only=True)
    weft_count = serializers.CharField(read_only=True)
    clothQuality = serializers.CharField(source="cloth_quality", read_only=True)
    cloth_quality = serializers.CharField(read_only=True)
    clothName = serializers.SerializerMethodField()
    clothNameId = serializers.IntegerField(source="cloth_name_id", required=False, write_only=True, allow_null=True)
    cloth_name = serializers.PrimaryKeyRelatedField(
        queryset=ClothName.objects.all(), required=False, allow_null=True
    )
    reedWidth = serializers.DecimalField(source="reed_width", max_digits=15, decimal_places=6, read_only=True)
    reed_width = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    pick = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    reedCount = serializers.DecimalField(source="reed_count", max_digits=15, decimal_places=6, read_only=True)
    reed_count = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    pickCount = serializers.DecimalField(source="pick_count", max_digits=15, decimal_places=6, read_only=True)
    pick_count = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    shortage = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)
    width = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    lakhai = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)
    warpingSizingCostPerMeter = serializers.DecimalField(
        source="warping_sizing_cost_per_meter",
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    warping_sizing_cost_per_meter = serializers.DecimalField(
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    warpRatePerMeter = serializers.DecimalField(
        source="warp_rate_per_meter",
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    warp_rate_per_meter = serializers.DecimalField(
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    warpWeightPerMeter = serializers.DecimalField(
        source="warp_weight_per_meter",
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    warp_weight_per_meter = serializers.DecimalField(
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    weftRatePerMeter = serializers.DecimalField(
        source="weft_rate_per_meter",
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    weft_rate_per_meter = serializers.DecimalField(
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    weftWeightPerMeter = serializers.DecimalField(
        source="weft_weight_per_meter",
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    weft_weight_per_meter = serializers.DecimalField(
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    productionPerDay = serializers.DecimalField(
        source="production_per_day",
        max_digits=15,
        decimal_places=4,
        required=False,
        allow_null=True,
    )
    production_per_day = serializers.DecimalField(
        max_digits=15,
        decimal_places=4,
        required=False,
        allow_null=True,
    )
    loomRpm = serializers.DecimalField(
        source="loom_rpm",
        max_digits=10,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    loom_rpm = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    workingHours = serializers.DecimalField(
        source="working_hours",
        max_digits=5,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    working_hours = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    weftCost = serializers.DecimalField(
        source="weft_cost",
        max_digits=18,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    weft_cost = serializers.DecimalField(
        max_digits=18,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    sizingBill = serializers.DecimalField(
        source="sizing_bill",
        max_digits=18,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    sizing_bill = serializers.DecimalField(
        max_digits=18,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    likhaiCost = serializers.DecimalField(
        source="likhai_cost",
        max_digits=18,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    likhai_cost = serializers.DecimalField(
        max_digits=18,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    totalSetCost = serializers.DecimalField(
        source="total_set_cost",
        max_digits=18,
        decimal_places=6,
        read_only=True,
    )
    total_set_cost = serializers.DecimalField(
        max_digits=18,
        decimal_places=6,
        read_only=True,
    )
    productionMeters = serializers.DecimalField(
        source="production_meters",
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    production_meters = serializers.DecimalField(
        max_digits=15,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    costPerMeter = serializers.DecimalField(
        source="cost_per_meter",
        max_digits=18,
        decimal_places=6,
        read_only=True,
    )
    cost_per_meter = serializers.DecimalField(
        max_digits=18,
        decimal_places=6,
        read_only=True,
    )
    installationDate = serializers.DateField(source="installation_date", required=False, allow_null=True)

    totalMetersProduced = serializers.SerializerMethodField()
    expectedLength = serializers.DecimalField(source="expected_length", max_digits=15, decimal_places=6, required=False, allow_null=True)
    expected_length = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)
    dismountDate = serializers.DateField(source="dismount_date", read_only=True)
    dismount_date = serializers.DateField(read_only=True)
    dismountedBy = serializers.SerializerMethodField()
    dismounted_by = serializers.SerializerMethodField()
    reconciliation = serializers.SerializerMethodField()
    ratePerLb = serializers.SerializerMethodField()
    rate_per_lb = serializers.SerializerMethodField()

    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        from .models import BeamLoading
        model = BeamLoading
        fields = [
            "id",
            "sizingOutcome",
            "sizingOutcomeId",
            "sizingOutcomeDetail",
            "beam",
            "beamId",
            "beamNumber",
            "beamDetail",
            "loom",
            "loomId",
            "loomCode",
            "loomNumber",
            "loomDetail",
            "setNo",
            "billNumber",
            "bill_number",
            "warpCount",
            "warp_count",
            "weftCount",
            "weft_count",
            "clothQuality",
            "cloth_quality",
            "clothName",
            "clothNameId",
            "cloth_name",
            "reedWidth",
            "reed_width",
            "pick",
            "reedCount",
            "reed_count",
            "pickCount",
            "pick_count",
            "shortage",
            "width",
            "lakhai",
            "warpingSizingCostPerMeter",
            "warping_sizing_cost_per_meter",
            "warpRatePerMeter",
            "warp_rate_per_meter",
            "warpWeightPerMeter",
            "warp_weight_per_meter",
            "weftRatePerMeter",
            "weft_rate_per_meter",
            "weftWeightPerMeter",
            "weft_weight_per_meter",
            "productionPerDay",
            "production_per_day",
            "loomRpm",
            "loom_rpm",
            "workingHours",
            "working_hours",
            "weftCost",
            "weft_cost",
            "sizingBill",
            "sizing_bill",
            "likhaiCost",
            "likhai_cost",
            "totalSetCost",
            "total_set_cost",
            "productionMeters",
            "production_meters",
            "costPerMeter",
            "cost_per_meter",
            "installationDate",
            "status",
            "totalMetersProduced",
            "expectedLength",
            "expected_length",
            "dismountDate",
            "dismount_date",
            "dismountedBy",
            "dismounted_by",
            "reconciliation",
            "ratePerLb",
            "rate_per_lb",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]
        read_only_fields = [
            "id",
            "status",
            "setNo",
            "billNumber",
            "bill_number",
            "beamNumber",
            "loomCode",
            "loomNumber",
            "clothName",
            "warpCount",
            "warp_count",
            "weftCount",
            "weft_count",
            "clothQuality",
            "cloth_quality",
            "reedWidth",
            "reed_width",
            "pick",
            "reedCount",
            "reed_count",
            "pickCount",
            "pick_count",
            "width",
            "sizingOutcomeDetail",
            "beamDetail",
            "loomDetail",
            "totalMetersProduced",
            "dismountDate",
            "dismount_date",
            "dismountedBy",
            "dismounted_by",
            "reconciliation",
            "ratePerLb",
            "rate_per_lb",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]

    def get_setNo(self, obj):
        return obj.sizing_outcome.set_no if obj.sizing_outcome else ""

    def get_billNumber(self, obj):
        if obj.sizing_outcome:
            return obj.sizing_outcome.bill_number or obj.sizing_outcome.set_bill or ""
        return ""

    def get_bill_number(self, obj):
        return self.get_billNumber(obj)

    def get_beamNumber(self, obj):
        return obj.beam.beam_number if obj.beam else ""

    def get_loomCode(self, obj):
        return obj.loom.loom_code if obj.loom else ""

    def get_loomNumber(self, obj):
        return obj.loom.loom_code if obj.loom else ""

    def get_sizingOutcomeDetail(self, obj):
        if obj.sizing_outcome:
            return {
                "id": obj.sizing_outcome.id,
                "setNo": obj.sizing_outcome.set_no,
                "billNumber": obj.sizing_outcome.bill_number or obj.sizing_outcome.set_bill or "",
                "setBill": obj.sizing_outcome.set_bill or obj.sizing_outcome.bill_number or "",
                "sizingName": obj.sizing_outcome.sizing_name,
                "outcomeDate": obj.sizing_outcome.outcome_date,
                "ratePerLb": self.get_ratePerLb(obj),
            }
        return None

    def get_beamDetail(self, obj):
        if obj.beam:
            return {
                "id": obj.beam.id,
                "beamName": obj.beam.beam_name,
                "beamNumber": obj.beam.beam_number,
                "status": obj.beam.status,
                "width": obj.beam.width,
            }
        return None

    def get_loomDetail(self, obj):
        if obj.loom:
            return {
                "id": obj.loom.id,
                "loomCode": obj.loom.loom_code,
                "loomName": obj.loom.loom_name,
                "status": obj.loom.status,
            }
        return None

    def get_totalMetersProduced(self, obj):
        from django.db.models import Sum
        patch_total = (
            obj.cloth_patches.filter(parent_patch__isnull=True).aggregate(Sum("productive_length"))["productive_length__sum"]
            if hasattr(obj, "cloth_patches")
            else None
        )
        prod_total = (
            obj.productions.aggregate(Sum("meters_produced"))["meters_produced__sum"]
            if hasattr(obj, "productions")
            else None
        )
        total = max(float(patch_total or 0), float(prod_total or 0))
        return f"{total:.2f}"

    def get_ratePerLb(self, obj):
        from decimal import Decimal
        from factory.yarn.yarn_intake.serializers import resolve_yarn_outcome_rate_per_lb
        so = getattr(obj, "sizing_outcome", None)
        if so and getattr(so, "yarn_outcome", None):
            rate = resolve_yarn_outcome_rate_per_lb(so.yarn_outcome)
            if rate > Decimal("0"):
                return str(rate)
        return _resolve_beam_rate_per_lb(getattr(obj, "beam", None))

    def get_rate_per_lb(self, obj):
        return self.get_ratePerLb(obj)

    def get_createdBy(self, obj):
        if obj.created_by:
            return {"id": obj.created_by.id, "username": obj.created_by.username}
        return None

    def get_updatedBy(self, obj):
        if obj.updated_by:
            return {"id": obj.updated_by.id, "username": obj.updated_by.username}
        return None

    def get_dismountedBy(self, obj):
        if obj.dismounted_by:
            return {"id": obj.dismounted_by.id, "username": obj.dismounted_by.username}
        return None

    def get_dismounted_by(self, obj):
        return self.get_dismountedBy(obj)

    def get_reconciliation(self, obj):
        if hasattr(obj, "reconciliation") and obj.reconciliation:
            return BeamDismountReconciliationSerializer(obj.reconciliation).data
        return None

    def get_clothName(self, obj):
        if obj.cloth_name:
            cn = obj.cloth_name
            return {
                "id": cn.id,
                "name": cn.name,
                "warpCount": cn.warp_count,
                "weftCount": cn.weft_count,
                "reedCount": cn.reed_count,
                "pickCount": cn.pick_count,
                "reedWidth": cn.reed_width,
            }
        return None

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        mapping = {
            "sizing_outcome": "sizingOutcome",
            "sizing_outcome_id": "sizingOutcomeId",
            "beam_id": "beamId",
            "loom_id": "loomId",
            "cloth_name_id": "clothNameId",
            "installation_date": "installationDate",
            "expected_length": "expectedLength",
            "dismount_date": "dismountDate",
            "warping_sizing_cost_per_meter": "warpingSizingCostPerMeter",
            "warp_rate_per_meter": "warpRatePerMeter",
            "warp_weight_per_meter": "warpWeightPerMeter",
            "weft_rate_per_meter": "weftRatePerMeter",
            "weft_weight_per_meter": "weftWeightPerMeter",
            "production_per_day": "productionPerDay",
            "loom_rpm": "loomRpm",
            "working_hours": "workingHours",
            "weft_cost": "weftCost",
            "sizing_bill": "sizingBill",
            "likhai_cost": "likhaiCost",
            "production_meters": "productionMeters",
        }
        for snake, camel in mapping.items():
            if snake in data and camel not in data:
                data[camel] = data[snake]

        if "clothNameId" in data and "cloth_name" not in data:
            data["cloth_name"] = data["clothNameId"]
        elif "cloth_name_id" in data and "cloth_name" not in data:
            data["cloth_name"] = data["cloth_name_id"]

        return super().to_internal_value(data)

    def validate(self, attrs):

        from factory.yarn.sizing.models import SizingOutcome
        from factory.loom.models import Loom

        # Resolve sizingOutcome
        sizing_outcome = attrs.get("sizing_outcome")
        so_id = self.initial_data.get("sizing_outcome") or self.initial_data.get("sizing_outcome_id") or self.initial_data.get("sizingOutcomeId")
        if not sizing_outcome and so_id:
            try:
                attrs["sizing_outcome"] = SizingOutcome.objects.get(id=so_id)
            except SizingOutcome.DoesNotExist:
                raise serializers.ValidationError({"sizingOutcome": [f"SizingOutcome with ID {so_id} does not exist."]})
        elif not sizing_outcome and not self.instance:
            raise serializers.ValidationError({"sizingOutcome": ["sizing_outcome (or sizingOutcomeId) is required."]})

        # Resolve beam
        beam = attrs.get("beam")
        b_id = self.initial_data.get("beam") or self.initial_data.get("beam_id") or self.initial_data.get("beamId")
        if not beam and b_id:
            try:
                attrs["beam"] = Beam.objects.get(id=b_id)
            except Beam.DoesNotExist:
                raise serializers.ValidationError({"beam": [f"Beam with ID {b_id} does not exist."]})
        elif not beam and not self.instance:
            raise serializers.ValidationError({"beam": ["beam (or beamId) is required."]})

        # Resolve loom
        loom = attrs.get("loom")
        l_id = self.initial_data.get("loom") or self.initial_data.get("loom_id") or self.initial_data.get("loomId")
        if not loom and l_id:
            try:
                attrs["loom"] = Loom.objects.get(id=l_id)
            except Loom.DoesNotExist:
                raise serializers.ValidationError({"loom": [f"Loom with ID {l_id} does not exist."]})
        elif not loom and not self.instance:
            raise serializers.ValidationError({"loom": ["loom (or loomId) is required."]})

        # Resolve installation_date
        inst_date = attrs.get("installation_date") or self.initial_data.get("installation_date") or self.initial_data.get("installationDate")
        if inst_date and not attrs.get("installation_date"):
            attrs["installation_date"] = inst_date

        return attrs

    def create(self, validated_data):
        from .services import load_beam_onto_loom
        request = self.context.get("request")
        user = request.user if request and request.user and request.user.is_authenticated else None

        sizing_outcome = validated_data.pop("sizing_outcome")
        beam = validated_data.pop("beam")
        loom = validated_data.pop("loom")

        return load_beam_onto_loom(
            sizing_outcome=sizing_outcome,
            beam_or_id=beam,
            loom_or_id=loom,
            user=user,
            request=request,
            **validated_data,
        )

    def update(self, instance, validated_data):
        from factory.cloth.services import sync_beam_loading_stock_costs
        request = self.context.get("request")
        user = request.user if request and request.user and request.user.is_authenticated else None

        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        if user:
            instance.updated_by = user
        instance.recalculate_set_costs()
        instance.save()
        sync_beam_loading_stock_costs(instance)
        return instance


class BatchBeamLoadingSerializer(serializers.Serializer):
    """
    Serializer to load multiple Beams for a single SizingOutcome in one API call.
    Payload:
      {
        "sizing_outcome": 25,
        "loadings": [
          { "beam_id": 101, "loom_id": 1, "installation_date": "2026-10-03" },
          { "beam_id": 102, "loom_id": 2, "installation_date": "2026-10-03" }
        ]
      }
    """
    sizing_outcome = serializers.IntegerField(required=False)
    sizingOutcomeId = serializers.IntegerField(required=False)
    loadings = serializers.ListField(
        child=serializers.DictField(),
        allow_empty=False,
    )

    def validate(self, attrs):
        from factory.yarn.sizing.models import SizingOutcome
        so_id = attrs.get("sizing_outcome") or attrs.get("sizingOutcomeId") or self.initial_data.get("sizing_outcome") or self.initial_data.get("sizingOutcomeId")
        if not so_id:
            raise serializers.ValidationError({"sizing_outcome": ["sizing_outcome ID is required."]})
        try:
            attrs["sizing_outcome_obj"] = SizingOutcome.objects.get(id=so_id)
        except SizingOutcome.DoesNotExist:
            raise serializers.ValidationError({"sizing_outcome": [f"SizingOutcome #{so_id} does not exist."]})

        loadings = attrs.get("loadings", [])
        if not loadings:
            raise serializers.ValidationError({"loadings": ["At least one loading item is required."]})

        # Check for duplicate beams in payload
        beam_ids = [item.get("beam_id") or item.get("beamId") or item.get("beam") for item in loadings]
        if len(beam_ids) != len(set(beam_ids)):
            raise serializers.ValidationError({"loadings": ["Duplicate beam IDs detected in the batch loading list."]})

        # Check for duplicate looms in payload
        loom_ids = [item.get("loom_id") or item.get("loomId") or item.get("loom") for item in loadings]
        if len(loom_ids) != len(set(loom_ids)):
            raise serializers.ValidationError({"loadings": ["Duplicate loom IDs detected in the batch loading list."]})

        return attrs


# ── Production Serializer ────────────────────────────────────────────────────

class ProductionSerializer(serializers.ModelSerializer):
    """
    Records cloth/fabric production built from a loaded Beam on a Loom.
    """
    from .models import BeamLoading, Production

    beamLoading = serializers.PrimaryKeyRelatedField(
        source="beam_loading",
        queryset=BeamLoading.objects.all(),
        required=False,
    )
    beamLoadingId = serializers.IntegerField(source="beam_loading_id", required=False, write_only=True)

    beam = serializers.SerializerMethodField()
    loom = serializers.SerializerMethodField()
    beamId = serializers.SerializerMethodField()
    loomId = serializers.SerializerMethodField()
    beamDetail = serializers.SerializerMethodField()
    loomDetail = serializers.SerializerMethodField()

    productionDate = serializers.DateField(source="production_date", required=False)
    shift = serializers.CharField(required=False, allow_blank=True, default="General")
    metersProduced = serializers.DecimalField(source="meters_produced", max_digits=15, decimal_places=6)
    operatorName = serializers.CharField(source="operator_name", required=False, allow_blank=True, default="")
    remarks = serializers.CharField(required=False, allow_blank=True, default="")
    beamEmptied = serializers.BooleanField(source="beam_emptied", required=False, default=False)

    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        from .models import Production
        model = Production
        fields = [
            "id",
            "beamLoading",
            "beamLoadingId",
            "beam",
            "loom",
            "beamId",
            "loomId",
            "beamDetail",
            "loomDetail",
            "productionDate",
            "shift",
            "metersProduced",
            "operatorName",
            "remarks",
            "beamEmptied",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]
        read_only_fields = [
            "id",
            "beam",
            "loom",
            "beamId",
            "loomId",
            "beamDetail",
            "loomDetail",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]

    def get_beam(self, obj):
        beam = obj.beam
        return beam.id if beam else None

    def get_loom(self, obj):
        loom = obj.loom
        return loom.id if loom else None

    def get_beamId(self, obj):
        return self.get_beam(obj)

    def get_loomId(self, obj):
        return self.get_loom(obj)

    def get_beamDetail(self, obj):
        beam = obj.beam
        if beam:
            return {"id": beam.id, "beamNumber": beam.beam_number, "status": beam.status}
        return None

    def get_loomDetail(self, obj):
        loom = obj.loom
        if loom:
            return {"id": loom.id, "loomCode": loom.loom_code, "status": loom.status}
        return None

    def get_createdBy(self, obj):
        if obj.created_by:
            return {"id": obj.created_by.id, "username": obj.created_by.username}
        return None

    def get_updatedBy(self, obj):
        if obj.updated_by:
            return {"id": obj.updated_by.id, "username": obj.updated_by.username}
        return None

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        mapping = {
            "beam_loading": "beamLoading",
            "beam_loading_id": "beamLoadingId",
            "production_date": "productionDate",
            "meters_produced": "metersProduced",
            "operator_name": "operatorName",
            "beam_emptied": "beamEmptied",
        }
        for snake, camel in mapping.items():
            if snake in data and camel not in data:
                data[camel] = data[snake]
        return super().to_internal_value(data)

    def validate(self, attrs):

        from .models import BeamLoading

        loading = attrs.get("beam_loading")
        loading_id = (
            self.initial_data.get("beam_loading")
            or self.initial_data.get("beam_loading_id")
            or self.initial_data.get("beamLoadingId")
            or self.initial_data.get("beamLoading")
        )

        if not loading and loading_id:
            try:
                attrs["beam_loading"] = BeamLoading.objects.get(id=loading_id)
            except BeamLoading.DoesNotExist:
                raise serializers.ValidationError({
                    "beamLoading": [f"BeamLoading #{loading_id} does not exist."]
                })
        elif not loading and not self.instance:
            raise serializers.ValidationError({
                "beamLoading": ["beam_loading (or beamLoadingId) is required."]
            })

        prod_date = attrs.get("production_date") or self.initial_data.get("production_date") or self.initial_data.get("productionDate")
        if not prod_date and not self.instance:
            raise serializers.ValidationError({
                "productionDate": ["productionDate (or production_date) is required."]
            })
        if prod_date and not attrs.get("production_date"):
            attrs["production_date"] = prod_date

        return attrs

    def create(self, validated_data):
        from .services import record_production_entry
        request = self.context.get("request")
        user = request.user if request and request.user and request.user.is_authenticated else None

        loading = validated_data.pop("beam_loading")
        production_date = validated_data.pop("production_date")
        meters_produced = validated_data.pop("meters_produced")
        shift = validated_data.pop("shift", "General")
        operator_name = validated_data.pop("operator_name", "")
        remarks = validated_data.pop("remarks", "")
        beam_emptied = validated_data.pop("beam_emptied", False)

        return record_production_entry(
            beam_loading_or_id=loading,
            production_date=production_date,
            meters_produced=meters_produced,
            shift=shift,
            operator_name=operator_name,
            remarks=remarks,
            beam_emptied=beam_emptied,
            user=user,
            request=request,
        )

