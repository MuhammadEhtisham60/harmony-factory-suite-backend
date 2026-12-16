"""
Serializers for Cloth Production and Inventory.

Provides:
- Dual camelCase and snake_case API compatibility.
- Comprehensive validations (positive lengths, loading status, allocation constraints).
- Optimized nested representations avoiding N+1 queries.
- Clean audit fields.
"""

from decimal import Decimal
from rest_framework import serializers

from factory.beam.models import Beam, BeamLoading
from factory.loom.models import Loom
from .models import (
    ClothName,
    ClothPatch,
    ClothStock,
    CleanClothStock,
    DefectedClothStock,
    ClothOutgoing,
    ClothOutgoingItem,
)
from .services import (
    create_cloth_patch,
    calculate_patch_weft_metrics,
    create_clean_cloth_stock,
    update_clean_cloth_stock,
    create_defected_cloth_stock,
    update_defected_cloth_stock,
    create_cloth_outgoing,
    validate_patch_allocation,
    resolve_loading_base_cost_per_meter,
    resolve_patch_base_cost_per_meter,
    resolve_patch_unit_cost_per_meter,
    resolve_patch_full_cost,
    resolve_patch_clean_unit_cost_per_meter,
    resolve_patch_expense_metrics,
    sync_beam_loading_stock_costs,
    sync_patch_clean_stock_costs,
)


class ClothNameSerializer(serializers.ModelSerializer):
    """
    Serializer for ClothName master model.
    Normalizes whitespace and rejects case-insensitive duplicates.
    """
    name = serializers.CharField(max_length=150)
    warpCount = serializers.CharField(source="warp_count", required=False, allow_blank=True, default="")
    warp_count = serializers.CharField(read_only=True)
    weftCount = serializers.CharField(source="weft_count", required=False, allow_blank=True, default="")
    weft_count = serializers.CharField(read_only=True)
    reedCount = serializers.DecimalField(source="reed_count", max_digits=15, decimal_places=6, required=False, allow_null=True)
    reed_count = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    pickCount = serializers.DecimalField(source="pick_count", max_digits=15, decimal_places=6, required=False, allow_null=True)
    pick_count = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    reedWidth = serializers.DecimalField(source="reed_width", max_digits=15, decimal_places=6, required=False, allow_null=True)
    reed_width = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        model = ClothName
        fields = [
            "id",
            "name",
            "warpCount",
            "warp_count",
            "weftCount",
            "weft_count",
            "reedCount",
            "reed_count",
            "pickCount",
            "pick_count",
            "reedWidth",
            "reed_width",
            "description",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
            "createdBy",
            "updatedBy",
        ]
        read_only_fields = [
            "id",
            "warp_count",
            "weft_count",
            "reed_count",
            "pick_count",
            "reed_width",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
            "createdBy",
            "updatedBy",
        ]

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        mapping = {
            "warp_count": "warpCount",
            "weft_count": "weftCount",
            "reed_count": "reedCount",
            "pick_count": "pickCount",
            "reed_width": "reedWidth",
        }
        for snake, camel in mapping.items():
            if snake in data and camel not in data:
                data[camel] = data.pop(snake)

        for field in ("reedCount", "pickCount", "reedWidth"):
            if field in data and (data[field] == "" or data[field] is None):
                data[field] = None

        return super().to_internal_value(data)

    def get_createdBy(self, obj):
        if obj.created_by:
            return {"id": obj.created_by.id, "username": obj.created_by.username}
        return None

    def get_updatedBy(self, obj):
        if obj.updated_by:
            return {"id": obj.updated_by.id, "username": obj.updated_by.username}
        return None

    def validate_name(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Cloth name cannot be blank.")
        qs = ClothName.objects.filter(name__iexact=cleaned)
        if self.instance:
            qs = qs.exclude(id=self.instance.id)
        if qs.exists():
            raise serializers.ValidationError(f"Cloth name '{cleaned}' already exists (case-insensitive).")
        return cleaned

    def create(self, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        validated_data["created_by"] = user
        validated_data["updated_by"] = user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        if user:
            validated_data["updated_by"] = user
        return super().update(instance, validated_data)


def _format_cloth_name_summary(cn):
    if not cn:
        return None
    return {
        "id": cn.id,
        "name": cn.name,
        "warpCount": cn.warp_count,
        "weftCount": cn.weft_count,
        "reedCount": cn.reed_count,
        "pickCount": cn.pick_count,
        "reedWidth": cn.reed_width,
    }


class ClothPatchSerializer(serializers.ModelSerializer):
    """
    Serializer for ClothPatch (used by both ClothPatchViewSet and Raw Stock screen).
    Supports individual patch creation, rich nested loom/beam/loading details,
    and allocation metrics.
    """
    patchNumber = serializers.CharField(source="patch_number")
    patch_number = serializers.CharField(required=False)
    serialNumber = serializers.IntegerField(source="serial_number", read_only=True)
    serial_number = serializers.IntegerField(read_only=True)

    clothName = serializers.SerializerMethodField()
    cloth_name = serializers.PrimaryKeyRelatedField(
        queryset=ClothName.objects.all(),
        required=False,
    )
    clothNameId = serializers.IntegerField(source="cloth_name_id", required=False, write_only=True)

    loom = serializers.PrimaryKeyRelatedField(
        queryset=Loom.objects.all(),
        required=False,
    )
    loomId = serializers.IntegerField(source="loom_id", required=False, write_only=True)
    loomDetail = serializers.SerializerMethodField()

    beam = serializers.PrimaryKeyRelatedField(
        queryset=Beam.objects.all(),
        required=False,
    )
    beamId = serializers.IntegerField(source="beam_id", required=False, write_only=True)
    beamDetail = serializers.SerializerMethodField()

    beamLoading = serializers.PrimaryKeyRelatedField(
        source="beam_loading",
        queryset=BeamLoading.objects.all(),
        required=False,
    )
    beamLoadingId = serializers.IntegerField(source="beam_loading_id", required=False, write_only=True)
    beam_loading = serializers.PrimaryKeyRelatedField(
        queryset=BeamLoading.objects.all(),
        required=False,
    )

    patchDate = serializers.DateField(source="patch_date")
    patch_date = serializers.DateField(required=False)

    bundleCount = serializers.IntegerField(source="bundle_count", default=1)
    bundle_count = serializers.IntegerField(required=False, default=1)

    productiveLength = serializers.DecimalField(source="productive_length", max_digits=15, decimal_places=6)
    productive_length = serializers.DecimalField(max_digits=15, decimal_places=6, required=False)

    weftYarnRatePerLb = serializers.DecimalField(source="weft_yarn_rate_per_lb", max_digits=15, decimal_places=6, required=False, allow_null=True)
    weft_yarn_rate_per_lb = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)

    weftWeightPerMeter = serializers.DecimalField(source="weft_weight_per_meter", max_digits=15, decimal_places=6, required=False, allow_null=True)
    weft_weight_per_meter = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)

    weftRatePerMeter = serializers.DecimalField(source="weft_rate_per_meter", max_digits=15, decimal_places=6, required=False, allow_null=True)
    weft_rate_per_meter = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)

    weftCost = serializers.DecimalField(source="weft_cost", max_digits=18, decimal_places=6, required=False)
    weft_cost = serializers.DecimalField(max_digits=18, decimal_places=6, required=False)

    lakhaiCostPerMeter = serializers.DecimalField(source="lakhai_cost_per_meter", max_digits=15, decimal_places=6, required=False, allow_null=True)
    lakhai_cost_per_meter = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)

    warpingSizingCostPerMeter = serializers.DecimalField(source="warping_sizing_cost_per_meter", max_digits=15, decimal_places=6, required=False, allow_null=True)
    warping_sizing_cost_per_meter = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)

    warpRatePerMeter = serializers.DecimalField(source="warp_rate_per_meter", max_digits=15, decimal_places=6, required=False, allow_null=True)
    warp_rate_per_meter = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)

    status = serializers.CharField(read_only=True)

    parentPatch = serializers.PrimaryKeyRelatedField(source="parent_patch", read_only=True)
    parent_patch = serializers.PrimaryKeyRelatedField(read_only=True)
    parentPatchNumber = serializers.CharField(source="parent_patch.patch_number", read_only=True, default=None)

    sampleLength = serializers.DecimalField(source="sample_length", max_digits=15, decimal_places=6, read_only=True)
    sample_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)

    totalCostOverride = serializers.DecimalField(source="total_cost_override", max_digits=18, decimal_places=6, read_only=True)
    total_cost_override = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)

    cleanAllocatedLength = serializers.DecimalField(source="clean_allocated_length", max_digits=15, decimal_places=6, read_only=True)
    clean_allocated_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)

    defectedAllocatedLength = serializers.DecimalField(source="defected_allocated_length", max_digits=15, decimal_places=6, read_only=True)
    defected_allocated_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)

    classifiedLength = serializers.DecimalField(source="classified_length", max_digits=15, decimal_places=6, read_only=True)
    classified_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)

    unallocatedLength = serializers.DecimalField(source="unallocated_length", max_digits=15, decimal_places=6, read_only=True)
    unallocated_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)

    remarks = serializers.CharField(required=False, allow_blank=True, default="")

    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()
    setNo = serializers.SerializerMethodField()
    set_no = serializers.SerializerMethodField()
    availableLength = serializers.SerializerMethodField()
    available_length = serializers.SerializerMethodField()
    baseUnitCostPerMeter = serializers.SerializerMethodField()
    base_unit_cost_per_meter = serializers.SerializerMethodField()
    unitCostPerMeter = serializers.SerializerMethodField()
    unit_cost_per_meter = serializers.SerializerMethodField()
    totalCost = serializers.SerializerMethodField()
    total_cost = serializers.SerializerMethodField()
    expenseCostPerMeter = serializers.SerializerMethodField()
    expense_cost_per_meter = serializers.SerializerMethodField()
    expenseCost = serializers.SerializerMethodField()
    expense_cost = serializers.SerializerMethodField()
    unitCostWithExpensePerMeter = serializers.SerializerMethodField()
    unit_cost_with_expense_per_meter = serializers.SerializerMethodField()
    totalCostWithExpense = serializers.SerializerMethodField()
    total_cost_with_expense = serializers.SerializerMethodField()
    expenseSourceMonth = serializers.SerializerMethodField()
    setCostBreakdown = serializers.SerializerMethodField()

    class Meta:
        model = ClothPatch
        fields = [
            "id",
            "setNo",
            "set_no",
            "patchNumber",
            "patch_number",
            "serialNumber",
            "serial_number",
            "clothName",
            "cloth_name",
            "clothNameId",
            "loom",
            "loomId",
            "loomDetail",
            "beam",
            "beamId",
            "beamDetail",
            "beamLoading",
            "beamLoadingId",
            "beam_loading",
            "patchDate",
            "patch_date",
            "bundleCount",
            "bundle_count",
            "productiveLength",
            "productive_length",
            "weftYarnRatePerLb",
            "weft_yarn_rate_per_lb",
            "weftWeightPerMeter",
            "weft_weight_per_meter",
            "weftRatePerMeter",
            "weft_rate_per_meter",
            "weftCost",
            "weft_cost",
            "lakhaiCostPerMeter",
            "lakhai_cost_per_meter",
            "warpingSizingCostPerMeter",
            "warping_sizing_cost_per_meter",
            "warpRatePerMeter",
            "warp_rate_per_meter",
            "status",
            "parentPatch",
            "parent_patch",
            "parentPatchNumber",
            "sampleLength",
            "sample_length",
            "totalCostOverride",
            "total_cost_override",
            "cleanAllocatedLength",
            "clean_allocated_length",
            "defectedAllocatedLength",
            "defected_allocated_length",
            "classifiedLength",
            "classified_length",
            "unallocatedLength",
            "unallocated_length",
            "availableLength",
            "available_length",
            "baseUnitCostPerMeter",
            "base_unit_cost_per_meter",
            "unitCostPerMeter",
            "unit_cost_per_meter",
            "totalCost",
            "total_cost",
            "expenseCostPerMeter",
            "expense_cost_per_meter",
            "expenseCost",
            "expense_cost",
            "unitCostWithExpensePerMeter",
            "unit_cost_with_expense_per_meter",
            "totalCostWithExpense",
            "total_cost_with_expense",
            "expenseSourceMonth",
            "setCostBreakdown",
            "remarks",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
            "createdBy",
            "updatedBy",
        ]
        read_only_fields = [
            "id",
            "serialNumber",
            "serial_number",
            "status",
            "parentPatch",
            "parent_patch",
            "parentPatchNumber",
            "sampleLength",
            "sample_length",
            "totalCostOverride",
            "total_cost_override",
            "setNo",
            "set_no",
            "cleanAllocatedLength",
            "clean_allocated_length",
            "defectedAllocatedLength",
            "defected_allocated_length",
            "classifiedLength",
            "classified_length",
            "unallocatedLength",
            "unallocated_length",
            "availableLength",
            "available_length",
            "baseUnitCostPerMeter",
            "base_unit_cost_per_meter",
            "unitCostPerMeter",
            "unit_cost_per_meter",
            "totalCost",
            "total_cost",
            "setCostBreakdown",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
            "createdBy",
            "updatedBy",
        ]

    def get_clothName(self, obj):
        return _format_cloth_name_summary(obj.cloth_name)

    def get_loomDetail(self, obj):
        if obj.loom:
            return {
                "id": obj.loom.id,
                "loomCode": obj.loom.loom_code,
                "loom_code": obj.loom.loom_code,
                "loomName": obj.loom.loom_name,
                "status": obj.loom.status,
            }
        return None

    def get_beamDetail(self, obj):
        if obj.beam:
            return {
                "id": obj.beam.id,
                "beamNumber": obj.beam.beam_number,
                "beam_number": obj.beam.beam_number,
                "beamName": obj.beam.beam_name,
                "status": obj.beam.status,
            }
        return None

    def get_createdBy(self, obj):
        if obj.created_by:
            return {"id": obj.created_by.id, "username": obj.created_by.username}
        return None

    def get_updatedBy(self, obj):
        if obj.updated_by:
            return {"id": obj.updated_by.id, "username": obj.updated_by.username}
        return None

    def get_setNo(self, obj):
        if obj.beam_loading and obj.beam_loading.sizing_outcome:
            return obj.beam_loading.sizing_outcome.set_no or ""
        return ""

    def get_set_no(self, obj):
        return self.get_setNo(obj)

    def _get_available_decimal(self, obj):
        productive = Decimal(str(obj.productive_length or 0))
        defected = max(Decimal("0"), Decimal(str(obj.defected_allocated_length or 0)))
        sampled = max(Decimal("0"), Decimal(str(obj.sample_length or 0)))
        return max(Decimal("0.000000"), productive - defected - sampled)

    def _get_unit_cost_decimal(self, obj):
        cache = self.context.setdefault("_patch_unit_cost_cache", {})
        if obj.id not in cache:
            cache[obj.id] = resolve_patch_clean_unit_cost_per_meter(obj)
        return cache[obj.id]

    def get_availableLength(self, obj):
        return str(self._get_available_decimal(obj).quantize(Decimal("0.000000")))

    def get_available_length(self, obj):
        return self.get_availableLength(obj)

    def get_baseUnitCostPerMeter(self, obj):
        return str(resolve_patch_base_cost_per_meter(obj))

    def get_base_unit_cost_per_meter(self, obj):
        return self.get_baseUnitCostPerMeter(obj)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        loading = getattr(instance, "beam_loading", None)
        if loading:
            if data.get("lakhaiCostPerMeter") is None and loading.lakhai is not None:
                val = str(loading.lakhai)
                data["lakhaiCostPerMeter"] = val
                data["lakhai_cost_per_meter"] = val
            if data.get("warpingSizingCostPerMeter") is None and loading.warping_sizing_cost_per_meter is not None:
                val = str(loading.warping_sizing_cost_per_meter)
                data["warpingSizingCostPerMeter"] = val
                data["warping_sizing_cost_per_meter"] = val
            if data.get("warpRatePerMeter") is None and loading.warp_rate_per_meter is not None:
                val = str(loading.warp_rate_per_meter)
                data["warpRatePerMeter"] = val
                data["warp_rate_per_meter"] = val
        return data

    def get_unitCostPerMeter(self, obj):
        return str(self._get_unit_cost_decimal(obj))

    def get_unit_cost_per_meter(self, obj):
        return self.get_unitCostPerMeter(obj)

    def get_totalCost(self, obj):
        avail = self._get_available_decimal(obj)
        if avail <= Decimal("0"):
            return "0.000000"
        return str(resolve_patch_full_cost(obj))

    def get_total_cost(self, obj):
        return self.get_totalCost(obj)

    def _get_expense_metrics(self, obj):
        alloc_map = self.context.get("_expense_alloc_map")
        if alloc_map is None:
            from .services import build_month_expense_allocation_map
            alloc_map = build_month_expense_allocation_map()
            self.context["_expense_alloc_map"] = alloc_map
        cache = self.context.setdefault("_patch_expense_metrics_cache", {})
        if obj.id not in cache:
            cache[obj.id] = resolve_patch_expense_metrics(obj, alloc_map)
        return cache[obj.id]

    def get_expenseCostPerMeter(self, obj):
        return str(self._get_expense_metrics(obj)["clean_expense_unit_cost_per_meter"])

    def get_expense_cost_per_meter(self, obj):
        return self.get_expenseCostPerMeter(obj)

    def get_expenseCost(self, obj):
        avail = self._get_available_decimal(obj)
        if avail <= Decimal("0"):
            return "0.000000"
        return str(self._get_expense_metrics(obj)["expense_cost"])

    def get_expense_cost(self, obj):
        return self.get_expenseCost(obj)

    def get_unitCostWithExpensePerMeter(self, obj):
        base_unit = self._get_unit_cost_decimal(obj)
        exp_unit = self._get_expense_metrics(obj)["clean_expense_unit_cost_per_meter"]
        return str((base_unit + exp_unit).quantize(Decimal("0.000000")))

    def get_unit_cost_with_expense_per_meter(self, obj):
        return self.get_unitCostWithExpensePerMeter(obj)

    def get_totalCostWithExpense(self, obj):
        avail = self._get_available_decimal(obj)
        if avail <= Decimal("0"):
            return "0.000000"
        base_cost = resolve_patch_full_cost(obj)
        exp_cost = self._get_expense_metrics(obj)["expense_cost"]
        return str((base_cost + exp_cost).quantize(Decimal("0.000000")))

    def get_total_cost_with_expense(self, obj):
        return self.get_totalCostWithExpense(obj)

    def get_expenseSourceMonth(self, obj):
        return self._get_expense_metrics(obj)["alloc"]["source_expense_month"]

    def get_setCostBreakdown(self, obj):
        cache = self.context.setdefault("_set_prod_summary_cache", {})
        return _serialize_loading_cost_breakdown(getattr(obj, "beam_loading", None), cache)

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        mapping = {
            "patch_number": "patchNumber",
            "cloth_name": "clothName",
            "cloth_name_id": "clothNameId",
            "loom_id": "loomId",
            "beam_id": "beamId",
            "beam_loading_id": "beamLoadingId",
            "beam_loading": "beamLoading",
            "patch_date": "patchDate",
            "bundle_count": "bundleCount",
            "productive_length": "productiveLength",
            "weft_yarn_rate_per_lb": "weftYarnRatePerLb",
            "weft_weight_per_meter": "weftWeightPerMeter",
            "weft_rate_per_meter": "weftRatePerMeter",
            "weft_cost": "weftCost",
            "lakhai_cost_per_meter": "lakhaiCostPerMeter",
            "warping_sizing_cost_per_meter": "warpingSizingCostPerMeter",
            "warp_rate_per_meter": "warpRatePerMeter",
        }
        for snake, camel in mapping.items():
            if snake in data and camel not in data:
                data[camel] = data[snake]
        return super().to_internal_value(data)

    def validate(self, attrs):
        # Resolve beamLoading
        loading = attrs.get("beam_loading")
        loading_id = (
            self.initial_data.get("beam_loading")
            or self.initial_data.get("beam_loading_id")
            or self.initial_data.get("beamLoading")
            or self.initial_data.get("beamLoadingId")
        )
        if not loading and loading_id:
            try:
                attrs["beam_loading"] = BeamLoading.objects.get(id=loading_id)
            except BeamLoading.DoesNotExist:
                raise serializers.ValidationError({"beamLoading": [f"BeamLoading #{loading_id} does not exist."]})
        elif not loading and not self.instance:
            raise serializers.ValidationError({"beamLoading": ["beam_loading (or beamLoadingId) is required."]})

        resolved_loading = attrs.get("beam_loading") or (self.instance.beam_loading if self.instance else None)

        # Resolve loom
        loom = attrs.get("loom")
        loom_id = self.initial_data.get("loom") or self.initial_data.get("loom_id") or self.initial_data.get("loomId")
        if not loom and loom_id:
            try:
                attrs["loom"] = Loom.objects.get(id=loom_id)
            except Loom.DoesNotExist:
                raise serializers.ValidationError({"loom": [f"Loom #{loom_id} does not exist."]})
        elif not loom and not self.instance and resolved_loading:
            attrs["loom"] = resolved_loading.loom

        # Resolve beam
        beam = attrs.get("beam")
        beam_id = self.initial_data.get("beam") or self.initial_data.get("beam_id") or self.initial_data.get("beamId")
        if not beam and beam_id:
            try:
                attrs["beam"] = Beam.objects.get(id=beam_id)
            except Beam.DoesNotExist:
                raise serializers.ValidationError({"beam": [f"Beam #{beam_id} does not exist."]})
        elif not beam and not self.instance and resolved_loading:
            attrs["beam"] = resolved_loading.beam

        # Resolve clothName
        cloth_name = attrs.get("cloth_name")
        cn_id = self.initial_data.get("cloth_name") or self.initial_data.get("cloth_name_id") or self.initial_data.get("clothNameId")
        if not cloth_name and cn_id:
            try:
                attrs["cloth_name"] = ClothName.objects.get(id=cn_id)
            except ClothName.DoesNotExist:
                raise serializers.ValidationError({"clothName": [f"ClothName #{cn_id} does not exist."]})
        elif not cloth_name and not self.instance:
            # Check by cloth_name string if provided
            cn_str = self.initial_data.get("clothName") or self.initial_data.get("cloth_name")
            if isinstance(cn_str, str) and cn_str.strip():
                cn_obj = ClothName.objects.filter(name__iexact=cn_str.strip()).first()
                if not cn_obj:
                    cn_obj = ClothName.objects.create(name=cn_str.strip())
                attrs["cloth_name"] = cn_obj
            elif resolved_loading and getattr(resolved_loading, "cloth_name", None):
                attrs["cloth_name"] = resolved_loading.cloth_name
            elif resolved_loading and getattr(resolved_loading, "cloth_quality", None):
                cn_obj, _ = ClothName.objects.get_or_create(name=resolved_loading.cloth_quality.strip())
                attrs["cloth_name"] = cn_obj
            else:
                raise serializers.ValidationError({"clothName": ["cloth_name (or clothNameId) is required."]})

        # Productive length check
        length = attrs.get("productive_length")
        if length is not None and length <= Decimal("0.000000"):
            raise serializers.ValidationError({"productiveLength": ["Productive length must be strictly positive (> 0)."]})

        # In case of update, ensure productive_length is not reduced below already classified length
        if self.instance and length is not None:
            classified = self.instance.classified_length
            if length < classified:
                raise serializers.ValidationError({
                    "productiveLength": [
                        f"Cannot reduce productive length to {length}m because {classified}m has already "
                        f"been classified into clean/defected stock."
                    ]
                })

        return attrs

    def create(self, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        patch = create_cloth_patch(
            beam_loading_or_id=validated_data["beam_loading"],
            patch_number=validated_data["patch_number"],
            cloth_name_or_id=validated_data["cloth_name"],
            patch_date=validated_data["patch_date"],
            productive_length=validated_data["productive_length"],
            bundle_count=validated_data.get("bundle_count", 1),
            loom_or_id=validated_data.get("loom"),
            beam_or_id=validated_data.get("beam"),
            remarks=validated_data.get("remarks", ""),
            weft_yarn_rate_per_lb=validated_data.get("weft_yarn_rate_per_lb"),
            weft_weight_per_meter=validated_data.get("weft_weight_per_meter"),
            weft_rate_per_meter=validated_data.get("weft_rate_per_meter"),
            lakhai_cost_per_meter=validated_data.get("lakhai_cost_per_meter"),
            warping_sizing_cost_per_meter=validated_data.get("warping_sizing_cost_per_meter"),
            warp_rate_per_meter=validated_data.get("warp_rate_per_meter"),
            user=user,
            request=self.context.get("request"),
        )
        return patch

    def update(self, instance, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        for attr, val in validated_data.items():
            setattr(instance, attr, val)

        if any(
            k in validated_data
            for k in ("productive_length", "weft_yarn_rate_per_lb", "weft_weight_per_meter", "weft_rate_per_meter")
        ):
            metrics = calculate_patch_weft_metrics(
                loading=instance.beam_loading,
                cloth_name_obj=instance.cloth_name,
                productive_length=instance.productive_length,
                weft_yarn_rate_per_lb=instance.weft_yarn_rate_per_lb,
                weft_weight_per_meter=instance.weft_weight_per_meter,
                weft_rate_per_meter=instance.weft_rate_per_meter,
            )
            instance.weft_yarn_rate_per_lb = metrics["weft_yarn_rate_per_lb"]
            instance.weft_weight_per_meter = metrics["weft_weight_per_meter"]
            instance.weft_rate_per_meter = metrics["weft_rate_per_meter"]
            instance.weft_cost = metrics["weft_cost"]

        if user:
            instance.updated_by = user
        instance.save()
        sync_patch_clean_stock_costs(instance.id)
        if instance.beam_loading_id:
            sync_beam_loading_stock_costs(instance.beam_loading_id)
        return instance


class ClothStockSerializer(serializers.ModelSerializer):
    """
    Consolidated Cloth Stock serializer for the Cloth Stock screen.
    Returns:
      - cloth_name: { "id": ..., "name": ... }
      - total_length: clean stock total
      - defected_total_length: defective stock total
      - clean_record_count: number of clean stock entries
      - defected_record_count: number of defective stock entries
    """
    cloth_name = serializers.SerializerMethodField()
    clothName = serializers.SerializerMethodField()
    cloth_name_id = serializers.IntegerField(read_only=True)
    clothNameId = serializers.IntegerField(source="cloth_name_id", read_only=True)

    total_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    totalLength = serializers.DecimalField(source="total_length", max_digits=15, decimal_places=6, read_only=True)

    total_stock_cost = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    totalStockCost = serializers.DecimalField(source="total_stock_cost", max_digits=18, decimal_places=6, read_only=True)

    average_cost_per_meter = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    averageCostPerMeter = serializers.DecimalField(source="average_cost_per_meter", max_digits=18, decimal_places=6, read_only=True)

    defected_total_length = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    defectedTotalLength = serializers.DecimalField(source="defected_total_length", max_digits=15, decimal_places=6, read_only=True)

    clean_record_count = serializers.IntegerField(read_only=True)
    cleanRecordCount = serializers.IntegerField(source="clean_record_count", read_only=True)

    defected_record_count = serializers.IntegerField(read_only=True)
    defectedRecordCount = serializers.IntegerField(source="defected_record_count", read_only=True)

    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)

    class Meta:
        model = ClothStock
        fields = [
            "id",
            "cloth_name",
            "clothName",
            "cloth_name_id",
            "clothNameId",
            "total_length",
            "totalLength",
            "total_stock_cost",
            "totalStockCost",
            "average_cost_per_meter",
            "averageCostPerMeter",
            "defected_total_length",
            "defectedTotalLength",
            "clean_record_count",
            "cleanRecordCount",
            "defected_record_count",
            "defectedRecordCount",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_cloth_name(self, obj):
        return _format_cloth_name_summary(obj.cloth_name)

    def get_clothName(self, obj):
        return self.get_cloth_name(obj)


def _build_set_production_summary(loading, cache):
    """Build complete-set production and Tana comparison metrics for a BeamLoading's sizing set."""
    so = getattr(loading, "sizing_outcome", None)
    if not so:
        return None
    if so.id in cache:
        return cache[so.id]

    import re
    from django.db.models import Sum

    loadings_list = list(BeamLoading.objects.filter(sizing_outcome=so).select_related("cloth_name"))
    active_count = sum(
        1 for bl in loadings_list if bl.status in (BeamLoading.StatusChoices.LOADED, BeamLoading.StatusChoices.IN_PRODUCTION)
    )
    empty_count = sum(
        1 for bl in loadings_list if bl.status in (BeamLoading.StatusChoices.COMPLETED, BeamLoading.StatusChoices.EMPTY)
    )
    total_set_beams = max(int(so.total_beams or 0), len(loadings_list))
    all_beams_empty = bool(total_set_beams > 0 and active_count == 0 and empty_count >= total_set_beams)

    # Tana Calculator parameters
    reed_tar = Decimal(str(so.total_tarr or 0))
    if reed_tar <= Decimal("0"):
        reed_tar = Decimal(str(getattr(loading, "reed_count", 0) or 0))

    raw_count = str(so.count or getattr(loading, "warp_count", "") or "")
    count_match = re.search(r"(\d+(?:\.\d+)?)", raw_count)
    warp_count = Decimal(count_match.group(1)) if count_match else Decimal("0")

    yo = getattr(so, "yarn_outcome", None)
    wpb_kg = Decimal(str(getattr(yo, "outcome_weight_per_bag_kg", 0) or 0)) if yo else Decimal("0")
    bag_weight_lb = (wpb_kg * Decimal("2.20462262")).quantize(Decimal("0.0001")) if wpb_kg > Decimal("0") else Decimal("0")

    lagat_bags = Decimal(str(so.lagat_bags or 0))
    lagat_cones = Decimal(str(so.lagat_cones or 0))
    packing = Decimal(str(so.bag_packing_cone or 0))
    consumed_bags = lagat_bags + (lagat_cones / packing if packing > Decimal("0") and lagat_cones > Decimal("0") else Decimal("0"))

    wazan_per_meter_kg = (
        ((reed_tar / warp_count) * Decimal("0.00062")).quantize(Decimal("0.000001"))
        if reed_tar > Decimal("0") and warp_count > Decimal("0")
        else Decimal("0.000000")
    )
    wazan_per_meter_lb = (wazan_per_meter_kg * Decimal("2.2046")).quantize(Decimal("0.000001"))
    gazana_per_bag_meters = (
        (bag_weight_lb / wazan_per_meter_lb).quantize(Decimal("0.0001"))
        if bag_weight_lb > Decimal("0") and wazan_per_meter_lb > Decimal("0")
        else Decimal("0.0000")
    )
    if gazana_per_bag_meters > Decimal("0") and consumed_bags > Decimal("0"):
        tana_expected_meters = (gazana_per_bag_meters * consumed_bags).quantize(Decimal("0.01"))
    else:
        tana_expected_meters = Decimal(str(so.set_length_meter or 0)).quantize(Decimal("0.01"))

    so_set_length = Decimal(str(so.set_length_meter or 0))
    if so_set_length <= Decimal("0"):
        so_set_length = Decimal(str(so.total_set_lumbai or 0))
    sizing_set_length_meters = so_set_length.quantize(Decimal("0.01"))

    patch_meters = (
        ClothPatch.objects.filter(beam_loading__sizing_outcome=so, parent_patch__isnull=True)
        .aggregate(s=Sum("productive_length"))["s"]
        or Decimal("0")
    )
    clean_meters = (
        CleanClothStock.objects.filter(cloth_patch__beam_loading__sizing_outcome=so).aggregate(s=Sum("total_length"))["s"]
        or Decimal("0")
    ).quantize(Decimal("0.01"))
    defected_meters = (
        DefectedClothStock.objects.filter(cloth_patch__beam_loading__sizing_outcome=so).aggregate(s=Sum("total_length"))["s"]
        or Decimal("0")
    ).quantize(Decimal("0.01"))
    actual_produced_meters = max(clean_meters + defected_meters, patch_meters).quantize(Decimal("0.01"))

    shortage_meters = (sizing_set_length_meters - actual_produced_meters).quantize(Decimal("0.01"))
    shortage_percentage = (
        ((shortage_meters / sizing_set_length_meters) * Decimal("100")).quantize(Decimal("0.01"))
        if sizing_set_length_meters > Decimal("0")
        else Decimal("0.00")
    )
    total_warp_weight_lb = consumed_bags * bag_weight_lb
    actual_wazan_per_meter_lb = (
        (total_warp_weight_lb / actual_produced_meters).quantize(Decimal("0.000001"))
        if actual_produced_meters > Decimal("0") and total_warp_weight_lb > Decimal("0")
        else Decimal("0.000000")
    )
    actual_warp_count = (
        (
            (reed_tar * Decimal("0.00062") * Decimal("2.2046") * actual_produced_meters)
            / total_warp_weight_lb
        ).quantize(Decimal("0.01"))
        if reed_tar > Decimal("0") and actual_produced_meters > Decimal("0") and total_warp_weight_lb > Decimal("0")
        else Decimal("0.00")
    )
    variance_meters = (actual_produced_meters - tana_expected_meters).quantize(Decimal("0.01"))

    summary = {
        "sizingOutcomeId": so.id,
        "setNo": so.set_no,
        "totalBeams": total_set_beams,
        "emptyBeams": empty_count,
        "activeBeams": active_count,
        "allBeamsEmpty": all_beams_empty,
        "reedTar": str(reed_tar),
        "warpCount": str(warp_count),
        "bagWeightLb": str(bag_weight_lb),
        "consumedBags": str(consumed_bags.quantize(Decimal("0.01"))),
        "wazanPerMeterLb": str(wazan_per_meter_lb),
        "gazanaPerBagMeters": str(gazana_per_bag_meters),
        "tanaExpectedMeters": str(tana_expected_meters),
        "sizingSetLengthMeters": str(sizing_set_length_meters),
        "actualProducedMeters": str(actual_produced_meters),
        "cleanMeters": str(clean_meters),
        "defectedMeters": str(defected_meters),
        "shortageMeters": str(shortage_meters),
        "shortagePercentage": str(shortage_percentage),
        "actualWazanPerMeterLb": str(actual_wazan_per_meter_lb),
        "actualWarpCount": str(actual_warp_count),
        "varianceMeters": str(variance_meters),
    }
    cache[so.id] = summary
    return summary


def _serialize_loading_cost_breakdown(loading, summary_cache):
    """Build consistent set-level cost breakdown dictionary for a BeamLoading."""
    if not loading:
        return None

    patch_agg_cache = summary_cache.setdefault("_patch_weft_agg", {})
    if loading.id not in patch_agg_cache:
        patches = list(
            ClothPatch.objects.filter(beam_loading_id=loading.id, parent_patch__isnull=True).only(
                "productive_length",
                "weft_rate_per_meter",
                "weft_weight_per_meter",
                "weft_cost",
            )
        )
        patch_weft_total = Decimal("0.000000")
        patch_weft_meters = Decimal("0.000000")
        latest_weft_weight = Decimal("0.000000")
        for p in patches:
            p_len = Decimal(str(p.productive_length or 0))
            p_rpm = Decimal(str(p.weft_rate_per_meter or 0))
            p_wt = Decimal(str(p.weft_weight_per_meter or 0))
            p_cost = Decimal(str(p.weft_cost or 0))
            if p_cost <= Decimal("0") and p_rpm > Decimal("0") and p_len > Decimal("0"):
                p_cost = (p_rpm * p_len).quantize(Decimal("0.000001"))
            if p_cost > Decimal("0") or p_rpm > Decimal("0"):
                patch_weft_total += p_cost
                patch_weft_meters += max(Decimal("0"), p_len)
                if p_wt > Decimal("0") and latest_weft_weight <= Decimal("0"):
                    latest_weft_weight = p_wt
        patch_agg_cache[loading.id] = (patch_weft_total, patch_weft_meters, latest_weft_weight)

    patch_weft_total, patch_weft_meters, latest_weft_weight = patch_agg_cache[loading.id]

    prod_meters = Decimal(str(loading.production_meters or 0))
    yarn_bags_cost = Decimal(str(loading.weft_cost or 0))
    sizing_bill = Decimal(str(loading.sizing_bill or 0))
    likhai_cost = Decimal(str(loading.likhai_cost or loading.lakhai or 0))
    loading_weft_rpm = Decimal(str(loading.weft_rate_per_meter or 0))
    loading_weft_wt = Decimal(str(loading.weft_weight_per_meter or 0))

    if patch_weft_total > Decimal("0"):
        weft_per_meter_total = patch_weft_total.quantize(Decimal("0.000000"))
        effective_weft_rpm = (
            (patch_weft_total / patch_weft_meters).quantize(Decimal("0.000001"))
            if patch_weft_meters > Decimal("0")
            else loading_weft_rpm
        )
        effective_weft_wt = latest_weft_weight if latest_weft_weight > Decimal("0") else loading_weft_wt
        effective_total_set_cost = (yarn_bags_cost + sizing_bill + likhai_cost + weft_per_meter_total).quantize(Decimal("0.000000"))
    else:
        effective_weft_rpm = loading_weft_rpm
        effective_weft_wt = loading_weft_wt
        weft_per_meter_total = (
            (loading_weft_rpm * prod_meters).quantize(Decimal("0.000000"))
            if loading_weft_rpm > Decimal("0") and prod_meters > Decimal("0")
            else Decimal("0.000000")
        )
        effective_total_set_cost = Decimal(str(loading.total_set_cost or 0))

    lakhai_pm = Decimal(str(loading.lakhai or 0))
    warping_sizing_pm = Decimal(str(loading.warping_sizing_cost_per_meter or 0))
    warp_rpm = Decimal(str(loading.warp_rate_per_meter or 0))
    direct_base_sum = lakhai_pm + warping_sizing_pm + warp_rpm
    effective_cpm = (
        (direct_base_sum + effective_weft_rpm).quantize(Decimal("0.000000"))
        if direct_base_sum > Decimal("0")
        else Decimal(str(loading.cost_per_meter or 0))
    )

    return {
        "beamLoadingId": loading.id,
        "lakhaiCostPerMeter": str(loading.lakhai or Decimal("0.000000")),
        "warpRatePerMeter": str(loading.warp_rate_per_meter or Decimal("0.000000")),
        "warpWeightPerMeter": str(loading.warp_weight_per_meter or Decimal("0.000000")),
        "weftRatePerMeter": str(effective_weft_rpm or Decimal("0.000000")),
        "weftWeightPerMeter": str(effective_weft_wt or Decimal("0.000000")),
        "warpingSizingCostPerMeter": str(loading.warping_sizing_cost_per_meter or Decimal("0.000000")),
        "weftCost": str(yarn_bags_cost or Decimal("0.000000")),
        "weftPerMeterCost": str(weft_per_meter_total),
        "sizingBill": str(sizing_bill or Decimal("0.000000")),
        "likhaiCost": str(likhai_cost or Decimal("0.000000")),
        "totalSetCost": str(effective_total_set_cost),
        "productionMeters": str(prod_meters or Decimal("0.000000")),
        "costPerMeter": str(effective_cpm),
        "setProductionSummary": _build_set_production_summary(loading, summary_cache),
    }


class CleanClothStockSerializer(serializers.ModelSerializer):
    """
    Serializer for CleanClothStock individual detail records.
    Validates allocation invariant and links directly to ClothStock and ClothPatch.
    """
    clothStock = serializers.PrimaryKeyRelatedField(
        source="cloth_stock",
        queryset=ClothStock.objects.all(),
        required=False,
    )
    clothStockId = serializers.IntegerField(source="cloth_stock_id", required=False, write_only=True)
    cloth_stock = serializers.PrimaryKeyRelatedField(
        queryset=ClothStock.objects.all(),
        required=False,
    )

    clothName = serializers.SerializerMethodField()
    cloth_name = serializers.SerializerMethodField()

    clothPatch = serializers.PrimaryKeyRelatedField(
        source="cloth_patch",
        queryset=ClothPatch.objects.all(),
        required=False,
    )
    clothPatchId = serializers.IntegerField(source="cloth_patch_id", required=False, write_only=True)
    cloth_patch = serializers.PrimaryKeyRelatedField(
        queryset=ClothPatch.objects.all(),
        required=False,
    )

    patchNumber = serializers.SerializerMethodField()
    patch_number = serializers.SerializerMethodField()
    serialNumber = serializers.IntegerField(source="cloth_patch.serial_number", read_only=True, default=None)
    serial_number = serializers.IntegerField(source="cloth_patch.serial_number", read_only=True, default=None)

    patchProductiveLength = serializers.SerializerMethodField()
    patch_productive_length = serializers.SerializerMethodField()

    totalLength = serializers.DecimalField(source="total_length", max_digits=15, decimal_places=6)
    total_length = serializers.DecimalField(max_digits=15, decimal_places=6, required=False)

    unitCostPerMeter = serializers.DecimalField(source="unit_cost_per_meter", max_digits=18, decimal_places=6, read_only=True)
    unit_cost_per_meter = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)

    totalCost = serializers.DecimalField(source="total_cost", max_digits=18, decimal_places=6, read_only=True)
    total_cost = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)

    expenseCostPerMeter = serializers.SerializerMethodField()
    expense_cost_per_meter = serializers.SerializerMethodField()
    expenseCost = serializers.SerializerMethodField()
    expense_cost = serializers.SerializerMethodField()
    unitCostWithExpensePerMeter = serializers.SerializerMethodField()
    unit_cost_with_expense_per_meter = serializers.SerializerMethodField()
    totalCostWithExpense = serializers.SerializerMethodField()
    total_cost_with_expense = serializers.SerializerMethodField()
    expenseSourceMonth = serializers.SerializerMethodField()

    patchStatus = serializers.CharField(source="cloth_patch.status", read_only=True)
    patch_status = serializers.CharField(source="cloth_patch.status", read_only=True)

    weftYarnRatePerLb = serializers.SerializerMethodField()
    weftRatePerMeter = serializers.SerializerMethodField()
    weftCost = serializers.SerializerMethodField()
    lakhaiCostPerMeter = serializers.SerializerMethodField()
    warpingSizingCostPerMeter = serializers.SerializerMethodField()
    warpRatePerMeter = serializers.SerializerMethodField()

    setCostBreakdown = serializers.SerializerMethodField()

    stockDate = serializers.DateField(source="stock_date")
    stock_date = serializers.DateField(required=False)

    remarks = serializers.CharField(required=False, allow_blank=True, default="")

    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()
    setNo = serializers.SerializerMethodField()
    set_no = serializers.SerializerMethodField()

    class Meta:
        model = CleanClothStock
        fields = [
            "id",
            "setNo",
            "set_no",
            "clothStock",
            "clothStockId",
            "cloth_stock",
            "clothName",
            "cloth_name",
            "clothPatch",
            "clothPatchId",
            "cloth_patch",
            "patchNumber",
            "patch_number",
            "serialNumber",
            "serial_number",
            "patchStatus",
            "patch_status",
            "patchProductiveLength",
            "patch_productive_length",
            "totalLength",
            "total_length",
            "unitCostPerMeter",
            "unit_cost_per_meter",
            "totalCost",
            "total_cost",
            "expenseCostPerMeter",
            "expense_cost_per_meter",
            "expenseCost",
            "expense_cost",
            "unitCostWithExpensePerMeter",
            "unit_cost_with_expense_per_meter",
            "totalCostWithExpense",
            "total_cost_with_expense",
            "expenseSourceMonth",
            "weftYarnRatePerLb",
            "weftRatePerMeter",
            "weftCost",
            "lakhaiCostPerMeter",
            "warpingSizingCostPerMeter",
            "warpRatePerMeter",
            "setCostBreakdown",
            "stockDate",
            "stock_date",
            "remarks",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
            "createdBy",
            "updatedBy",
        ]
        read_only_fields = [
            "id",
            "patchStatus",
            "patch_status",
            "setNo",
            "set_no",
            "clothName",
            "cloth_name",
            "patchNumber",
            "patch_number",
            "serialNumber",
            "serial_number",
            "patchProductiveLength",
            "patch_productive_length",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
            "createdBy",
            "updatedBy",
        ]

    def get_setNo(self, obj):
        if obj.cloth_patch and obj.cloth_patch.beam_loading and obj.cloth_patch.beam_loading.sizing_outcome:
            return obj.cloth_patch.beam_loading.sizing_outcome.set_no or ""
        return ""

    def get_set_no(self, obj):
        return self.get_setNo(obj)

    def get_clothName(self, obj):
        if obj.cloth_stock:
            return _format_cloth_name_summary(obj.cloth_stock.cloth_name)
        return None

    def get_cloth_name(self, obj):
        return self.get_clothName(obj)

    def get_patchNumber(self, obj):
        return obj.cloth_patch.patch_number if obj.cloth_patch else ""

    def get_patch_number(self, obj):
        return self.get_patchNumber(obj)

    def get_patchProductiveLength(self, obj):
        return str(obj.cloth_patch.productive_length) if obj.cloth_patch else "0.000000"

    def get_patch_productive_length(self, obj):
        return self.get_patchProductiveLength(obj)

    def get_weftYarnRatePerLb(self, obj):
        val = getattr(getattr(obj, "cloth_patch", None), "weft_yarn_rate_per_lb", None)
        return str(val) if val is not None else "0.000000"

    def get_weftRatePerMeter(self, obj):
        val = getattr(getattr(obj, "cloth_patch", None), "weft_rate_per_meter", None)
        return str(val) if val is not None else "0.000000"

    def get_weftCost(self, obj):
        val = getattr(getattr(obj, "cloth_patch", None), "weft_cost", None)
        return str(val) if val is not None else "0.000000"

    def get_lakhaiCostPerMeter(self, obj):
        patch = getattr(obj, "cloth_patch", None)
        val = getattr(patch, "lakhai_cost_per_meter", None)
        if val is None and patch and getattr(patch, "beam_loading", None):
            val = patch.beam_loading.lakhai
        return str(val) if val is not None else "0.000000"

    def get_warpingSizingCostPerMeter(self, obj):
        patch = getattr(obj, "cloth_patch", None)
        val = getattr(patch, "warping_sizing_cost_per_meter", None)
        if val is None and patch and getattr(patch, "beam_loading", None):
            val = patch.beam_loading.warping_sizing_cost_per_meter
        return str(val) if val is not None else "0.000000"

    def get_warpRatePerMeter(self, obj):
        patch = getattr(obj, "cloth_patch", None)
        val = getattr(patch, "warp_rate_per_meter", None)
        if val is None and patch and getattr(patch, "beam_loading", None):
            val = patch.beam_loading.warp_rate_per_meter
        return str(val) if val is not None else "0.000000"

    def _get_clean_expense_metrics(self, obj):
        patch = getattr(obj, "cloth_patch", None)
        if not patch:
            return {
                "expense_per_meter": Decimal("0.000000"),
                "expense_cost": Decimal("0.000000"),
                "source_month": "",
            }
        alloc_map = self.context.get("_expense_alloc_map")
        if alloc_map is None:
            from .services import build_month_expense_allocation_map
            alloc_map = build_month_expense_allocation_map()
            self.context["_expense_alloc_map"] = alloc_map
        p_cache = self.context.setdefault("_patch_expense_metrics_cache", {})
        if patch.id not in p_cache:
            p_cache[patch.id] = resolve_patch_expense_metrics(patch, alloc_map)
        p_metrics = p_cache[patch.id]
        rate_pm = p_metrics["clean_expense_unit_cost_per_meter"]
        clean_len = Decimal(str(getattr(obj, "total_length", None) or 0))
        exp_cost = (clean_len * rate_pm).quantize(Decimal("0.000001")) if clean_len > Decimal("0") else Decimal("0.000000")
        return {
            "expense_per_meter": rate_pm,
            "expense_cost": exp_cost,
            "source_month": p_metrics["alloc"]["source_expense_month"],
        }

    def get_expenseCostPerMeter(self, obj):
        return str(self._get_clean_expense_metrics(obj)["expense_per_meter"])

    def get_expense_cost_per_meter(self, obj):
        return self.get_expenseCostPerMeter(obj)

    def get_expenseCost(self, obj):
        return str(self._get_clean_expense_metrics(obj)["expense_cost"])

    def get_expense_cost(self, obj):
        return self.get_expenseCost(obj)

    def get_unitCostWithExpensePerMeter(self, obj):
        base_u = Decimal(str(getattr(obj, "unit_cost_per_meter", None) or 0))
        exp_u = self._get_clean_expense_metrics(obj)["expense_per_meter"]
        return str((base_u + exp_u).quantize(Decimal("0.000000")))

    def get_unit_cost_with_expense_per_meter(self, obj):
        return self.get_unitCostWithExpensePerMeter(obj)

    def get_totalCostWithExpense(self, obj):
        base_c = Decimal(str(getattr(obj, "total_cost", None) or 0))
        exp_c = self._get_clean_expense_metrics(obj)["expense_cost"]
        return str((base_c + exp_c).quantize(Decimal("0.000000")))

    def get_total_cost_with_expense(self, obj):
        return self.get_totalCostWithExpense(obj)

    def get_expenseSourceMonth(self, obj):
        return self._get_clean_expense_metrics(obj)["source_month"]

    def get_setCostBreakdown(self, obj):
        loading = getattr(getattr(obj, "cloth_patch", None), "beam_loading", None)
        cache = self.context.setdefault("_set_prod_summary_cache", {})
        return _serialize_loading_cost_breakdown(loading, cache)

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
            "cloth_stock": "clothStock",
            "cloth_stock_id": "clothStockId",
            "cloth_patch": "clothPatch",
            "cloth_patch_id": "clothPatchId",
            "total_length": "totalLength",
            "stock_date": "stockDate",
        }
        for snake, camel in mapping.items():
            if snake in data and camel not in data:
                data[camel] = data[snake]
        return super().to_internal_value(data)

    def validate(self, attrs):
        # Resolve clothPatch
        patch = attrs.get("cloth_patch")
        patch_id = (
            self.initial_data.get("cloth_patch")
            or self.initial_data.get("cloth_patch_id")
            or self.initial_data.get("clothPatch")
            or self.initial_data.get("clothPatchId")
        )
        if not patch and patch_id:
            try:
                attrs["cloth_patch"] = ClothPatch.objects.get(id=patch_id)
            except ClothPatch.DoesNotExist:
                raise serializers.ValidationError({"clothPatch": [f"ClothPatch #{patch_id} does not exist."]})
        elif not patch and not self.instance:
            raise serializers.ValidationError({"clothPatch": ["cloth_patch is required."]})

        resolved_patch = attrs.get("cloth_patch") or (self.instance.cloth_patch if self.instance else None)

        # Resolve clothStock
        stock = attrs.get("cloth_stock")
        stock_id = (
            self.initial_data.get("cloth_stock")
            or self.initial_data.get("cloth_stock_id")
            or self.initial_data.get("clothStock")
            or self.initial_data.get("clothStockId")
        )
        if not stock and stock_id:
            try:
                attrs["cloth_stock"] = ClothStock.objects.get(id=stock_id)
            except ClothStock.DoesNotExist:
                raise serializers.ValidationError({"clothStock": [f"ClothStock #{stock_id} does not exist."]})
        elif not stock and not self.instance:
            # Auto-link or auto-create ClothStock for the patch's cloth_name if omitted
            if resolved_patch and resolved_patch.cloth_name:
                stock_obj, _ = ClothStock.objects.get_or_create(
                    cloth_name=resolved_patch.cloth_name,
                    defaults={"total_length": Decimal("0.000000")}
                )
                attrs["cloth_stock"] = stock_obj
            else:
                raise serializers.ValidationError({"clothStock": ["cloth_stock is required."]})

        resolved_stock = attrs.get("cloth_stock") or (self.instance.cloth_stock if self.instance else None)

        # Validate cloth_name consistency
        if resolved_stock and resolved_patch:
            if resolved_stock.cloth_name_id != resolved_patch.cloth_name_id:
                raise serializers.ValidationError({
                    "clothStock": [
                        f"ClothStock cloth name '{resolved_stock.cloth_name.name}' does not match "
                        f"ClothPatch cloth name '{resolved_patch.cloth_name.name}'."
                    ]
                })

        # Length validation
        length = attrs.get("total_length")
        if length is not None:
            if length <= Decimal("0.000000"):
                raise serializers.ValidationError({"totalLength": ["Total length must be strictly positive (> 0)."]})
            # Check allocation invariant
            validate_patch_allocation(
                cloth_patch=resolved_patch,
                new_length=length,
                cloth_stock=resolved_stock,
                exclude_clean_id=self.instance.id if self.instance else None,
            )

        return attrs

    def create(self, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        return create_clean_cloth_stock(
            cloth_stock_or_id=validated_data["cloth_stock"],
            cloth_patch_or_id=validated_data["cloth_patch"],
            total_length=validated_data["total_length"],
            stock_date=validated_data["stock_date"],
            remarks=validated_data.get("remarks", ""),
            user=user,
            request=self.context.get("request"),
        )

    def update(self, instance, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        return update_clean_cloth_stock(
            clean_stock_or_id=instance,
            total_length=validated_data.get("total_length"),
            stock_date=validated_data.get("stock_date"),
            remarks=validated_data.get("remarks"),
            user=user,
            request=self.context.get("request"),
        )


class DefectedClothStockSerializer(serializers.ModelSerializer):
    """
    Serializer for DefectedClothStock individual detail records.
    Validates positive lengths, non-empty defect types, and allocation limits.
    """
    clothStock = serializers.PrimaryKeyRelatedField(
        source="cloth_stock",
        queryset=ClothStock.objects.all(),
        required=False,
    )
    clothStockId = serializers.IntegerField(source="cloth_stock_id", required=False, write_only=True)
    cloth_stock = serializers.PrimaryKeyRelatedField(
        queryset=ClothStock.objects.all(),
        required=False,
    )

    clothName = serializers.SerializerMethodField()
    cloth_name = serializers.SerializerMethodField()

    clothPatch = serializers.PrimaryKeyRelatedField(
        source="cloth_patch",
        queryset=ClothPatch.objects.all(),
        required=False,
    )
    clothPatchId = serializers.IntegerField(source="cloth_patch_id", required=False, write_only=True)
    cloth_patch = serializers.PrimaryKeyRelatedField(
        queryset=ClothPatch.objects.all(),
        required=False,
    )

    patchNumber = serializers.SerializerMethodField()
    patch_number = serializers.SerializerMethodField()
    serialNumber = serializers.IntegerField(source="cloth_patch.serial_number", read_only=True, default=None)
    serial_number = serializers.IntegerField(source="cloth_patch.serial_number", read_only=True, default=None)

    patchProductiveLength = serializers.SerializerMethodField()
    patch_productive_length = serializers.SerializerMethodField()

    patchStatus = serializers.CharField(source="cloth_patch.status", read_only=True)
    patch_status = serializers.CharField(source="cloth_patch.status", read_only=True)

    defectType = serializers.CharField(source="defect_type")
    defect_type = serializers.CharField(required=False)

    defectDescription = serializers.CharField(source="defect_description", required=False, allow_blank=True, default="")
    defect_description = serializers.CharField(required=False, allow_blank=True, default="")

    totalLength = serializers.DecimalField(source="total_length", max_digits=15, decimal_places=6)
    total_length = serializers.DecimalField(max_digits=15, decimal_places=6, required=False)

    stockDate = serializers.DateField(source="stock_date")
    stock_date = serializers.DateField(required=False)

    remarks = serializers.CharField(required=False, allow_blank=True, default="")

    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()
    setNo = serializers.SerializerMethodField()
    set_no = serializers.SerializerMethodField()

    class Meta:
        model = DefectedClothStock
        fields = [
            "id",
            "setNo",
            "set_no",
            "clothStock",
            "clothStockId",
            "cloth_stock",
            "clothName",
            "cloth_name",
            "clothPatch",
            "clothPatchId",
            "cloth_patch",
            "patchNumber",
            "patch_number",
            "serialNumber",
            "serial_number",
            "patchStatus",
            "patch_status",
            "patchProductiveLength",
            "patch_productive_length",
            "defectType",
            "defect_type",
            "defectDescription",
            "defect_description",
            "totalLength",
            "total_length",
            "stockDate",
            "stock_date",
            "remarks",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
            "createdBy",
            "updatedBy",
        ]
        read_only_fields = [
            "id",
            "patchStatus",
            "patch_status",
            "setNo",
            "set_no",
            "clothName",
            "cloth_name",
            "patchNumber",
            "patch_number",
            "serialNumber",
            "serial_number",
            "patchProductiveLength",
            "patch_productive_length",
            "createdAt",
            "updatedAt",
            "created_at",
            "updated_at",
            "createdBy",
            "updatedBy",
        ]

    def get_setNo(self, obj):
        if obj.cloth_patch and obj.cloth_patch.beam_loading and obj.cloth_patch.beam_loading.sizing_outcome:
            return obj.cloth_patch.beam_loading.sizing_outcome.set_no or ""
        return ""

    def get_set_no(self, obj):
        return self.get_setNo(obj)

    def get_clothName(self, obj):
        if obj.cloth_stock:
            return _format_cloth_name_summary(obj.cloth_stock.cloth_name)
        return None

    def get_cloth_name(self, obj):
        return self.get_clothName(obj)

    def get_patchNumber(self, obj):
        return obj.cloth_patch.patch_number if obj.cloth_patch else ""

    def get_patch_number(self, obj):
        return self.get_patchNumber(obj)

    def get_patchProductiveLength(self, obj):
        return str(obj.cloth_patch.productive_length) if obj.cloth_patch else "0.000000"

    def get_patch_productive_length(self, obj):
        return self.get_patchProductiveLength(obj)

    def get_weftYarnRatePerLb(self, obj):
        val = getattr(getattr(obj, "cloth_patch", None), "weft_yarn_rate_per_lb", None)
        return str(val) if val is not None else "0.000000"

    def get_weftRatePerMeter(self, obj):
        val = getattr(getattr(obj, "cloth_patch", None), "weft_rate_per_meter", None)
        return str(val) if val is not None else "0.000000"

    def get_weftCost(self, obj):
        val = getattr(getattr(obj, "cloth_patch", None), "weft_cost", None)
        return str(val) if val is not None else "0.000000"

    def get_lakhaiCostPerMeter(self, obj):
        patch = getattr(obj, "cloth_patch", None)
        val = getattr(patch, "lakhai_cost_per_meter", None)
        if val is None and patch and getattr(patch, "beam_loading", None):
            val = patch.beam_loading.lakhai
        return str(val) if val is not None else "0.000000"

    def get_warpingSizingCostPerMeter(self, obj):
        patch = getattr(obj, "cloth_patch", None)
        val = getattr(patch, "warping_sizing_cost_per_meter", None)
        if val is None and patch and getattr(patch, "beam_loading", None):
            val = patch.beam_loading.warping_sizing_cost_per_meter
        return str(val) if val is not None else "0.000000"

    def get_warpRatePerMeter(self, obj):
        patch = getattr(obj, "cloth_patch", None)
        val = getattr(patch, "warp_rate_per_meter", None)
        if val is None and patch and getattr(patch, "beam_loading", None):
            val = patch.beam_loading.warp_rate_per_meter
        return str(val) if val is not None else "0.000000"

    def get_setCostBreakdown(self, obj):
        loading = getattr(getattr(obj, "cloth_patch", None), "beam_loading", None)
        cache = self.context.setdefault("_set_prod_summary_cache", {})
        return _serialize_loading_cost_breakdown(loading, cache)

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
            "cloth_stock": "clothStock",
            "cloth_stock_id": "clothStockId",
            "cloth_patch": "clothPatch",
            "cloth_patch_id": "clothPatchId",
            "defect_type": "defectType",
            "defect_description": "defectDescription",
            "total_length": "totalLength",
            "stock_date": "stockDate",
        }
        for snake, camel in mapping.items():
            if snake in data and camel not in data:
                data[camel] = data[snake]
        return super().to_internal_value(data)

    def validate(self, attrs):
        # Resolve clothPatch
        patch = attrs.get("cloth_patch")
        patch_id = (
            self.initial_data.get("cloth_patch")
            or self.initial_data.get("cloth_patch_id")
            or self.initial_data.get("clothPatch")
            or self.initial_data.get("clothPatchId")
        )
        if not patch and patch_id:
            try:
                attrs["cloth_patch"] = ClothPatch.objects.get(id=patch_id)
            except ClothPatch.DoesNotExist:
                raise serializers.ValidationError({"clothPatch": [f"ClothPatch #{patch_id} does not exist."]})
        elif not patch and not self.instance:
            raise serializers.ValidationError({"clothPatch": ["cloth_patch is required."]})

        resolved_patch = attrs.get("cloth_patch") or (self.instance.cloth_patch if self.instance else None)

        # Resolve clothStock
        stock = attrs.get("cloth_stock")
        stock_id = (
            self.initial_data.get("cloth_stock")
            or self.initial_data.get("cloth_stock_id")
            or self.initial_data.get("clothStock")
            or self.initial_data.get("clothStockId")
        )
        if not stock and stock_id:
            try:
                attrs["cloth_stock"] = ClothStock.objects.get(id=stock_id)
            except ClothStock.DoesNotExist:
                raise serializers.ValidationError({"clothStock": [f"ClothStock #{stock_id} does not exist."]})
        elif not stock and not self.instance:
            if resolved_patch and resolved_patch.cloth_name:
                stock_obj, _ = ClothStock.objects.get_or_create(
                    cloth_name=resolved_patch.cloth_name,
                    defaults={"total_length": Decimal("0.000000")}
                )
                attrs["cloth_stock"] = stock_obj
            else:
                raise serializers.ValidationError({"clothStock": ["cloth_stock is required."]})

        resolved_stock = attrs.get("cloth_stock") or (self.instance.cloth_stock if self.instance else None)

        # Validate cloth_name consistency
        if resolved_stock and resolved_patch:
            if resolved_stock.cloth_name_id != resolved_patch.cloth_name_id:
                raise serializers.ValidationError({
                    "clothStock": [
                        f"ClothStock cloth name '{resolved_stock.cloth_name.name}' does not match "
                        f"ClothPatch cloth name '{resolved_patch.cloth_name.name}'."
                    ]
                })

        # Defect type check
        d_type = attrs.get("defect_type")
        if d_type is not None and not str(d_type).strip():
            raise serializers.ValidationError({"defectType": ["Defect type cannot be blank."]})

        # Length validation
        length = attrs.get("total_length")
        if length is not None:
            if length <= Decimal("0.000000"):
                raise serializers.ValidationError({"totalLength": ["Total length must be strictly positive (> 0)."]})
            # Check allocation invariant
            validate_patch_allocation(
                cloth_patch=resolved_patch,
                new_length=length,
                cloth_stock=resolved_stock,
                exclude_defected_id=self.instance.id if self.instance else None,
            )

        return attrs

    def create(self, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        return create_defected_cloth_stock(
            cloth_stock_or_id=validated_data["cloth_stock"],
            cloth_patch_or_id=validated_data["cloth_patch"],
            defect_type=validated_data["defect_type"],
            total_length=validated_data["total_length"],
            stock_date=validated_data["stock_date"],
            defect_description=validated_data.get("defect_description", ""),
            remarks=validated_data.get("remarks", ""),
            user=user,
            request=self.context.get("request"),
        )

    def update(self, instance, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        return update_defected_cloth_stock(
            defected_stock_or_id=instance,
            defect_type=validated_data.get("defect_type"),
            total_length=validated_data.get("total_length"),
            stock_date=validated_data.get("stock_date"),
            defect_description=validated_data.get("defect_description"),
            remarks=validated_data.get("remarks"),
            user=user,
            request=self.context.get("request"),
        )


class ClothOutgoingItemSerializer(serializers.ModelSerializer):
    thanNumber = serializers.IntegerField(source="than_number", read_only=True)
    than_number = serializers.IntegerField(read_only=True)
    clothPatchId = serializers.IntegerField(source="cloth_patch_id", read_only=True)
    cloth_patch_id = serializers.IntegerField(read_only=True)
    patchNumber = serializers.CharField(source="patch_number", read_only=True)
    patch_number = serializers.CharField(read_only=True)
    setNo = serializers.CharField(source="set_no", read_only=True)
    set_no = serializers.CharField(read_only=True)
    loomCode = serializers.CharField(source="loom_code", read_only=True)
    loom_code = serializers.CharField(read_only=True)
    beamNumber = serializers.CharField(source="beam_number", read_only=True)
    beam_number = serializers.CharField(read_only=True)
    patchDate = serializers.DateField(source="patch_date", read_only=True)
    patch_date = serializers.DateField(read_only=True)
    unitCostPerMeter = serializers.DecimalField(source="unit_cost_per_meter", max_digits=18, decimal_places=6, read_only=True)
    unit_cost_per_meter = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    totalCost = serializers.DecimalField(source="total_cost", max_digits=18, decimal_places=6, read_only=True)
    total_cost = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    expenseCostPerMeter = serializers.SerializerMethodField()
    expenseCost = serializers.SerializerMethodField()
    unitCostWithExpensePerMeter = serializers.SerializerMethodField()
    totalCostWithExpense = serializers.SerializerMethodField()
    expenseSourceMonth = serializers.SerializerMethodField()
    sellingAmount = serializers.SerializerMethodField()
    profit = serializers.SerializerMethodField()
    netProfit = serializers.SerializerMethodField()

    class Meta:
        model = ClothOutgoingItem
        fields = [
            "id",
            "thanNumber",
            "than_number",
            "clothPatchId",
            "cloth_patch_id",
            "patchNumber",
            "patch_number",
            "setNo",
            "set_no",
            "loomCode",
            "loom_code",
            "beamNumber",
            "beam_number",
            "patchDate",
            "patch_date",
            "meters",
            "unitCostPerMeter",
            "unit_cost_per_meter",
            "totalCost",
            "total_cost",
            "expenseCostPerMeter",
            "expenseCost",
            "unitCostWithExpensePerMeter",
            "totalCostWithExpense",
            "expenseSourceMonth",
            "sellingAmount",
            "profit",
            "netProfit",
        ]

    def _get_item_metrics(self, obj):
        cache = self.context.setdefault("_outgoing_item_metrics_cache", {})
        if obj.id in cache:
            return cache[obj.id]
        meters = Decimal(str(obj.meters or 0))
        base_unit = Decimal(str(obj.unit_cost_per_meter or 0))
        base_total = Decimal(str(obj.total_cost or 0))
        patch = getattr(obj, "cloth_patch", None)
        if base_total <= Decimal("0") and patch and meters > Decimal("0"):
            base_unit = resolve_patch_clean_unit_cost_per_meter(patch)
            base_total = (base_unit * meters).quantize(Decimal("0.000001"))

        exp_unit = Decimal("0.000000")
        exp_total = Decimal("0.000000")
        src_month = ""
        if patch and meters > Decimal("0"):
            alloc_map = self.context.get("_expense_alloc_map")
            if alloc_map is None:
                from .services import build_month_expense_allocation_map
                alloc_map = build_month_expense_allocation_map()
                self.context["_expense_alloc_map"] = alloc_map
            p_cache = self.context.setdefault("_patch_expense_metrics_cache", {})
            if patch.id not in p_cache:
                p_cache[patch.id] = resolve_patch_expense_metrics(patch, alloc_map)
            pm = p_cache[patch.id]
            exp_unit = pm["clean_expense_unit_cost_per_meter"]
            exp_total = (exp_unit * meters).quantize(Decimal("0.000001"))
            src_month = pm["alloc"]["source_expense_month"]

        tot_unit = (base_unit + exp_unit).quantize(Decimal("0.000000"))
        tot_cost = (base_total + exp_total).quantize(Decimal("0.000000"))
        outgoing_obj = getattr(obj, "outgoing", None)
        sell_rate = Decimal(str(getattr(outgoing_obj, "rate_per_meter", None) or 0))
        selling_amt = (meters * sell_rate).quantize(Decimal("0.01")) if sell_rate > Decimal("0") and meters > Decimal("0") else None
        gross_profit = (selling_amt - base_total).quantize(Decimal("0.01")) if selling_amt is not None else None
        net_profit = (selling_amt - tot_cost).quantize(Decimal("0.01")) if selling_amt is not None else None

        res = {
            "exp_unit": exp_unit,
            "exp_total": exp_total,
            "tot_unit": tot_unit,
            "tot_cost": tot_cost,
            "src_month": src_month,
            "selling_amt": selling_amt,
            "gross_profit": gross_profit,
            "net_profit": net_profit,
        }
        cache[obj.id] = res
        return res

    def get_expenseCostPerMeter(self, obj):
        return str(self._get_item_metrics(obj)["exp_unit"])

    def get_expenseCost(self, obj):
        return str(self._get_item_metrics(obj)["exp_total"])

    def get_unitCostWithExpensePerMeter(self, obj):
        return str(self._get_item_metrics(obj)["tot_unit"])

    def get_totalCostWithExpense(self, obj):
        return str(self._get_item_metrics(obj)["tot_cost"])

    def get_expenseSourceMonth(self, obj):
        return self._get_item_metrics(obj)["src_month"]

    def get_sellingAmount(self, obj):
        val = self._get_item_metrics(obj)["selling_amt"]
        return str(val) if val is not None else None

    def get_profit(self, obj):
        val = self._get_item_metrics(obj)["gross_profit"]
        return str(val) if val is not None else None

    def get_netProfit(self, obj):
        val = self._get_item_metrics(obj)["net_profit"]
        return str(val) if val is not None else None


class ClothOutgoingSerializer(serializers.ModelSerializer):
    """
    Serializer for ClothOutgoing dispatch documents with nested list of Than (items).
    Accepts clothName/cloth_name + patchIds/patch_ids + outgoingDate/outgoing_date.
    """
    outgoingNumber = serializers.CharField(source="outgoing_number", read_only=True)
    outgoing_number = serializers.CharField(read_only=True)

    clothName = serializers.SerializerMethodField()
    cloth_name = serializers.PrimaryKeyRelatedField(
        queryset=ClothName.objects.all(),
        required=False,
    )
    clothNameId = serializers.IntegerField(source="cloth_name_id", required=False, write_only=True)

    customerDetail = serializers.SerializerMethodField()
    customerId = serializers.IntegerField(source="customer_id", required=False, allow_null=True, write_only=True)

    outgoingDate = serializers.DateField(source="outgoing_date")
    outgoing_date = serializers.DateField(required=False)

    noOfPatches = serializers.IntegerField(source="no_of_patches", read_only=True)
    no_of_patches = serializers.IntegerField(read_only=True)

    totalMeters = serializers.DecimalField(source="total_meters", max_digits=15, decimal_places=6, read_only=True)
    total_meters = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)

    ratePerMeter = serializers.DecimalField(source="rate_per_meter", max_digits=15, decimal_places=6, required=False, allow_null=True)
    rate_per_meter = serializers.DecimalField(max_digits=15, decimal_places=6, required=False, allow_null=True)

    totalAmount = serializers.DecimalField(source="total_amount", max_digits=18, decimal_places=2, read_only=True)
    total_amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)

    totalProductionCost = serializers.SerializerMethodField()
    total_production_cost = serializers.SerializerMethodField()
    avgProductionCostPerMeter = serializers.SerializerMethodField()
    totalExpenseCost = serializers.SerializerMethodField()
    total_expense_cost = serializers.SerializerMethodField()
    totalCostWithExpense = serializers.SerializerMethodField()
    total_cost_with_expense = serializers.SerializerMethodField()
    avgTotalCostPerMeterWithExpense = serializers.SerializerMethodField()
    grossProfit = serializers.SerializerMethodField()
    gross_profit = serializers.SerializerMethodField()
    netProfit = serializers.SerializerMethodField()
    net_profit = serializers.SerializerMethodField()
    profitMarginPercent = serializers.SerializerMethodField()
    netProfitMarginPercent = serializers.SerializerMethodField()

    paymentType = serializers.CharField(source="payment_type", required=False, default="Cash")
    payment_type = serializers.CharField(required=False, default="Cash")
    creditDays = serializers.IntegerField(source="credit_days", required=False, allow_null=True)
    credit_days = serializers.IntegerField(required=False, allow_null=True)
    dueDate = serializers.DateField(source="due_date", required=False, allow_null=True)
    due_date = serializers.DateField(required=False, allow_null=True)

    clothSaleId = serializers.IntegerField(source="cloth_sale_id", read_only=True, allow_null=True)
    cloth_sale_id = serializers.IntegerField(read_only=True, allow_null=True)
    clothSaleInvoice = serializers.SerializerMethodField()

    paymentMethod = serializers.CharField(required=False, allow_blank=True, write_only=True, default="Cash")
    bankAccountId = serializers.IntegerField(required=False, allow_null=True, write_only=True)
    referenceNumber = serializers.CharField(required=False, allow_blank=True, write_only=True, default="")

    vehicleNo = serializers.CharField(source="vehicle_no", required=False, allow_blank=True, default="")
    vehicle_no = serializers.CharField(required=False, allow_blank=True, default="")

    remarks = serializers.CharField(required=False, allow_blank=True, default="")

    patchIds = serializers.ListField(
        child=serializers.IntegerField(),
        write_only=True,
        required=False,
    )
    patch_ids = serializers.ListField(
        child=serializers.IntegerField(),
        write_only=True,
        required=False,
    )

    items = ClothOutgoingItemSerializer(many=True, read_only=True)

    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    createdBy = serializers.SerializerMethodField()

    class Meta:
        model = ClothOutgoing
        fields = [
            "id",
            "outgoingNumber",
            "outgoing_number",
            "clothName",
            "cloth_name",
            "clothNameId",
            "customer",
            "customerId",
            "customerDetail",
            "outgoingDate",
            "outgoing_date",
            "noOfPatches",
            "no_of_patches",
            "totalMeters",
            "total_meters",
            "ratePerMeter",
            "rate_per_meter",
            "totalAmount",
            "total_amount",
            "totalProductionCost",
            "total_production_cost",
            "avgProductionCostPerMeter",
            "totalExpenseCost",
            "total_expense_cost",
            "totalCostWithExpense",
            "total_cost_with_expense",
            "avgTotalCostPerMeterWithExpense",
            "grossProfit",
            "gross_profit",
            "netProfit",
            "net_profit",
            "profitMarginPercent",
            "netProfitMarginPercent",
            "paymentType",
            "payment_type",
            "creditDays",
            "credit_days",
            "dueDate",
            "due_date",
            "clothSaleId",
            "cloth_sale_id",
            "clothSaleInvoice",
            "paymentMethod",
            "bankAccountId",
            "referenceNumber",
            "vehicleNo",
            "vehicle_no",
            "remarks",
            "patchIds",
            "patch_ids",
            "items",
            "createdAt",
            "created_at",
            "createdBy",
        ]
        read_only_fields = [
            "id",
            "outgoingNumber",
            "outgoing_number",
            "noOfPatches",
            "no_of_patches",
            "totalMeters",
            "total_meters",
            "totalAmount",
            "total_amount",
            "totalProductionCost",
            "total_production_cost",
            "avgProductionCostPerMeter",
            "totalExpenseCost",
            "total_expense_cost",
            "totalCostWithExpense",
            "total_cost_with_expense",
            "avgTotalCostPerMeterWithExpense",
            "grossProfit",
            "gross_profit",
            "netProfit",
            "net_profit",
            "profitMarginPercent",
            "netProfitMarginPercent",
            "clothSaleId",
            "cloth_sale_id",
            "clothSaleInvoice",
            "items",
            "createdAt",
            "created_at",
            "createdBy",
        ]

    def get_clothName(self, obj):
        return _format_cloth_name_summary(obj.cloth_name)

    def get_customerDetail(self, obj):
        if obj.customer:
            return {
                "id": obj.customer.id,
                "customerName": obj.customer.customer_name,
                "companyName": getattr(obj.customer, "company_name", "") or "",
                "phone": getattr(obj.customer, "phone", "") or "",
            }
        return None

    def get_createdBy(self, obj):
        if obj.created_by:
            return {"id": obj.created_by.id, "username": obj.created_by.username}
        return None

    def get_clothSaleInvoice(self, obj):
        return obj.cloth_sale.invoice_number if obj.cloth_sale else ""

    def _get_cost_and_profit_metrics(self, obj):
        cache = self.context.setdefault("_outgoing_profit_cache", {})
        if obj.id in cache:
            return cache[obj.id]

        total_meters = Decimal(str(obj.total_meters or 0))
        sell_rate = Decimal(str(obj.rate_per_meter or 0))
        sell_total = Decimal(str(obj.total_amount or 0))
        if sell_total <= Decimal("0") and sell_rate > Decimal("0") and total_meters > Decimal("0"):
            sell_total = (sell_rate * total_meters).quantize(Decimal("0.01"))

        alloc_map = self.context.get("_expense_alloc_map")
        if alloc_map is None:
            from .services import build_month_expense_allocation_map
            alloc_map = build_month_expense_allocation_map()
            self.context["_expense_alloc_map"] = alloc_map
        p_cache = self.context.setdefault("_patch_expense_metrics_cache", {})

        base_cost_sum = Decimal("0.000000")
        exp_cost_sum = Decimal("0.000000")
        for it in obj.items.all():
            m = Decimal(str(it.meters or 0))
            it_base = Decimal(str(it.total_cost or 0))
            patch = getattr(it, "cloth_patch", None)
            if it_base <= Decimal("0") and patch and m > Decimal("0"):
                it_base = (resolve_patch_clean_unit_cost_per_meter(patch) * m).quantize(Decimal("0.000001"))
            base_cost_sum += it_base
            if patch and m > Decimal("0"):
                if patch.id not in p_cache:
                    p_cache[patch.id] = resolve_patch_expense_metrics(patch, alloc_map)
                exp_unit = p_cache[patch.id]["clean_expense_unit_cost_per_meter"]
                exp_cost_sum += (exp_unit * m).quantize(Decimal("0.000001"))

        base_cost_q = base_cost_sum.quantize(Decimal("0.01"))
        exp_cost_q = exp_cost_sum.quantize(Decimal("0.01"))
        tot_cost_q = (base_cost_sum + exp_cost_sum).quantize(Decimal("0.01"))

        avg_base_pm = (
            (base_cost_sum / total_meters).quantize(Decimal("0.000001"))
            if total_meters > Decimal("0")
            else Decimal("0.000000")
        )
        avg_tot_pm = (
            ((base_cost_sum + exp_cost_sum) / total_meters).quantize(Decimal("0.000001"))
            if total_meters > Decimal("0")
            else Decimal("0.000000")
        )

        has_sale = sell_total > Decimal("0")
        gross_profit = (sell_total - base_cost_sum).quantize(Decimal("0.01")) if has_sale else None
        net_profit = (sell_total - (base_cost_sum + exp_cost_sum)).quantize(Decimal("0.01")) if has_sale else None
        gross_margin = (
            ((gross_profit / sell_total) * Decimal("100")).quantize(Decimal("0.01"))
            if has_sale and gross_profit is not None
            else None
        )
        net_margin = (
            ((net_profit / sell_total) * Decimal("100")).quantize(Decimal("0.01"))
            if has_sale and net_profit is not None
            else None
        )

        metrics = {
            "total_production_cost": base_cost_q,
            "avg_base_pm": avg_base_pm,
            "total_expense_cost": exp_cost_q,
            "total_cost_with_expense": tot_cost_q,
            "avg_tot_pm": avg_tot_pm,
            "gross_profit": gross_profit,
            "net_profit": net_profit,
            "gross_margin": gross_margin,
            "net_margin": net_margin,
        }
        cache[obj.id] = metrics
        return metrics

    def get_totalProductionCost(self, obj):
        return str(self._get_cost_and_profit_metrics(obj)["total_production_cost"])

    def get_total_production_cost(self, obj):
        return self.get_totalProductionCost(obj)

    def get_avgProductionCostPerMeter(self, obj):
        return str(self._get_cost_and_profit_metrics(obj)["avg_base_pm"])

    def get_totalExpenseCost(self, obj):
        return str(self._get_cost_and_profit_metrics(obj)["total_expense_cost"])

    def get_total_expense_cost(self, obj):
        return self.get_totalExpenseCost(obj)

    def get_totalCostWithExpense(self, obj):
        return str(self._get_cost_and_profit_metrics(obj)["total_cost_with_expense"])

    def get_total_cost_with_expense(self, obj):
        return self.get_totalCostWithExpense(obj)

    def get_avgTotalCostPerMeterWithExpense(self, obj):
        return str(self._get_cost_and_profit_metrics(obj)["avg_tot_pm"])

    def get_grossProfit(self, obj):
        val = self._get_cost_and_profit_metrics(obj)["gross_profit"]
        return str(val) if val is not None else None

    def get_gross_profit(self, obj):
        return self.get_grossProfit(obj)

    def get_netProfit(self, obj):
        val = self._get_cost_and_profit_metrics(obj)["net_profit"]
        return str(val) if val is not None else None

    def get_net_profit(self, obj):
        return self.get_netProfit(obj)

    def get_profitMarginPercent(self, obj):
        val = self._get_cost_and_profit_metrics(obj)["gross_margin"]
        return str(val) if val is not None else None

    def get_netProfitMarginPercent(self, obj):
        val = self._get_cost_and_profit_metrics(obj)["net_margin"]
        return str(val) if val is not None else None

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        mapping = {
            "cloth_name": "clothNameId",
            "cloth_name_id": "clothNameId",
            "clothName": "clothNameId",
            "customer_id": "customerId",
            "outgoing_date": "outgoingDate",
            "rate_per_meter": "ratePerMeter",
            "payment_type": "paymentType",
            "credit_days": "creditDays",
            "due_date": "dueDate",
            "payment_method": "paymentMethod",
            "bank_account": "bankAccountId",
            "bank_account_id": "bankAccountId",
            "reference_number": "referenceNumber",
            "vehicle_no": "vehicleNo",
            "patch_ids": "patchIds",
        }
        for src, dst in mapping.items():
            if src in data and dst not in data:
                data[dst] = data[src]

        if data.get("customerId") in ("", None):
            data.pop("customerId", None)
            data.pop("customer", None)
        if data.get("ratePerMeter") in ("", None):
            data["ratePerMeter"] = None
        if data.get("creditDays") in ("", None):
            data["creditDays"] = None
        if data.get("dueDate") in ("", None):
            data["dueDate"] = None
        if data.get("bankAccountId") in ("", None):
            data["bankAccountId"] = None

        return super().to_internal_value(data)

    def validate(self, attrs):
        cn = attrs.get("cloth_name")
        cn_id = attrs.get("cloth_name_id") or self.initial_data.get("clothNameId") or self.initial_data.get("cloth_name") or self.initial_data.get("cloth_name_id")
        if not cn and cn_id:
            try:
                attrs["cloth_name"] = ClothName.objects.get(id=cn_id)
            except (ClothName.DoesNotExist, TypeError, ValueError):
                raise serializers.ValidationError({"clothName": [f"Cloth quality #{cn_id} does not exist."]})
        elif not cn:
            raise serializers.ValidationError({"clothName": ["Quality is required."]})

        patch_ids = attrs.get("patchIds") or attrs.get("patch_ids") or self.initial_data.get("patchIds") or self.initial_data.get("patch_ids") or []
        if not patch_ids:
            raise serializers.ValidationError({"patchIds": ["Select at least one cloth patch (Than) to dispatch."]})
        attrs["_resolved_patch_ids"] = patch_ids
        return attrs

    def create(self, validated_data):
        user = self.context["request"].user if "request" in self.context and self.context["request"].user.is_authenticated else None
        cust_val = validated_data.get("customer") or validated_data.get("customer_id")
        return create_cloth_outgoing(
            cloth_name_or_id=validated_data["cloth_name"],
            patch_ids=validated_data["_resolved_patch_ids"],
            outgoing_date=validated_data["outgoing_date"],
            customer_or_id=cust_val,
            rate_per_meter=validated_data.get("rate_per_meter"),
            payment_type=validated_data.get("payment_type", "Cash"),
            credit_days=validated_data.get("credit_days"),
            due_date=validated_data.get("due_date"),
            payment_method=validated_data.get("paymentMethod", "Cash"),
            bank_account_or_id=validated_data.get("bankAccountId"),
            reference_number=validated_data.get("referenceNumber", ""),
            vehicle_no=validated_data.get("vehicle_no", ""),
            remarks=validated_data.get("remarks", ""),
            user=user,
            request=self.context.get("request"),
        )




