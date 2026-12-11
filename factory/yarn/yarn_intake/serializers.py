"""
Serializers for YarnIntake (with nested YarnOutcome) and YarnOutcome.

Read-only calculated fields (backend computes, frontend must not submit):
  YarnIntake:  total_cones, total_rate, net_weight_kg, net_weight_lb,
               outcome_bags, outcome_weight_kg, outcome_weight_lb,
               remaining_bags, remaining_weight_kg, remaining_weight_lb
  YarnOutcome: outcome_weight_kg, outcome_weight_lb
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from rest_framework import serializers

from factory.purchase.supplier.models import Supplier
from factory.yarn.yarn_name.models import YarnName
from factory.yarn.yarn_type.models import YarnType
from factory.yarn.yarn_count.models import YarnCount
from factory.yarn.yarn_buyer.models import YarnBuyer
from factory.yarn.sizing.models import Sizing
from factory.yarn.warping.models import Warping
from factory.yarn.yarn_stock.models import YarnStock, LB_PER_KG
from factory.yarn.yarn_stock.serializers import YarnStockMinSerializer
from factory.yarn.b_grade_yarn.models import BGradeYarn
from .models import YarnIntake, YarnOutcome, YarnOutcomeItem, YarnOutcomeBGradeItem


def resolve_yarn_outcome_rate_per_lb(yo):
    """Resolve the effective yarn rate per lb for a YarnOutcome record."""
    if not yo:
        return Decimal("0.0000")
    if hasattr(yo, "_cached_rate_per_lb"):
        return yo._cached_rate_per_lb
    total_price = Decimal(str(yo.total_price or 0))
    weight_lb = Decimal(str(yo.outcome_weight_lb or 0))
    if yo.outcome_type != "Sold" and total_price > Decimal("0") and weight_lb > Decimal("0"):
        res = (total_price / weight_lb).quantize(Decimal("0.0001"))
        yo._cached_rate_per_lb = res
        return res
    if yo.stock and yo.stock.price_per_lb and Decimal(str(yo.stock.price_per_lb)) > Decimal("0"):
        res = Decimal(str(yo.stock.price_per_lb)).quantize(Decimal("0.0001"))
        yo._cached_rate_per_lb = res
        return res
    first_item = None
    if hasattr(yo, "_prefetched_objects_cache") and "items" in yo._prefetched_objects_cache:
        items_list = yo._prefetched_objects_cache["items"]
        if items_list:
            first_item = items_list[0]
    elif hasattr(yo, "items"):
        first_item = yo.items.select_related("yarn_intake").first()
    if first_item and first_item.yarn_intake and first_item.yarn_intake.rate_per_lb:
        res = Decimal(str(first_item.yarn_intake.rate_per_lb)).quantize(Decimal("0.0001"))
        yo._cached_rate_per_lb = res
        return res
    pi = getattr(yo, "primary_intake", None)
    if pi and pi.rate_per_lb:
        res = Decimal(str(pi.rate_per_lb)).quantize(Decimal("0.0001"))
        yo._cached_rate_per_lb = res
        return res
    res = Decimal("0.0000")
    yo._cached_rate_per_lb = res
    return res


class YarnOutcomeBGradeItemSerializer(serializers.ModelSerializer):
    """
    Serializer for B-grade yarn batch items dispatched within a YarnOutcome.
    """
    bGradeYarn = serializers.PrimaryKeyRelatedField(
        source="b_grade_yarn",
        queryset=BGradeYarn.objects.all(),
        required=False,
    )
    bGradeYarnId = serializers.IntegerField(
        write_only=True,
        required=False,
    )
    cones = serializers.IntegerField(min_value=1)
    weightKg = serializers.DecimalField(
        source="weight_kg", max_digits=15, decimal_places=6, read_only=True
    )
    weightLb = serializers.DecimalField(
        source="weight_lb", max_digits=15, decimal_places=6, read_only=True
    )
    returnedCones = serializers.IntegerField(source="returned_cones", read_only=True)
    returned_cones = serializers.IntegerField(read_only=True)
    returnedWeightKg = serializers.DecimalField(
        source="returned_weight_kg", max_digits=15, decimal_places=6, read_only=True
    )
    returned_weight_kg = serializers.DecimalField(
        max_digits=15, decimal_places=6, read_only=True
    )
    returnedWeightLb = serializers.DecimalField(
        source="returned_weight_lb", max_digits=15, decimal_places=6, read_only=True
    )
    returned_weight_lb = serializers.DecimalField(
        max_digits=15, decimal_places=6, read_only=True
    )
    bGradeYarnDetail = serializers.SerializerMethodField()

    class Meta:
        model = YarnOutcomeBGradeItem
        fields = [
            "id",
            "bGradeYarn",
            "bGradeYarnId",
            "cones",
            "weightKg",
            "weightLb",
            "returnedCones",
            "returned_cones",
            "returnedWeightKg",
            "returned_weight_kg",
            "returnedWeightLb",
            "returned_weight_lb",
            "bGradeYarnDetail",
        ]
        read_only_fields = [
            "id",
            "weightKg",
            "weightLb",
            "returnedCones",
            "returned_cones",
            "returnedWeightKg",
            "returned_weight_kg",
            "returnedWeightLb",
            "returned_weight_lb",
            "bGradeYarnDetail",
        ]

    def get_bGradeYarnDetail(self, obj):
        if obj.b_grade_yarn:
            return {
                "id": obj.b_grade_yarn.id,
                "lotNumber": obj.b_grade_yarn.lot_number,
                "productionType": obj.b_grade_yarn.production_type,
                "remainingCones": obj.b_grade_yarn.cones,
                "remainingWeightKg": str(obj.b_grade_yarn.weight_kg),
            }
        return None

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        if "b_grade_yarn" in data and "bGradeYarn" not in data:
            data["bGradeYarn"] = data["b_grade_yarn"]
        if "b_grade_yarn_id" in data and "bGradeYarnId" not in data:
            data["bGradeYarnId"] = data["b_grade_yarn_id"]
        return super().to_internal_value(data)



# ── Supplier mini-repr ─────────────────────────────────────────────────────

class SupplierMinSerializer(serializers.ModelSerializer):
    supplierCode = serializers.CharField(source="supplier_code", read_only=True)
    supplierName = serializers.CharField(source="supplier_name", read_only=True)

    class Meta:
        model = Supplier
        fields = ["id", "supplierCode", "supplierName"]


# ── YarnBuyer mini-repr ────────────────────────────────────────────────────

class YarnBuyerMinSerializer(serializers.ModelSerializer):
    buyerName = serializers.CharField(source="buyer_name", read_only=True)

    class Meta:
        model = YarnBuyer
        fields = ["id", "buyerName"]


# ── Sizing mini-repr ───────────────────────────────────────────────────────

class SizingMinSerializer(serializers.ModelSerializer):
    sizingName = serializers.CharField(source="sizing_name", read_only=True)
    contactPerson = serializers.CharField(source="contact_person", read_only=True)

    class Meta:
        model = Sizing
        fields = ["id", "sizingName", "contactPerson"]


# ── YarnOutcomeItem ────────────────────────────────────────────────────────

class YarnOutcomeItemSerializer(serializers.ModelSerializer):
    """
    Serializer for individual yarn intake batch items within a YarnOutcome dispatch.
    """
    yarnIntake = serializers.PrimaryKeyRelatedField(
        source="yarn_intake",
        queryset=YarnIntake.objects.all(),
        required=False,
    )
    yarnIntakeId = serializers.IntegerField(
        write_only=True,
        required=False,
    )
    bags = serializers.IntegerField(min_value=0, default=0)
    cones = serializers.IntegerField(min_value=0, default=0, required=False)
    conesPerBag = serializers.IntegerField(
        source="cones_per_bag", required=False, default=0
    )
    weightPerBagKg = serializers.DecimalField(
        source="weight_per_bag_kg",
        max_digits=12,
        decimal_places=6,
        required=False,
    )
    weightKg = serializers.DecimalField(
        source="weight_kg", max_digits=15, decimal_places=6, read_only=True
    )
    weightLb = serializers.DecimalField(
        source="weight_lb", max_digits=15, decimal_places=6, read_only=True
    )
    yarnIntakeDetail = serializers.SerializerMethodField()

    class Meta:
        model = YarnOutcomeItem
        fields = [
            "id",
            "yarnIntake",
            "yarnIntakeId",
            "bags",
            "cones",
            "conesPerBag",
            "weightPerBagKg",
            "weightKg",
            "weightLb",
            "yarnIntakeDetail",
        ]
        read_only_fields = ["id", "weightKg", "weightLb", "yarnIntakeDetail"]

    def get_yarnIntakeDetail(self, obj):
        if obj.yarn_intake:
            return {
                "id": obj.yarn_intake.id,
                "setNo": obj.yarn_intake.set_no,
                "supplierName": obj.yarn_intake.supplier.supplier_name if obj.yarn_intake.supplier else "",
                "remainingBags": obj.yarn_intake.remaining_bags,
                "remainingCones": obj.yarn_intake.remaining_cones,
                "weightPerBagKg": str(obj.yarn_intake.weight_per_bag_kg),
            }
        return None

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, "copy") else dict(data)
        if "yarn_intake" in data and "yarnIntake" not in data:
            data["yarnIntake"] = data["yarn_intake"]
        if "yarn_intake_id" in data and "yarnIntakeId" not in data:
            data["yarnIntakeId"] = data["yarn_intake_id"]
        if "outcome_bags" in data and "bags" not in data:
            data["bags"] = data["outcome_bags"]
        if "outcomeBags" in data and "bags" not in data:
            data["bags"] = data["outcomeBags"]
        if "outcome_cones" in data and "cones" not in data:
            data["cones"] = data["outcome_cones"]
        if "outcomeCones" in data and "cones" not in data:
            data["cones"] = data["outcomeCones"]
        if "loose_cones" in data and "cones" not in data:
            data["cones"] = data["loose_cones"]
        if "looseCones" in data and "cones" not in data:
            data["cones"] = data["looseCones"]
        if "cones_per_bag" in data and "conesPerBag" not in data:
            data["conesPerBag"] = data["cones_per_bag"]
        if "outcome_cones_per_bag" in data and "conesPerBag" not in data:
            data["conesPerBag"] = data["outcome_cones_per_bag"]
        if "outcomeConesPerBag" in data and "conesPerBag" not in data:
            data["conesPerBag"] = data["outcomeConesPerBag"]
        if "weight_per_bag_kg" in data and "weightPerBagKg" not in data:
            data["weightPerBagKg"] = data["weight_per_bag_kg"]
        if "outcome_weight_per_bag_kg" in data and "weightPerBagKg" not in data:
            data["weightPerBagKg"] = data["outcome_weight_per_bag_kg"]
        if "outcomeWeightPerBagKg" in data and "weightPerBagKg" not in data:
            data["weightPerBagKg"] = data["outcomeWeightPerBagKg"]
        return super().to_internal_value(data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        ret["yarn_intake"] = instance.yarn_intake_id
        ret["yarn_intake_id"] = instance.yarn_intake_id
        ret["outcome_bags"] = instance.bags
        ret["outcomeBags"] = instance.bags
        ret["cones"] = instance.cones
        ret["outcome_cones"] = instance.cones
        ret["outcomeCones"] = instance.cones
        ret["weight_per_bag_kg"] = str(instance.weight_per_bag_kg)
        ret["weight_kg"] = str(instance.weight_kg)
        ret["weight_lb"] = str(instance.weight_lb)
        return ret


# ── YarnOutcome ────────────────────────────────────────────────────────────

class YarnOutcomeSerializer(serializers.ModelSerializer):
    """
    Writable serializer for YarnOutcome CRUD.

    Dispatches yarn from one or more YarnIntake batches.
    Dispatching directly from stock pool without specifying intake batches is disallowed.

    Frontend provides:
        intakes (list of {yarn_intake, bags, ...}), OR single yarn_intake / yarnIntake
        outcome_type, yarn_buyer (id|null), total_price, outcome_date, notes

    Backend calculates:
        outcome_bags, outcome_weight_kg, outcome_weight_lb, outcome_weight_per_bag_kg,
        stock (resolved from contributing intakes)
    """

    # ── Writable FKs ──────────────────────────────────────────────────────
    stock = serializers.PrimaryKeyRelatedField(
        queryset=YarnStock.objects.all(),
        required=False,
        allow_null=True
    )
    stockId = serializers.IntegerField(
        write_only=True,
        required=False,
        allow_null=True
    )
    yarnIntake = serializers.PrimaryKeyRelatedField(
        queryset=YarnIntake.objects.all(),
        required=False,
        allow_null=True,
        write_only=True
    )
    yarnIntakeId = serializers.IntegerField(
        write_only=True,
        required=False,
        allow_null=True
    )
    yarnBuyer = serializers.PrimaryKeyRelatedField(
        source="yarn_buyer",
        queryset=YarnBuyer.objects.all(),
        required=False,
        allow_null=True
    )
    sizing = serializers.PrimaryKeyRelatedField(
        queryset=Sizing.objects.all(),
        required=False,
        allow_null=True
    )
    warping = serializers.PrimaryKeyRelatedField(
        queryset=Warping.objects.all(),
        required=False,
        allow_null=True
    )

    # ── Writable input fields ─────────────────────────────────────────────
    outcomeType = serializers.ChoiceField(
        source="outcome_type",
        choices=YarnOutcome.OutcomeTypeChoices.choices,
        required=False
    )
    outcomeBags = serializers.IntegerField(source="outcome_bags", min_value=0, required=False)
    outcomeCones = serializers.IntegerField(source="outcome_cones", min_value=0, required=False, default=0)
    outcome_cones = serializers.IntegerField(min_value=0, required=False, default=0)
    outcomeConesPerBag = serializers.IntegerField(
        source="outcome_cones_per_bag", required=False, default=0
    )
    outcomeWeightPerBagKg = serializers.DecimalField(
        source="outcome_weight_per_bag_kg",
        max_digits=12, decimal_places=6,
        required=False
    )
    totalPrice = serializers.DecimalField(
        source="total_price",
        max_digits=15, decimal_places=6,
        required=False, default=0
    )
    ratePerLb = serializers.SerializerMethodField()
    rate_per_lb = serializers.SerializerMethodField()
    ratePerKg = serializers.DecimalField(
        max_digits=15, decimal_places=6, required=False, allow_null=True
    )
    outcomeDate = serializers.DateField(source="outcome_date")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    receipt = serializers.FileField(required=False, allow_null=True)

    # ── Multi-intake breakdown ────────────────────────────────────────────
    intakes = YarnOutcomeItemSerializer(source="items", many=True, read_only=True)
    items = YarnOutcomeItemSerializer(many=True, read_only=True)
    intakeSetNumbers = serializers.SerializerMethodField()
    intakeSetNoDisplay = serializers.SerializerMethodField()

    yarnName = serializers.SerializerMethodField()
    yarnType = serializers.SerializerMethodField()
    yarnCount = serializers.SerializerMethodField()
    yarnIntakeDetail = serializers.SerializerMethodField()

    # ── Beam Assignment inputs (optional at creation) ─────────────────────
    beamIds = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True
    )
    beamId = serializers.IntegerField(
        required=False, allow_null=True, write_only=True
    )
    beam = serializers.IntegerField(
        required=False, allow_null=True, write_only=True
    )

    # ── Merged Sizing Mill Stock inputs & outputs ─────────────────────────
    mergedSizingBags = serializers.IntegerField(
        source="merged_sizing_bags", required=False, default=0
    )
    merged_sizing_bags = serializers.IntegerField(required=False, default=0)
    mergedSizingCones = serializers.IntegerField(
        source="merged_sizing_cones", required=False, default=0
    )
    merged_sizing_cones = serializers.IntegerField(required=False, default=0)
    mergedBGradeCones = serializers.IntegerField(
        source="merged_b_grade_cones", required=False, default=0
    )
    merged_b_grade_cones = serializers.IntegerField(required=False, default=0)
    totalSetBags = serializers.IntegerField(source="total_set_bags", read_only=True)
    total_set_bags = serializers.IntegerField(read_only=True)
    totalSetCones = serializers.IntegerField(source="total_set_cones", read_only=True)
    total_set_cones = serializers.IntegerField(read_only=True)
    mergedFromSets = serializers.SerializerMethodField()
    mergedFromSizingOutcomeIds = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True
    )
    merged_from_sizing_outcome_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True
    )

    # ── B-Grade Cones inputs & outputs ────────────────────────────────────
    bGradeCones = serializers.IntegerField(source="b_grade_cones", read_only=True)
    b_grade_cones = serializers.IntegerField(read_only=True)
    bGradeWeightKg = serializers.DecimalField(
        source="b_grade_weight_kg", max_digits=15, decimal_places=6, read_only=True
    )
    b_grade_weight_kg = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    bGradeWeightLb = serializers.DecimalField(
        source="b_grade_weight_lb", max_digits=15, decimal_places=6, read_only=True
    )
    b_grade_weight_lb = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    bGradeItems = YarnOutcomeBGradeItemSerializer(source="b_grade_items", many=True, read_only=True)
    b_grade_items = YarnOutcomeBGradeItemSerializer(many=True, read_only=True)

    # ── Read-only calculated ──────────────────────────────────────────────
    outcomeWeightKg = serializers.DecimalField(
        source="outcome_weight_kg", max_digits=15, decimal_places=6, read_only=True
    )
    outcomeWeightLb = serializers.DecimalField(
        source="outcome_weight_lb", max_digits=15, decimal_places=6, read_only=True
    )
    beamAssignments = serializers.SerializerMethodField()
    totalBeams = serializers.IntegerField(source="total_beams", read_only=True)
    status = serializers.SerializerMethodField()
    sizingOutcome = serializers.SerializerMethodField()
    isReceived = serializers.SerializerMethodField()
    isPartiallyReceived = serializers.SerializerMethodField()

    # ── Audit ─────────────────────────────────────────────────────────────
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    # ── Nested display ────────────────────────────────────────────────────
    stockDetail = serializers.SerializerMethodField()
    yarnBuyerDetail = serializers.SerializerMethodField()
    sizingDetail = serializers.SerializerMethodField()
    warpingDetail = serializers.SerializerMethodField()

    class Meta:
        model = YarnOutcome
        fields = [
            "id",
            "stock",
            "stockId",
            "stockDetail",
            "yarnIntake",
            "yarnIntakeId",
            "yarnIntakeDetail",
            "intakes",
            "items",
            "intakeSetNumbers",
            "intakeSetNoDisplay",
            "yarnName",
            "yarnType",
            "yarnCount",
            "outcomeType",
            "outcomeBags",
            "outcomeCones",
            "outcome_cones",
            "outcomeConesPerBag",
            "outcomeWeightPerBagKg",
            "outcomeWeightKg",
            "outcomeWeightLb",
            "mergedSizingBags",
            "merged_sizing_bags",
            "mergedSizingCones",
            "merged_sizing_cones",
            "mergedBGradeCones",
            "merged_b_grade_cones",
            "totalSetBags",
            "total_set_bags",
            "totalSetCones",
            "total_set_cones",
            "mergedFromSets",
            "mergedFromSizingOutcomeIds",
            "merged_from_sizing_outcome_ids",
            "bGradeCones",
            "b_grade_cones",
            "bGradeWeightKg",
            "b_grade_weight_kg",
            "bGradeWeightLb",
            "b_grade_weight_lb",
            "bGradeItems",
            "b_grade_items",
            "yarnBuyer",
            "yarnBuyerDetail",
            "sizing",
            "sizingDetail",
            "warping",
            "warpingDetail",
            "totalPrice",
            "ratePerLb",
            "rate_per_lb",
            "ratePerKg",
            "status",
            "sizingOutcome",
            "isReceived",
            "isPartiallyReceived",
            "outcomeDate",
            "notes",
            "receipt",
            "beamIds",
            "beamId",
            "beam",
            "beamAssignments",
            "totalBeams",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]
        read_only_fields = [
            "id", "outcomeWeightKg", "outcomeWeightLb",
            "totalSetBags", "total_set_bags", "totalSetCones", "total_set_cones", "mergedFromSets",
            "intakes", "items", "intakeSetNumbers", "intakeSetNoDisplay",
            "bGradeCones", "b_grade_cones", "bGradeWeightKg", "b_grade_weight_kg",
            "bGradeWeightLb", "b_grade_weight_lb", "bGradeItems", "b_grade_items",
            "yarnName", "yarnType", "yarnCount", "yarnIntakeDetail",
            "beamAssignments", "totalBeams", "status", "sizingOutcome", "isReceived", "isPartiallyReceived",
            "createdAt", "updatedAt", "createdBy", "updatedBy",
            "stockDetail", "yarnBuyerDetail", "sizingDetail", "warpingDetail",
        ]

    def get_mergedFromSets(self, obj):
        if hasattr(obj, "merged_from_sizing_outcomes"):
            return [
                {
                    "id": s.id,
                    "setNo": s.set_no or f"SET-{s.id}",
                    "bags": s.total_bags_on_sizing,
                    "remainingBags": s.remaining_bags_on_sizing_stock,
                    "remainingCones": s.remaining_cones_on_sizing_stock,
                    "remainingBGradeCones": s.remaining_b_grade_cones,
                }
                for s in obj.merged_from_sizing_outcomes.all()
            ]
        return []

    def get_stockDetail(self, obj):
        if obj.stock:
            return YarnStockMinSerializer(obj.stock).data
        return None

    def get_beamAssignments(self, obj):
        if hasattr(obj, "beam_assignments"):
            from factory.yarn.sizing.serializers import SizingBeamAssignmentSerializer
            return SizingBeamAssignmentSerializer(
                obj.beam_assignments.all(), many=True, context=self.context
            ).data
        return []

    def get_status(self, obj):
        if hasattr(obj, "_cached_status"):
            return obj._cached_status
        profile = getattr(obj, "processing_profile", None)
        if profile:
            has_so = False
            if hasattr(obj, "_prefetched_objects_cache") and "sizing_outcomes" in obj._prefetched_objects_cache:
                has_so = len(obj._prefetched_objects_cache["sizing_outcomes"]) > 0
            elif hasattr(obj, "sizing_outcomes"):
                has_so = obj.sizing_outcomes.exists()
            if has_so:
                from factory.yarn.sizing.services import sync_yarn_outcome_status
                res = sync_yarn_outcome_status(obj)
                obj._cached_status = res
                return res
            res = getattr(obj, "status", None) or profile.in_progress_status
            obj._cached_status = res
            return res
        res = getattr(obj, "status", None) or "Dispatched"
        obj._cached_status = res
        return res

    def get_ratePerLb(self, obj):
        return str(resolve_yarn_outcome_rate_per_lb(obj))

    def get_rate_per_lb(self, obj):
        return self.get_ratePerLb(obj)

    def get_isReceived(self, obj):
        return self.get_status(obj) == YarnOutcome.StatusChoices.RECEIVED

    def get_isPartiallyReceived(self, obj):
        return self.get_status(obj) == YarnOutcome.StatusChoices.PARTIALLY_RECEIVED

    def get_sizingOutcome(self, obj):
        if hasattr(obj, "_cached_sizing_outcome_dict"):
            return obj._cached_sizing_outcome_dict
        so = None
        if hasattr(obj, "_prefetched_objects_cache") and "sizing_outcomes" in obj._prefetched_objects_cache:
            so_list = obj._prefetched_objects_cache["sizing_outcomes"]
            if so_list:
                so = sorted(so_list, key=lambda x: x.id, reverse=True)[0]
        elif hasattr(obj, "sizing_outcomes"):
            so = obj.sizing_outcomes.order_by("-id").first()
        if so:
            from factory.yarn.sizing.services import calculate_sizing_outcome_return_metrics
            metrics = calculate_sizing_outcome_return_metrics(so, obj)
            ret_price = metrics["merged_return_price"]
            res = {
                "id": so.id,
                "setNo": so.set_no,
                "setBill": so.set_bill,
                "ratePerKg": str(so.rate_per_kg) if so.rate_per_kg is not None else None,
                "totalRate": str(so.total_rate) if so.total_rate is not None else None,
                "netWeightKg": str(so.net_weight_kg) if so.net_weight_kg is not None else None,
                "returnBags": str(so.return_bags) if so.return_bags is not None else "0.000000",
                "return_bags": str(so.return_bags) if so.return_bags is not None else "0.000000",
                "returnCones": str(so.return_cones) if so.return_cones is not None else "0.000000",
                "return_cones": str(so.return_cones) if so.return_cones is not None else "0.000000",
                "oneEmptyConeWeight": str(so.one_empty_cone_weight) if so.one_empty_cone_weight is not None else "0.000000",
                "returnConesWeightWithYarn": str(so.return_cones_weight_with_yarn) if so.return_cones_weight_with_yarn is not None else "0.000000",
                "returnConesWeightWithoutYarn": str(metrics["return_cones_weight_without_yarn"]),
                "returnedConesYarnWeightKg": str(metrics["cones_weight_kg"]),
                "returnedConesYarnWeightLb": str(metrics["cones_weight_lb"]),
                "bagsReturnPrice": str(metrics["bags_return_price"]),
                "conesReturnPrice": str(metrics["cones_return_price"]),
                "returnPrice": str(ret_price),
                "return_price": str(ret_price),
                "outcomeDate": so.outcome_date,
                "amountPaid": str(so.amount_paid) if so.amount_paid is not None else "0.000000",
                "amountDue": str(so.amount_due) if so.amount_due is not None else "0.000000",
                "paymentStatus": so.payment_status or "Unpaid",
            }
            obj._cached_sizing_outcome_dict = res
            return res
        obj._cached_sizing_outcome_dict = None
        return None

    def get_intakeSetNumbers(self, obj):
        items_list = []
        if hasattr(obj, "_prefetched_objects_cache") and "items" in obj._prefetched_objects_cache:
            items_list = obj._prefetched_objects_cache["items"]
        elif hasattr(obj, "items"):
            items_list = obj.items.all()
        set_nos = [item.yarn_intake.set_no for item in items_list if item.yarn_intake and item.yarn_intake.set_no]
        if not set_nos and obj.primary_intake and obj.primary_intake.set_no:
            set_nos = [obj.primary_intake.set_no]
        return list(dict.fromkeys(set_nos))

    def get_intakeSetNoDisplay(self, obj):
        nums = self.get_intakeSetNumbers(obj)
        return ", ".join(nums) if nums else ""

    def get_yarnName(self, obj):
        pi = obj.primary_intake
        stock = obj.stock or (pi.stock if pi else None)
        return stock.yarn_name.name if stock and stock.yarn_name else ""

    def get_yarnType(self, obj):
        pi = obj.primary_intake
        stock = obj.stock or (pi.stock if pi else None)
        return stock.yarn_type.name if stock and stock.yarn_type else ""

    def get_yarnCount(self, obj):
        pi = obj.primary_intake
        stock = obj.stock or (pi.stock if pi else None)
        return stock.yarn_count.name if stock and stock.yarn_count else ""

    def get_yarnIntakeDetail(self, obj):
        pi = obj.primary_intake
        if pi:
            return {
                "id": pi.id,
                "setNo": pi.set_no,
                "remainingBags": pi.remaining_bags,
                "weightPerBagKg": str(pi.weight_per_bag_kg),
            }
        return None

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        primary_intake = instance.primary_intake
        if instance.stock:
            ret["stock"] = instance.stock_id
            ret["stockId"] = instance.stock_id
            if instance.stock.yarn_name:
                ret["yarnName"] = instance.stock.yarn_name.name
            if instance.stock.yarn_type:
                ret["yarnType"] = instance.stock.yarn_type.name
            if instance.stock.yarn_count:
                ret["yarnCount"] = instance.stock.yarn_count.name
        elif primary_intake and primary_intake.stock:
            stock = primary_intake.stock
            ret["stock"] = stock.id
            ret["stockId"] = stock.id
            if stock.yarn_name:
                ret["yarnName"] = stock.yarn_name.name
            if stock.yarn_type:
                ret["yarnType"] = stock.yarn_type.name
            if stock.yarn_count:
                ret["yarnCount"] = stock.yarn_count.name

        if primary_intake:
            ret["yarnIntake"] = primary_intake.id
            ret["yarnIntakeId"] = primary_intake.id
            ret["yarnIntakeDetail"] = {
                "id": primary_intake.id,
                "setNo": primary_intake.set_no,
                "remainingBags": primary_intake.remaining_bags,
                "weightPerBagKg": str(primary_intake.weight_per_bag_kg),
            }

        items_qs = instance.items.all().select_related("yarn_intake", "yarn_intake__supplier")
        items_data = YarnOutcomeItemSerializer(items_qs, many=True, context=self.context).data
        ret["intakes"] = items_data
        ret["items"] = items_data

        set_nos = [item.yarn_intake.set_no for item in items_qs if item.yarn_intake and item.yarn_intake.set_no]
        if not set_nos and primary_intake and primary_intake.set_no:
            set_nos = [primary_intake.set_no]
        ret["intakeSetNumbers"] = list(dict.fromkeys(set_nos))
        ret["intakeSetNoDisplay"] = ", ".join(list(dict.fromkeys(set_nos))) if set_nos else ""

        bg_items_qs = instance.b_grade_items.all().select_related("b_grade_yarn")
        bg_items_data = YarnOutcomeBGradeItemSerializer(bg_items_qs, many=True, context=self.context).data
        ret["bGradeItems"] = bg_items_data
        ret["b_grade_items"] = bg_items_data
        ret["bGradeCones"] = instance.b_grade_cones or 0
        ret["b_grade_cones"] = instance.b_grade_cones or 0
        ret["bGradeWeightKg"] = str(instance.b_grade_weight_kg) if instance.b_grade_weight_kg is not None else "0.000000"
        ret["b_grade_weight_kg"] = str(instance.b_grade_weight_kg) if instance.b_grade_weight_kg is not None else "0.000000"
        ret["bGradeWeightLb"] = str(instance.b_grade_weight_lb) if instance.b_grade_weight_lb is not None else "0.000000"
        ret["b_grade_weight_lb"] = str(instance.b_grade_weight_lb) if instance.b_grade_weight_lb is not None else "0.000000"

        if hasattr(instance, "sizing_outcomes") and instance.sizing_outcomes.exists():
            so = instance.sizing_outcomes.order_by("-id").first()
            if so:
                if so.rate_per_kg is not None and so.rate_per_kg > 0:
                    ret["ratePerKg"] = str(so.rate_per_kg)
                if so.total_rate is not None and so.total_rate > 0:
                    ret["totalPrice"] = str(so.total_rate)
                    ret["totalRate"] = str(so.total_rate)
                ret["amountPaid"] = str(so.amount_paid) if so.amount_paid is not None else "0.000000"
                ret["amountDue"] = str(so.amount_due) if so.amount_due is not None else "0.000000"
                ret["paymentStatus"] = so.payment_status or "Unpaid"

        ret["mergedSizingBags"] = instance.merged_sizing_bags or 0
        ret["merged_sizing_bags"] = instance.merged_sizing_bags or 0
        ret["mergedSizingCones"] = instance.merged_sizing_cones or 0
        ret["merged_sizing_cones"] = instance.merged_sizing_cones or 0
        ret["mergedBGradeCones"] = instance.merged_b_grade_cones or 0
        ret["merged_b_grade_cones"] = instance.merged_b_grade_cones or 0
        ret["totalSetBags"] = instance.total_set_bags
        ret["total_set_bags"] = instance.total_set_bags
        ret["totalSetCones"] = instance.total_set_cones
        ret["total_set_cones"] = instance.total_set_cones
        ret["yarnPrice"] = str(instance.total_price) if instance.total_price is not None else "0.000000"
        ret["yarnTotalPrice"] = str(instance.total_price) if instance.total_price is not None else "0.000000"
        if instance.sizing:
            ret["sizing"] = instance.sizing_id
            ret["sizingId"] = instance.sizing_id
            ret["sizingName"] = instance.sizing.sizing_name
            ret["sizingUnit"] = instance.sizing.sizing_name
        if instance.warping:
            ret["warping"] = instance.warping_id
            ret["warpingId"] = instance.warping_id
            ret["warpingName"] = instance.warping.warping_name
            ret["warpingUnit"] = instance.warping.warping_name

        ret["mergedFromSets"] = self.get_mergedFromSets(instance)
        ret["merged_from_sets"] = ret["mergedFromSets"]

        return ret

    def get_createdBy(self, obj):
        if obj.created_by:
            return {"id": obj.created_by.id, "username": obj.created_by.username}
        return None

    def get_updatedBy(self, obj):
        if obj.updated_by:
            return {"id": obj.updated_by.id, "username": obj.updated_by.username}
        return None

    def get_yarnBuyerDetail(self, obj):
        if obj.yarn_buyer:
            return YarnBuyerMinSerializer(obj.yarn_buyer).data
        return None

    def get_sizingDetail(self, obj):
        if obj.sizing:
            return SizingMinSerializer(obj.sizing).data
        return None

    def get_warpingDetail(self, obj):
        if obj.warping:
            from factory.yarn.warping.serializers import WarpingMinSerializer
            return WarpingMinSerializer(obj.warping).data
        return None

    # ── Validation ────────────────────────────────────────────────────────

    def to_internal_value(self, data):
        import json as _json
        if hasattr(data, "getlist"):
            plain = {}
            for k in data.keys():
                vals = data.getlist(k)
                plain[k] = vals[-1] if len(vals) == 1 else vals
            data = plain
        else:
            data = data.copy() if hasattr(data, "copy") else dict(data)
        for json_key in (
            "intakes",
            "items",
            "bGradeItems",
            "b_grade_items",
            "beamIds",
            "beam_ids",
            "mergedFromSizingOutcomeIds",
            "merged_from_sizing_outcome_ids",
        ):
            if json_key in data and isinstance(data[json_key], str):
                raw_str = data[json_key].strip()
                if raw_str:
                    try:
                        data[json_key] = _json.loads(raw_str)
                    except (ValueError, TypeError):
                        pass
                else:
                    data.pop(json_key, None)
        # Keep parsed JSON available on initial_data for validate()
        if hasattr(self, "initial_data") and isinstance(self.initial_data, dict):
            self._parsed_multipart_data = data
        return super().to_internal_value(data)

    def validate(self, attrs):
        raw_input = getattr(self, "_parsed_multipart_data", None) or self.initial_data
        # ── Parse B-grade items if provided ─────────────────────────────────
        raw_bg_items = (
            raw_input.get("bGradeItems")
            or raw_input.get("b_grade_items")
            or raw_input.get("bGradeBatches")
            or raw_input.get("b_grade_batches")
        )
        parsed_bg_items = []
        if raw_bg_items is not None:
            if not isinstance(raw_bg_items, (list, tuple)):
                raw_bg_items = [raw_bg_items]
            for idx, item in enumerate(raw_bg_items):
                if not isinstance(item, dict):
                    continue
                raw_bg_id = (
                    item.get("bGradeYarn")
                    or item.get("b_grade_yarn")
                    or item.get("bGradeYarnId")
                    or item.get("b_grade_yarn_id")
                    or item.get("id")
                )
                if not raw_bg_id:
                    continue
                try:
                    bg_obj = BGradeYarn.objects.get(pk=raw_bg_id) if not isinstance(raw_bg_id, BGradeYarn) else raw_bg_id
                except (BGradeYarn.DoesNotExist, ValueError):
                    raise serializers.ValidationError({
                        "bGradeItems": [f"Invalid B-grade yarn ID '{raw_bg_id}' at position {idx}."]
                    })
                raw_cones = item.get("cones") or item.get("bGradeCones") or item.get("b_grade_cones")
                try:
                    cones_val = int(raw_cones)
                    if cones_val <= 0:
                        raise ValueError()
                except (ValueError, TypeError):
                    raise serializers.ValidationError({
                        "bGradeItems": [f"Cones must be a positive integer for B-grade batch #{bg_obj.id}."]
                    })

                avail_cones = bg_obj.cones
                if self.instance:
                    prev_bg_cones = self.instance.b_grade_items.filter(b_grade_yarn=bg_obj).aggregate(s=Sum("cones"))["s"] or 0
                    avail_cones += prev_bg_cones

                if cones_val > avail_cones:
                    raise serializers.ValidationError({
                        "bGradeItems": [
                            f"Requested {cones_val} cones exceeds available {avail_cones} cones in B-grade batch #{bg_obj.id}."
                        ]
                    })

                if bg_obj.cones > 0 and bg_obj.weight_kg > 0:
                    avg_w = Decimal(str(bg_obj.weight_kg)) / Decimal(str(bg_obj.cones))
                    if cones_val == bg_obj.cones:
                        bg_kg = Decimal(str(bg_obj.weight_kg))
                    else:
                        bg_kg = (Decimal(str(cones_val)) * avg_w).quantize(Decimal("0.000001"))
                else:
                    bg_kg = Decimal("0.000000")
                bg_lb = (bg_kg * LB_PER_KG).quantize(Decimal("0.000001"))

                parsed_bg_items.append({
                    "b_grade": bg_obj,
                    "cones": cones_val,
                    "weight_kg": bg_kg,
                    "weight_lb": bg_lb,
                })

        # B-grade cones can only be dispatched for Warping and Weft outcomes
        effective_outcome_type = (
            attrs.get("outcome_type")
            or self.initial_data.get("outcomeType")
            or self.initial_data.get("outcome_type")
            or (self.instance.outcome_type if self.instance else None)
        )
        if parsed_bg_items and effective_outcome_type not in [
            YarnOutcome.OutcomeTypeChoices.WARPING,
            YarnOutcome.OutcomeTypeChoices.WEFT,
        ]:
            raise serializers.ValidationError({
                "bGradeItems": [
                    f"B-grade cones can only be dispatched for Warping and Weft outcomes, not for {effective_outcome_type or 'this outcome'}."
                ]
            })

        attrs["_parsed_bg_items"] = parsed_bg_items

        raw_items = (
            raw_input.get("intakes")
            or raw_input.get("items")
            or raw_input.get("yarn_intakes")
            or raw_input.get("yarnIntakes")
        )

        parsed_items = []
        if raw_items is not None:
            if not isinstance(raw_items, (list, tuple)) or len(raw_items) == 0:
                raise serializers.ValidationError({
                    "intakes": ["At least one intake item must be specified."]
                })

            for idx, item in enumerate(raw_items):
                if not isinstance(item, dict):
                    raise serializers.ValidationError({
                        "intakes": [f"Item at position {idx} must be an object."]
                    })
                raw_intake_id = (
                    item.get("yarnIntake")
                    or item.get("yarn_intake")
                    or item.get("yarnIntakeId")
                    or item.get("yarn_intake_id")
                    or item.get("intake")
                    or item.get("intakeId")
                    or item.get("intake_id")
                    or item.get("id")
                )
                if not raw_intake_id:
                    raise serializers.ValidationError({
                        "intakes": [f"Intake reference is required for item at position {idx}."]
                    })
                try:
                    intake_obj = YarnIntake.objects.get(pk=raw_intake_id) if not isinstance(raw_intake_id, YarnIntake) else raw_intake_id
                except (YarnIntake.DoesNotExist, ValueError):
                    raise serializers.ValidationError({
                        "intakes": [f"Invalid yarn intake ID '{raw_intake_id}' at position {idx}."]
                    })

                raw_bags = item.get("bags")
                if raw_bags is None:
                    raw_bags = item.get("outcomeBags")
                if raw_bags is None:
                    raw_bags = item.get("outcome_bags")
                if raw_bags is None:
                    raw_bags = item.get("quantity")
                raw_loose_cones = item.get("cones")
                if raw_loose_cones is None:
                    raw_loose_cones = item.get("outcomeCones")
                if raw_loose_cones is None:
                    raw_loose_cones = item.get("outcome_cones")
                if raw_loose_cones is None:
                    raw_loose_cones = item.get("looseCones")
                if raw_loose_cones is None:
                    raw_loose_cones = item.get("loose_cones")

                try:
                    bags_val = int(raw_bags) if raw_bags is not None and str(raw_bags).strip() != "" else 0
                    if bags_val < 0:
                        raise ValueError()
                except (ValueError, TypeError):
                    raise serializers.ValidationError({
                        "intakes": [f"Bags must be a non-negative integer for intake '{intake_obj.set_no or intake_obj.id}'."]
                    })

                try:
                    loose_cones_val = int(raw_loose_cones) if raw_loose_cones is not None and str(raw_loose_cones).strip() != "" else 0
                    if loose_cones_val < 0:
                        raise ValueError()
                except (ValueError, TypeError):
                    raise serializers.ValidationError({
                        "intakes": [f"Cones must be a non-negative integer for intake '{intake_obj.set_no or intake_obj.id}'."]
                    })

                if bags_val <= 0 and loose_cones_val <= 0:
                    raise serializers.ValidationError({
                        "intakes": [f"Specify at least 1 bag or 1 cone for intake '{intake_obj.set_no or intake_obj.id}'."]
                    })

                raw_cones = (
                    item.get("conesPerBag")
                    or item.get("cones_per_bag")
                    or item.get("outcomeConesPerBag")
                    or item.get("outcome_cones_per_bag")
                )
                cones_val = int(raw_cones) if raw_cones is not None and str(raw_cones).isdigit() else intake_obj.cones_per_bag

                raw_wpb = (
                    item.get("weightPerBagKg")
                    or item.get("weight_per_bag_kg")
                    or item.get("outcomeWeightPerBagKg")
                    or item.get("outcome_weight_per_bag_kg")
                )
                wpb_val = Decimal(str(raw_wpb)) if raw_wpb is not None and str(raw_wpb).strip() else intake_obj.weight_per_bag_kg

                parsed_items.append({
                    "intake": intake_obj,
                    "bags": bags_val,
                    "cones": loose_cones_val,
                    "cones_per_bag": cones_val,
                    "weight_per_bag_kg": wpb_val,
                })

        else:
            intake_val = attrs.get("yarnIntake") or attrs.get("yarn_intake")
            raw_intake = (
                self.initial_data.get("yarnIntakeId")
                or self.initial_data.get("yarn_intake_id")
                or self.initial_data.get("yarnIntake")
                or self.initial_data.get("yarn_intake")
            )
            if not intake_val and raw_intake:
                try:
                    intake_val = YarnIntake.objects.get(pk=raw_intake)
                except (YarnIntake.DoesNotExist, ValueError):
                    raise serializers.ValidationError({"yarnIntake": ["Invalid yarn intake ID."]})

            if intake_val:
                outcome_bags = attrs.get(
                    "outcome_bags",
                    self.initial_data.get("outcomeBags", self.initial_data.get("outcome_bags"))
                )
                if not outcome_bags:
                    raise serializers.ValidationError({"outcomeBags": ["Outcome bags must be greater than 0."]})
                try:
                    outcome_bags = int(outcome_bags)
                    if outcome_bags <= 0:
                        raise ValueError()
                except (ValueError, TypeError):
                    raise serializers.ValidationError({"outcomeBags": ["Outcome bags must be greater than 0."]})

                cones_val = attrs.get("outcome_cones_per_bag") or intake_val.cones_per_bag
                wpb_val = attrs.get("outcome_weight_per_bag_kg") or intake_val.weight_per_bag_kg

                parsed_items.append({
                    "intake": intake_val,
                    "bags": outcome_bags,
                    "cones": int(attrs.get("outcome_cones") or self.initial_data.get("outcomeCones") or self.initial_data.get("outcome_cones") or 0),
                    "cones_per_bag": cones_val,
                    "weight_per_bag_kg": wpb_val,
                })
            else:
                outcome_type_cand = (
                    attrs.get("outcome_type")
                    or self.initial_data.get("outcomeType")
                    or self.initial_data.get("outcome_type")
                    or (self.instance.outcome_type if self.instance else YarnOutcome.OutcomeTypeChoices.SIZING)
                )
                merged_bags_cand = int(
                    self.initial_data.get("mergedSizingBags")
                    or self.initial_data.get("merged_sizing_bags")
                    or 0
                )
                merged_bg_cand = int(
                    self.initial_data.get("mergedBGradeCones")
                    or self.initial_data.get("merged_b_grade_cones")
                    or 0
                )
                if not self.instance:
                    if (outcome_type_cand in (YarnOutcome.OutcomeTypeChoices.SIZING, YarnOutcome.OutcomeTypeChoices.WARPING) and (merged_bags_cand > 0 or merged_bg_cand > 0)) or len(parsed_bg_items) > 0:
                        parsed_items = []
                        attrs["outcome_bags"] = 0
                        attrs["outcome_weight_per_bag_kg"] = Decimal("0")
                        attrs["outcome_cones_per_bag"] = 24
                        attrs["_parsed_items"] = []
                        if not attrs.get("stock") and parsed_bg_items:
                            bg_sample = parsed_bg_items[0]["b_grade"]
                            matching_stock = YarnStock.objects.filter(
                                yarn_name=bg_sample.yarn_name,
                                yarn_type=bg_sample.yarn_type,
                                yarn_count=bg_sample.yarn_count,
                                production_type=bg_sample.production_type,
                            ).first()
                            if matching_stock:
                                attrs["stock"] = matching_stock
                    else:
                        raise serializers.ValidationError({
                            "yarnIntake": [
                                "Yarn dispatch must be from one or more yarn intake batches, or B-grade yarn cones must be allocated."
                            ]
                        })
                else:
                    parsed_items = None

        if parsed_items is not None:
            if parsed_items:
                from collections import defaultdict
                bags_per_intake = defaultdict(int)
                cones_per_intake = defaultdict(int)
                for item in parsed_items:
                    bags_per_intake[item["intake"].id] += item["bags"]
                    cones_per_intake[item["intake"].id] += item.get("cones", 0)

                first_intake = parsed_items[0]["intake"]
                first_stock = first_intake.stock

                for item in parsed_items:
                    intake = item["intake"]
                    if intake.stock_id != first_stock.id:
                        if (
                            intake.yarn_name_id != first_intake.yarn_name_id
                            or intake.yarn_type_id != first_intake.yarn_type_id
                            or intake.yarn_count_id != first_intake.yarn_count_id
                        ):
                            raise serializers.ValidationError({
                                "intakes": [
                                    f"All selected yarn intakes must share the same yarn name, type, and count. "
                                    f"Intake '{intake.set_no}' ({intake.yarn_name}) differs from '{first_intake.set_no}' ({first_intake.yarn_name})."
                                ]
                            })

                for intake_id in set(list(bags_per_intake.keys()) + list(cones_per_intake.keys())):
                    intake = YarnIntake.objects.get(pk=intake_id)
                    req_bags = bags_per_intake[intake_id]
                    req_loose_cones = cones_per_intake[intake_id]
                    cpb = intake.cones_per_bag or 0

                    if cpb > 0:
                        available_cones = intake.remaining_cones
                        if self.instance:
                            prev_agg = self.instance.items.filter(yarn_intake=intake).aggregate(
                                b=Sum("bags"), c=Sum("cones")
                            )
                            available_cones += ((prev_agg["b"] or 0) * cpb) + (prev_agg["c"] or 0)
                        requested_cones = (req_bags * cpb) + req_loose_cones
                        if requested_cones > available_cones:
                            avail_b = available_cones // cpb
                            avail_c = available_cones % cpb
                            err_field = "intakes" if raw_items is not None else "outcomeBags"
                            raise serializers.ValidationError({
                                err_field: [
                                    f"Yarn intake batch '{intake.set_no or intake.id}' only has "
                                    f"{avail_b} bags + {avail_c} cones ({available_cones} cones) remaining. "
                                    f"Cannot dispatch {req_bags} bags + {req_loose_cones} cones ({requested_cones} cones)."
                                ]
                            })
                    else:
                        available = intake.remaining_bags
                        if self.instance:
                            prev_item_bags = self.instance.items.filter(yarn_intake=intake).aggregate(s=Sum("bags"))["s"] or 0
                            available += prev_item_bags
                        if req_bags > available:
                            err_field = "intakes" if raw_items is not None else "outcomeBags"
                            raise serializers.ValidationError({
                                err_field: [
                                    f"Yarn intake batch '{intake.set_no or intake.id}' only has {available} bags remaining. "
                                    f"Cannot dispatch {req_bags} bags."
                                ]
                            })

                total_bags = sum(it["bags"] for it in parsed_items)
                total_loose_cones = sum(it.get("cones", 0) for it in parsed_items)
                total_kg = Decimal("0.000000")
                for it in parsed_items:
                    wpb_dec = Decimal(str(it["weight_per_bag_kg"] or 0))
                    cpb_dec = Decimal(str(it["cones_per_bag"] or 0))
                    wpc_dec = (wpb_dec / cpb_dec) if cpb_dec > 0 else Decimal("0.000000")
                    total_kg += (Decimal(str(it["bags"])) * wpb_dec) + (Decimal(str(it.get("cones", 0))) * wpc_dec)

                avg_wpb = (
                    (total_kg / Decimal(str(total_bags))).quantize(Decimal("0.000001"))
                    if total_bags > 0
                    else Decimal(str(parsed_items[0]["weight_per_bag_kg"] or 0))
                )
                avg_cones = parsed_items[0]["cones_per_bag"]

                attrs["outcome_bags"] = total_bags
                attrs["outcome_cones"] = total_loose_cones
                attrs["outcome_weight_per_bag_kg"] = avg_wpb
                attrs["outcome_cones_per_bag"] = avg_cones
                attrs["stock"] = first_stock
            else:
                attrs["outcome_bags"] = 0
                attrs["outcome_cones"] = 0
                attrs["outcome_weight_per_bag_kg"] = Decimal("0")
                attrs["outcome_cones_per_bag"] = 0

            attrs["_parsed_items"] = parsed_items

        attrs.pop("yarn_intake", None)
        attrs.pop("yarnIntake", None)
        attrs.pop("yarnIntakeId", None)

        outcome_type = attrs.get(
            "outcome_type",
            self.instance.outcome_type if self.instance else YarnOutcome.OutcomeTypeChoices.SIZING
        )
        yarn_buyer = attrs.get(
            "yarn_buyer",
            getattr(self.instance, "yarn_buyer", None) if self.instance else None
        )
        total_price = attrs.get(
            "total_price",
            getattr(self.instance, "total_price", Decimal("0")) if self.instance else Decimal("0")
        )
        sizing = attrs.get(
            "sizing",
            getattr(self.instance, "sizing", None) if self.instance else None
        )
        warping = attrs.get(
            "warping",
            getattr(self.instance, "warping", None) if self.instance else None
        )

        if outcome_type == YarnOutcome.OutcomeTypeChoices.SOLD:
            if not yarn_buyer:
                raise serializers.ValidationError({
                    "yarnBuyer": ["Yarn buyer is required for Sold outcome type."]
                })
            attrs["sizing"] = None
            attrs["warping"] = None

        elif outcome_type == YarnOutcome.OutcomeTypeChoices.WEFT:
            attrs["yarn_buyer"] = None
            attrs["sizing"] = None
            attrs["warping"] = None

        elif outcome_type == YarnOutcome.OutcomeTypeChoices.WARPING:
            attrs["yarn_buyer"] = None
            attrs["sizing"] = None
            if not warping:
                raise serializers.ValidationError({
                    "warping": ["Warping reference is required for Warping outcome type."]
                })

        else:  # Sizing
            attrs["yarn_buyer"] = None
            attrs["warping"] = None
            if not sizing:
                raise serializers.ValidationError({
                    "sizing": ["Sizing reference is required for Sizing outcome type."]
                })

        # Check merged sizing mill stock
        merged_sizing_bags = int(
            attrs.get("merged_sizing_bags")
            or self.initial_data.get("mergedSizingBags")
            or self.initial_data.get("merged_sizing_bags")
            or 0
        )
        merged_sizing_cones = int(
            attrs.get("merged_sizing_cones")
            or self.initial_data.get("mergedSizingCones")
            or self.initial_data.get("merged_sizing_cones")
            or 0
        )
        merged_b_grade_cones = int(
            attrs.get("merged_b_grade_cones")
            or self.initial_data.get("mergedBGradeCones")
            or self.initial_data.get("merged_b_grade_cones")
            or 0
        )
        raw_merged_so_ids = (
            self.initial_data.get("mergedFromSizingOutcomeIds")
            or self.initial_data.get("merged_from_sizing_outcome_ids")
            or self.initial_data.get("mergedFromSets")
            or []
        )

        resolved_merged_sos = []
        if raw_merged_so_ids:
            if not isinstance(raw_merged_so_ids, (list, tuple)):
                raw_merged_so_ids = [raw_merged_so_ids]
            clean_so_ids = []
            for x in raw_merged_so_ids:
                val = x.get("id") if isinstance(x, dict) else (x.id if hasattr(x, "id") else x)
                if val is not None and str(val).isdigit():
                    clean_so_ids.append(int(val))
            if clean_so_ids:
                from factory.yarn.sizing.models import SizingOutcome
                resolved_merged_sos = list(SizingOutcome.objects.filter(id__in=clean_so_ids))

        attrs["merged_sizing_bags"] = merged_sizing_bags
        attrs["merged_sizing_cones"] = merged_sizing_cones
        attrs["merged_b_grade_cones"] = merged_b_grade_cones
        attrs["_resolved_merged_sos"] = resolved_merged_sos

        if outcome_type == YarnOutcome.OutcomeTypeChoices.SIZING:
            for m_so in resolved_merged_sos:
                if m_so.sizing_id and sizing and m_so.sizing_id != sizing.id:
                    raise serializers.ValidationError({
                        "mergedFromSizingOutcomeIds": [
                            f"Set '{m_so.set_no or m_so.id}' belongs to another sizing unit (#{m_so.sizing_id})."
                        ]
                    })
            if not attrs.get("stock") and resolved_merged_sos:
                for m_so in resolved_merged_sos:
                    if m_so.yarn_outcome and m_so.yarn_outcome.stock:
                        attrs["stock"] = m_so.yarn_outcome.stock
                        break

        elif outcome_type == YarnOutcome.OutcomeTypeChoices.WARPING:
            for m_so in resolved_merged_sos:
                m_warping_id = m_so.warping_id or (m_so.yarn_outcome and m_so.yarn_outcome.warping_id)
                if m_warping_id and warping and m_warping_id != warping.id:
                    raise serializers.ValidationError({
                        "mergedFromSizingOutcomeIds": [
                            f"Set '{m_so.set_no or m_so.id}' belongs to another warping unit (#{m_warping_id})."
                        ]
                    })
            if not attrs.get("stock") and resolved_merged_sos:
                for m_so in resolved_merged_sos:
                    if m_so.yarn_outcome and m_so.yarn_outcome.stock:
                        attrs["stock"] = m_so.yarn_outcome.stock
                        break

        outcome_bags = attrs.get(
            "outcome_bags",
            getattr(self.instance, "outcome_bags", 0) if self.instance else 0
        )
        total_bg_cones = sum(b["cones"] for b in attrs.get("_parsed_bg_items", []))
        outcome_cones = attrs.get(
            "outcome_cones",
            getattr(self.instance, "outcome_cones", 0) if self.instance else 0
        ) or 0
        if outcome_bags <= 0 and outcome_cones <= 0:
            if not (
                ((outcome_type in (YarnOutcome.OutcomeTypeChoices.SIZING, YarnOutcome.OutcomeTypeChoices.WARPING)) and (merged_sizing_bags > 0 or merged_b_grade_cones > 0))
                or total_bg_cones > 0
            ):
                raise serializers.ValidationError({
                    "outcomeBags": ["Outcome bags or cones must be greater than 0, or B-grade cones must be allocated."]
                })

        return attrs

    def create(self, validated_data):
        items_data = validated_data.pop("_parsed_items", [])
        bg_items_data = validated_data.pop("_parsed_bg_items", [])
        resolved_merged_sos = validated_data.pop("_resolved_merged_sos", [])
        validated_data.pop("yarn_intake", None)
        validated_data.pop("yarnIntake", None)
        validated_data.pop("yarnIntakeId", None)
        validated_data.pop("beamIds", None)
        validated_data.pop("beamId", None)
        validated_data.pop("beam", None)
        validated_data.pop("ratePerKg", None)
        validated_data.pop("stockId", None)
        validated_data.pop("mergedFromSizingOutcomeIds", None)
        validated_data.pop("merged_from_sizing_outcome_ids", None)
        validated_data.pop("mergedFromSets", None)

        request = self.context.get("request")
        user = request.user if request and request.user and request.user.is_authenticated else None
        if user:
            validated_data["created_by"] = user
            validated_data["updated_by"] = user

        with transaction.atomic():
            outcome = YarnOutcome(**validated_data)
            outcome.save()

            intakes_to_recalc = set()
            for item in items_data:
                intake = item["intake"]
                YarnOutcomeItem.objects.create(
                    yarn_outcome=outcome,
                    yarn_intake=intake,
                    bags=item["bags"],
                    cones=item.get("cones", 0),
                    cones_per_bag=item["cones_per_bag"],
                    weight_per_bag_kg=item["weight_per_bag_kg"],
                )
                intakes_to_recalc.add(intake.id)

            for bg_item in bg_items_data:
                bg_obj = bg_item["b_grade"]
                cones_ded = bg_item["cones"]
                kg_ded = bg_item["weight_kg"]
                lb_ded = bg_item["weight_lb"]
                YarnOutcomeBGradeItem.objects.create(
                    yarn_outcome=outcome,
                    b_grade_yarn=bg_obj,
                    cones=cones_ded,
                    weight_kg=kg_ded,
                    weight_lb=lb_ded,
                )
                locked_bg = BGradeYarn.objects.select_for_update().get(pk=bg_obj.pk)
                locked_bg.cones = max(0, locked_bg.cones - cones_ded)
                locked_bg.weight_kg = max(Decimal("0.000000"), locked_bg.weight_kg - kg_ded)
                locked_bg.weight_lb = max(Decimal("0.000000"), locked_bg.weight_lb - lb_ded)
                locked_bg.save(update_fields=["cones", "weight_kg", "weight_lb", "updated_at"])

            if items_data or bg_items_data:
                outcome.calculate_outcome_fields()
                outcome.save()

            if resolved_merged_sos:
                from factory.yarn.sizing.services import sync_yarn_outcome_status
                from factory.yarn.sizing.models import SizingOutcome
                outcome.merged_from_sizing_outcomes.set(resolved_merged_sos)

                rem_bags_to_deduct = outcome.merged_sizing_bags or 0
                rem_cones_to_deduct = outcome.merged_sizing_cones or 0
                rem_bg_to_deduct = outcome.merged_b_grade_cones or 0

                for s_so in resolved_merged_sos:
                    locked_so = SizingOutcome.objects.select_for_update().get(id=s_so.id)
                    ded_b = min(locked_so.remaining_bags_on_sizing_stock, rem_bags_to_deduct)
                    ded_c = min(locked_so.remaining_cones_on_sizing_stock, rem_cones_to_deduct)
                    ded_bg = min(locked_so.remaining_b_grade_cones, rem_bg_to_deduct)
                    locked_so.remaining_bags_on_sizing_stock -= ded_b
                    locked_so.remaining_cones_on_sizing_stock -= ded_c
                    locked_so.remaining_b_grade_cones -= ded_bg
                    rem_bags_to_deduct -= ded_b
                    rem_cones_to_deduct -= ded_c
                    rem_bg_to_deduct -= ded_bg
                    locked_so.save(update_fields=["remaining_bags_on_sizing_stock", "remaining_cones_on_sizing_stock", "remaining_b_grade_cones", "updated_at"])
                    if locked_so.yarn_outcome:
                        sync_yarn_outcome_status(locked_so.yarn_outcome)

            from .services import recalculate_yarn_intake_stock
            from factory.yarn.yarn_stock.services import recalculate_yarn_stock

            for intake_id in sorted(list(intakes_to_recalc)):
                locked_intake = YarnIntake.objects.select_for_update().get(pk=intake_id)
                recalculate_yarn_intake_stock(locked_intake)

            if outcome.stock_id:
                locked_stock = YarnStock.objects.select_for_update().get(pk=outcome.stock_id)
                recalculate_yarn_stock(locked_stock)

            return outcome

    def update(self, instance, validated_data):
        items_data = validated_data.pop("_parsed_items", None)
        bg_items_data = validated_data.pop("_parsed_bg_items", None)
        validated_data.pop("yarn_intake", None)
        validated_data.pop("yarnIntake", None)
        validated_data.pop("yarnIntakeId", None)
        validated_data.pop("beamIds", None)
        validated_data.pop("beamId", None)
        validated_data.pop("beam", None)
        validated_data.pop("ratePerKg", None)
        validated_data.pop("stockId", None)
        validated_data.pop("mergedBGradeCones", None)
        validated_data.pop("merged_b_grade_cones", None)

        request = self.context.get("request")
        user = request.user if request and request.user and request.user.is_authenticated else None
        if user:
            validated_data["updated_by"] = user

        with transaction.atomic():
            old_intake_ids = set()
            for item in instance.items.all():
                if item.yarn_intake_id:
                    old_intake_ids.add(item.yarn_intake_id)

            old_stock_id = instance.stock_id

            for attr, value in validated_data.items():
                setattr(instance, attr, value)

            instance.save()

            new_intake_ids = set()
            if items_data is not None:
                instance.items.all().delete()
                for item in items_data:
                    intake = item["intake"]
                    YarnOutcomeItem.objects.create(
                        yarn_outcome=instance,
                        yarn_intake=intake,
                        bags=item["bags"],
                        cones=item.get("cones", 0),
                        cones_per_bag=item["cones_per_bag"],
                        weight_per_bag_kg=item["weight_per_bag_kg"],
                    )
                    new_intake_ids.add(intake.id)
            else:
                for item in instance.items.all():
                    if item.yarn_intake_id:
                        new_intake_ids.add(item.yarn_intake_id)

            if bg_items_data is not None:
                for old_bg in instance.b_grade_items.all():
                    try:
                        locked_bg = BGradeYarn.objects.select_for_update().get(pk=old_bg.b_grade_yarn_id)
                        unreturned_cones = max(0, old_bg.cones - (old_bg.returned_cones or 0))
                        unreturned_kg = max(Decimal("0.000000"), old_bg.weight_kg - (old_bg.returned_weight_kg or Decimal("0.000000")))
                        unreturned_lb = max(Decimal("0.000000"), old_bg.weight_lb - (old_bg.returned_weight_lb or Decimal("0.000000")))
                        locked_bg.cones += unreturned_cones
                        locked_bg.weight_kg += unreturned_kg
                        locked_bg.weight_lb += unreturned_lb
                        locked_bg.save(update_fields=["cones", "weight_kg", "weight_lb", "updated_at"])
                    except BGradeYarn.DoesNotExist:
                        pass
                instance.b_grade_items.all().delete()

                for bg_item in bg_items_data:
                    bg_obj = bg_item["b_grade"]
                    cones_ded = bg_item["cones"]
                    kg_ded = bg_item["weight_kg"]
                    lb_ded = bg_item["weight_lb"]
                    YarnOutcomeBGradeItem.objects.create(
                        yarn_outcome=instance,
                        b_grade_yarn=bg_obj,
                        cones=cones_ded,
                        weight_kg=kg_ded,
                        weight_lb=lb_ded,
                    )
                    locked_bg = BGradeYarn.objects.select_for_update().get(pk=bg_obj.pk)
                    locked_bg.cones = max(0, locked_bg.cones - cones_ded)
                    locked_bg.weight_kg = max(Decimal("0.000000"), locked_bg.weight_kg - kg_ded)
                    locked_bg.weight_lb = max(Decimal("0.000000"), locked_bg.weight_lb - lb_ded)
                    locked_bg.save(update_fields=["cones", "weight_kg", "weight_lb", "updated_at"])

            if items_data is not None or bg_items_data is not None:
                instance.calculate_outcome_fields()
                instance.save()

            from .services import recalculate_yarn_intake_stock
            from factory.yarn.yarn_stock.services import recalculate_yarn_stock

            all_intake_ids = old_intake_ids.union(new_intake_ids)
            for i_id in sorted(list(all_intake_ids)):
                locked_intake = YarnIntake.objects.select_for_update().get(pk=i_id)
                recalculate_yarn_intake_stock(locked_intake)

            all_stock_ids = {s for s in [old_stock_id, instance.stock_id] if s is not None}
            for s_id in sorted(list(all_stock_ids)):
                locked_stock = YarnStock.objects.select_for_update().get(pk=s_id)
                recalculate_yarn_stock(locked_stock)

            return instance


# ── YarnIntake (list) ──────────────────────────────────────────────────────

class YarnIntakeListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for list/table views.
    Does NOT include nested outcomes (too heavy for lists).
    """
    yarnName = serializers.SerializerMethodField()
    yarnType = serializers.SerializerMethodField()
    yarnCount = serializers.SerializerMethodField()
    yarnNameId = serializers.IntegerField(source="yarn_name_id", read_only=True)
    yarnTypeId = serializers.IntegerField(source="yarn_type_id", read_only=True)
    yarnCountId = serializers.IntegerField(source="yarn_count_id", read_only=True)
    yarnNameDetail = serializers.SerializerMethodField()
    yarnTypeDetail = serializers.SerializerMethodField()
    yarnCountDetail = serializers.SerializerMethodField()
    setNo = serializers.CharField(source="set_no")
    intakeDate = serializers.DateField(source="intake_date")
    supplierDetail = serializers.SerializerMethodField()
    stock = serializers.PrimaryKeyRelatedField(read_only=True)
    stockDetail = serializers.SerializerMethodField()
    productionType = serializers.CharField(source="production_type", read_only=True)
    production_type = serializers.CharField(read_only=True)

    # Intake totals
    conesPerBag = serializers.IntegerField(source="cones_per_bag")
    totalCones = serializers.IntegerField(source="total_cones", read_only=True)
    ratePerLb = serializers.DecimalField(source="rate_per_lb", max_digits=15, decimal_places=6, read_only=True)
    totalRate = serializers.DecimalField(source="total_rate", max_digits=18, decimal_places=6, read_only=True)
    totalPrice = serializers.DecimalField(source="total_rate", max_digits=18, decimal_places=6, read_only=True)
    initialTotalRate = serializers.DecimalField(source="initial_total_rate", max_digits=18, decimal_places=6, read_only=True)
    initial_total_rate = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    weightPerBagKg = serializers.DecimalField(source="weight_per_bag_kg", max_digits=12, decimal_places=6)
    netWeightKg = serializers.DecimalField(source="net_weight_kg", max_digits=15, decimal_places=6, read_only=True)
    netWeightLb = serializers.DecimalField(source="net_weight_lb", max_digits=15, decimal_places=6, read_only=True)

    # Outcome summary
    outcomeBags = serializers.IntegerField(source="outcome_bags", read_only=True)
    outcomeWeightKg = serializers.DecimalField(source="outcome_weight_kg", max_digits=15, decimal_places=6, read_only=True)
    outcomeWeightLb = serializers.DecimalField(source="outcome_weight_lb", max_digits=15, decimal_places=6, read_only=True)

    # Returned from sizing summary
    returnBags = serializers.DecimalField(source="return_bags", max_digits=15, decimal_places=6, read_only=True)
    return_bags = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    returnCones = serializers.DecimalField(source="return_cones", max_digits=15, decimal_places=6, read_only=True)
    return_cones = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    returnWeightKg = serializers.DecimalField(source="return_weight_kg", max_digits=15, decimal_places=6, read_only=True)
    return_weight_kg = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    returnWeightLb = serializers.DecimalField(source="return_weight_lb", max_digits=15, decimal_places=6, read_only=True)
    return_weight_lb = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    returnTotalRate = serializers.DecimalField(source="return_total_rate", max_digits=18, decimal_places=6, read_only=True)
    return_total_rate = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    returnTotalPrice = serializers.DecimalField(source="return_total_rate", max_digits=18, decimal_places=6, read_only=True)
    return_total_price = serializers.DecimalField(source="return_total_rate", max_digits=18, decimal_places=6, read_only=True)

    outcomeTotalRate = serializers.DecimalField(source="outcome_total_rate", max_digits=18, decimal_places=6, read_only=True)
    outcome_total_rate = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)

    # Remaining
    remainingBags = serializers.IntegerField(source="remaining_bags", read_only=True)
    remainingCones = serializers.IntegerField(source="remaining_cones", read_only=True)
    remaining_cones = serializers.IntegerField(read_only=True)
    remainingWeightKg = serializers.DecimalField(source="remaining_weight_kg", max_digits=15, decimal_places=6, read_only=True)
    remainingWeightLb = serializers.DecimalField(source="remaining_weight_lb", max_digits=15, decimal_places=6, read_only=True)
    remainingTotalRate = serializers.DecimalField(source="remaining_total_rate", max_digits=18, decimal_places=6, read_only=True)
    remaining_total_rate = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    remainingTotalPrice = serializers.DecimalField(source="remaining_total_rate", max_digits=18, decimal_places=6, read_only=True)
    remaining_total_price = serializers.DecimalField(source="remaining_total_rate", max_digits=18, decimal_places=6, read_only=True)

    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        model = YarnIntake
        fields = [
            "id", "yarnName", "yarnType", "yarnCount",
            "yarnNameId", "yarnTypeId", "yarnCountId",
            "yarnNameDetail", "yarnTypeDetail", "yarnCountDetail",
            "setNo",
            "intakeDate", "supplierDetail", "stock", "stockDetail", "productionType", "production_type",
            "bags", "conesPerBag", "totalCones",
            "ratePerLb", "totalRate", "totalPrice", "initialTotalRate", "initial_total_rate",
            "weightPerBagKg", "netWeightKg", "netWeightLb",
            "outcomeBags", "outcomeWeightKg", "outcomeWeightLb", "outcomeTotalRate", "outcome_total_rate",
            "returnBags", "return_bags", "returnCones", "return_cones",
            "returnWeightKg", "return_weight_kg", "returnWeightLb", "return_weight_lb",
            "returnTotalRate", "return_total_rate", "returnTotalPrice", "return_total_price",
            "remainingBags", "remainingCones", "remaining_cones", "remainingWeightKg", "remainingWeightLb",
            "remainingTotalRate", "remaining_total_rate", "remainingTotalPrice", "remaining_total_price",
            "createdBy", "updatedBy", "createdAt", "updatedAt",
        ]

    def get_yarnName(self, obj):
        return obj.yarn_name.name if obj.yarn_name else ""

    def get_yarnType(self, obj):
        return obj.yarn_type.name if obj.yarn_type else ""

    def get_yarnCount(self, obj):
        return obj.yarn_count.name if obj.yarn_count else ""

    def get_yarnNameDetail(self, obj):
        return {"id": obj.yarn_name.id, "name": obj.yarn_name.name} if obj.yarn_name else None

    def get_yarnTypeDetail(self, obj):
        return {"id": obj.yarn_type.id, "name": obj.yarn_type.name} if obj.yarn_type else None

    def get_yarnCountDetail(self, obj):
        return {"id": obj.yarn_count.id, "name": obj.yarn_count.name} if obj.yarn_count else None

    def get_stockDetail(self, obj):
        if obj.stock:
            # YarnStockMinSerializer triggers several SUM() aggregate queries per stock
            # (model @property totals). Many intakes share one stock, so cache per
            # stock_id for the lifetime of this (list) serializer.
            cache = self.__dict__.setdefault("_stock_detail_cache", {})
            if obj.stock_id not in cache:
                cache[obj.stock_id] = YarnStockMinSerializer(obj.stock).data
            return cache[obj.stock_id]
        return None

    def get_supplierDetail(self, obj):
        if obj.supplier:
            return SupplierMinSerializer(obj.supplier).data
        return None

    def get_createdBy(self, obj):
        if obj.created_by:
            return {"id": obj.created_by.id, "username": obj.created_by.username}
        return None

    def get_updatedBy(self, obj):
        if obj.updated_by:
            return {"id": obj.updated_by.id, "username": obj.updated_by.username}
        return None


# ── YarnIntake (detail) ────────────────────────────────────────────────────

class YarnIntakeDetailSerializer(serializers.ModelSerializer):
    """
    Full serializer for create / retrieve / update.
    Includes nested read-only outcomes for GET detail.

    Frontend provides:
        yarn_name, yarn_type, yarn_count, set_no, intake_date, supplier (id),
        production_type, bags, cones_per_bag, rate_per_lb, weight_per_bag_kg

    Backend calculates (read-only, ignored if submitted):
        total_cones, total_rate, net_weight_kg, net_weight_lb,
        outcome_bags, outcome_weight_kg, outcome_weight_lb,
        remaining_bags, remaining_weight_kg, remaining_weight_lb
    """
    # ── Writable fields ───────────────────────────────────────────────────
    yarn_name = serializers.PrimaryKeyRelatedField(
        queryset=YarnName.objects.all(), required=False
    )
    yarn_type = serializers.PrimaryKeyRelatedField(
        queryset=YarnType.objects.all(), required=False
    )
    yarn_count = serializers.PrimaryKeyRelatedField(
        queryset=YarnCount.objects.all(), required=False
    )
    yarnName = serializers.CharField(required=False, write_only=True)
    yarnType = serializers.CharField(required=False, write_only=True)
    yarnCount = serializers.CharField(required=False, write_only=True)
    yarnNameId = serializers.IntegerField(required=False, write_only=True)
    yarnTypeId = serializers.IntegerField(required=False, write_only=True)
    yarnCountId = serializers.IntegerField(required=False, write_only=True)
    setNo = serializers.CharField(
        source="set_no", required=False, allow_blank=True, default=""
    )
    intakeDate = serializers.DateField(source="intake_date")
    supplier = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.all())
    productionType = serializers.CharField(
        source="production_type", required=False, allow_blank=True, default=""
    )
    bags = serializers.IntegerField(min_value=1)
    conesPerBag = serializers.IntegerField(source="cones_per_bag", min_value=0, default=0)
    ratePerLb = serializers.DecimalField(
        source="rate_per_lb", max_digits=15, decimal_places=6, default=Decimal("0.000000")
    )
    weightPerBagKg = serializers.DecimalField(
        source="weight_per_bag_kg", max_digits=12, decimal_places=6
    )

    # ── Read-only stock link ──────────────────────────────────────────────
    stock = serializers.PrimaryKeyRelatedField(read_only=True)
    stockDetail = serializers.SerializerMethodField()

    # ── Read-only calculated ──────────────────────────────────────────────
    totalCones = serializers.IntegerField(source="total_cones", read_only=True)
    totalRate = serializers.DecimalField(source="total_rate", max_digits=18, decimal_places=6, read_only=True)
    totalPrice = serializers.DecimalField(source="total_rate", max_digits=18, decimal_places=6, read_only=True)
    initialTotalRate = serializers.DecimalField(source="initial_total_rate", max_digits=18, decimal_places=6, read_only=True)
    initial_total_rate = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    netWeightKg = serializers.DecimalField(source="net_weight_kg", max_digits=15, decimal_places=6, read_only=True)
    netWeightLb = serializers.DecimalField(source="net_weight_lb", max_digits=15, decimal_places=6, read_only=True)

    outcomeBags = serializers.IntegerField(source="outcome_bags", read_only=True)
    outcomeWeightKg = serializers.DecimalField(source="outcome_weight_kg", max_digits=15, decimal_places=6, read_only=True)
    outcomeWeightLb = serializers.DecimalField(source="outcome_weight_lb", max_digits=15, decimal_places=6, read_only=True)

    returnBags = serializers.DecimalField(source="return_bags", max_digits=15, decimal_places=6, read_only=True)
    return_bags = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    returnCones = serializers.DecimalField(source="return_cones", max_digits=15, decimal_places=6, read_only=True)
    return_cones = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    returnWeightKg = serializers.DecimalField(source="return_weight_kg", max_digits=15, decimal_places=6, read_only=True)
    return_weight_kg = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    returnWeightLb = serializers.DecimalField(source="return_weight_lb", max_digits=15, decimal_places=6, read_only=True)
    return_weight_lb = serializers.DecimalField(max_digits=15, decimal_places=6, read_only=True)
    returnTotalRate = serializers.DecimalField(source="return_total_rate", max_digits=18, decimal_places=6, read_only=True)
    return_total_rate = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    returnTotalPrice = serializers.DecimalField(source="return_total_rate", max_digits=18, decimal_places=6, read_only=True)
    return_total_price = serializers.DecimalField(source="return_total_rate", max_digits=18, decimal_places=6, read_only=True)

    outcomeTotalRate = serializers.DecimalField(source="outcome_total_rate", max_digits=18, decimal_places=6, read_only=True)
    outcome_total_rate = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)

    remainingBags = serializers.IntegerField(source="remaining_bags", read_only=True)
    remainingCones = serializers.IntegerField(source="remaining_cones", read_only=True)
    remaining_cones = serializers.IntegerField(read_only=True)
    remainingWeightKg = serializers.DecimalField(source="remaining_weight_kg", max_digits=15, decimal_places=6, read_only=True)
    remainingWeightLb = serializers.DecimalField(source="remaining_weight_lb", max_digits=15, decimal_places=6, read_only=True)
    remainingTotalRate = serializers.DecimalField(source="remaining_total_rate", max_digits=18, decimal_places=6, read_only=True)
    remaining_total_rate = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    remainingTotalPrice = serializers.DecimalField(source="remaining_total_rate", max_digits=18, decimal_places=6, read_only=True)
    remaining_total_price = serializers.DecimalField(source="remaining_total_rate", max_digits=18, decimal_places=6, read_only=True)

    # ── Nested outcomes (read-only, for GET detail) ───────────────────────
    outcomes = serializers.SerializerMethodField()

    # ── Supplier display ──────────────────────────────────────────────────
    supplierDetail = serializers.SerializerMethodField()

    # ── Audit ─────────────────────────────────────────────────────────────
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        model = YarnIntake
        fields = [
            "id",
            "yarn_name", "yarn_type", "yarn_count",
            "yarnName", "yarnType", "yarnCount",
            "yarnNameId", "yarnTypeId", "yarnCountId",
            "setNo",
            "intakeDate", "supplier", "supplierDetail", "productionType",
            "stock", "stockDetail",
            "bags", "conesPerBag", "totalCones",
            "ratePerLb", "totalRate", "totalPrice", "initialTotalRate", "initial_total_rate",
            "weightPerBagKg", "netWeightKg", "netWeightLb",
            "outcomeBags", "outcomeWeightKg", "outcomeWeightLb", "outcomeTotalRate", "outcome_total_rate",
            "returnBags", "return_bags", "returnCones", "return_cones",
            "returnWeightKg", "return_weight_kg", "returnWeightLb", "return_weight_lb",
            "returnTotalRate", "return_total_rate", "returnTotalPrice", "return_total_price",
            "remainingBags", "remainingCones", "remaining_cones", "remainingWeightKg", "remainingWeightLb",
            "remainingTotalRate", "remaining_total_rate", "remainingTotalPrice", "remaining_total_price",
            "outcomes",
            "createdBy", "updatedBy", "createdAt", "updatedAt",
        ]
        read_only_fields = [
            "id",
            "stock", "stockDetail",
            "totalCones", "totalRate", "totalPrice", "initialTotalRate", "initial_total_rate",
            "netWeightKg", "netWeightLb",
            "outcomeBags", "outcomeWeightKg", "outcomeWeightLb", "outcomeTotalRate", "outcome_total_rate",
            "returnBags", "return_bags", "returnCones", "return_cones",
            "returnWeightKg", "return_weight_kg", "returnWeightLb", "return_weight_lb",
            "returnTotalRate", "return_total_rate", "returnTotalPrice", "return_total_price",
            "remainingBags", "remainingCones", "remaining_cones", "remainingWeightKg", "remainingWeightLb",
            "remainingTotalRate", "remaining_total_rate", "remainingTotalPrice", "remaining_total_price",
            "outcomes", "supplierDetail",
            "createdAt", "updatedAt", "createdBy", "updatedBy",
        ]

    def get_outcomes(self, obj):
        outcomes = YarnOutcome.objects.filter(
            items__yarn_intake=obj
        ).distinct().order_by("-outcome_date", "-id")
        return YarnOutcomeSerializer(outcomes, many=True, context=self.context).data

    def get_stockDetail(self, obj):
        if obj.stock:
            return YarnStockMinSerializer(obj.stock).data
        return None

    def get_supplierDetail(self, obj):
        if obj.supplier:
            return SupplierMinSerializer(obj.supplier).data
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
        if "set_no" in data and "setNo" not in data:
            data["setNo"] = data["set_no"]
        if "production_type" in data and "productionType" not in data:
            data["productionType"] = data["production_type"]

        resolvers = [
            (["yarnNameId", "yarn_name_id", "yarnName", "yarn_name"], "yarn_name", YarnName),
            (["yarnTypeId", "yarn_type_id", "yarnType", "yarn_type"], "yarn_type", YarnType),
            (["yarnCountId", "yarn_count_id", "yarnCount", "yarn_count"], "yarn_count", YarnCount),
        ]
        for src_keys, target_field, model in resolvers:
            for k in src_keys:
                if k in data and data[k] not in (None, ""):
                    val = data[k]
                    if isinstance(val, int) or (isinstance(val, str) and val.strip().isdigit()):
                        data[target_field] = int(val)
                    elif isinstance(val, str) and val.strip():
                        obj, _ = model.objects.get_or_create(name=val.strip())
                        data[target_field] = obj.id
                    elif isinstance(val, model):
                        data[target_field] = val.id
                    break

        return super().to_internal_value(data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        ret["yarnName"] = instance.yarn_name.name if instance.yarn_name else ""
        ret["yarnType"] = instance.yarn_type.name if instance.yarn_type else ""
        ret["yarnCount"] = instance.yarn_count.name if instance.yarn_count else ""
        ret["yarnNameId"] = instance.yarn_name_id
        ret["yarnTypeId"] = instance.yarn_type_id
        ret["yarnCountId"] = instance.yarn_count_id
        ret["yarnNameDetail"] = {"id": instance.yarn_name.id, "name": instance.yarn_name.name} if instance.yarn_name else None
        ret["yarnTypeDetail"] = {"id": instance.yarn_type.id, "name": instance.yarn_type.name} if instance.yarn_type else None
        ret["yarnCountDetail"] = {"id": instance.yarn_count.id, "name": instance.yarn_count.name} if instance.yarn_count else None
        ret["productionType"] = instance.production_type or ""
        ret["production_type"] = instance.production_type or ""
        ret["returnBags"] = str(instance.return_bags) if instance.return_bags is not None else "0.000000"
        ret["return_bags"] = str(instance.return_bags) if instance.return_bags is not None else "0.000000"
        ret["returnCones"] = str(instance.return_cones) if instance.return_cones is not None else "0.000000"
        ret["return_cones"] = str(instance.return_cones) if instance.return_cones is not None else "0.000000"
        ret["remainingCones"] = instance.remaining_cones
        ret["remaining_cones"] = instance.remaining_cones
        return ret

    def create(self, validated_data):
        request = self.context.get("request")
        user = request.user if request and request.user and request.user.is_authenticated else None
        if user:
            validated_data["created_by"] = user
            validated_data["updated_by"] = user

        with transaction.atomic():
            from factory.yarn.yarn_stock.services import get_or_create_yarn_stock, recalculate_yarn_stock
            yarn_name_val = validated_data.pop("yarn_name", None)
            yarn_type_val = validated_data.pop("yarn_type", None)
            yarn_count_val = validated_data.pop("yarn_count", None)
            for k in ["yarnName", "yarnType", "yarnCount", "yarnNameId", "yarnTypeId", "yarnCountId"]:
                validated_data.pop(k, None)

            prod_type = (
                validated_data.get("production_type")
                or self.initial_data.get("productionType")
                or self.initial_data.get("production_type")
                or ""
            ).strip()
            if not prod_type:
                prod_type = "Conversion" if validated_data.get("rate_per_lb", Decimal("0")) == Decimal("0") else "Self"
            elif prod_type.lower() == "conversion":
                prod_type = "Conversion"
            elif prod_type.lower() == "self":
                prod_type = "Self"
            validated_data["production_type"] = prod_type

            stock = get_or_create_yarn_stock(
                yarn_name=yarn_name_val,
                yarn_type=yarn_type_val,
                yarn_count=yarn_count_val,
                production_type=prod_type,
                user=user,
            )
            validated_data["stock"] = stock
            validated_data["yarn_name"] = stock.yarn_name
            validated_data["yarn_type"] = stock.yarn_type
            validated_data["yarn_count"] = stock.yarn_count

            intake = YarnIntake(**validated_data)
            intake.calculate_intake_fields()
            intake.init_remaining_stock()
            intake.save()

            locked_stock = YarnStock.objects.select_for_update().get(pk=stock.pk)
            recalculate_yarn_stock(locked_stock)
            return intake

    def update(self, instance, validated_data):
        request = self.context.get("request")
        user = request.user if request and request.user and request.user.is_authenticated else None
        if user:
            validated_data["updated_by"] = user

        with transaction.atomic():
            from factory.yarn.yarn_stock.services import get_or_create_yarn_stock, recalculate_yarn_stock
            old_stock = instance.stock

            new_yarn_name = validated_data.get("yarn_name", instance.yarn_name)
            new_yarn_type = validated_data.get("yarn_type", instance.yarn_type)
            new_yarn_count = validated_data.get("yarn_count", instance.yarn_count)
            raw_prod_type = (
                validated_data.get("production_type")
                or self.initial_data.get("productionType")
                or self.initial_data.get("production_type")
                or instance.production_type
                or ""
            ).strip()
            if not raw_prod_type:
                new_prod_type = "Conversion" if validated_data.get("rate_per_lb", instance.rate_per_lb) == Decimal("0") else "Self"
            elif raw_prod_type.lower() == "conversion":
                new_prod_type = "Conversion"
            elif raw_prod_type.lower() == "self":
                new_prod_type = "Self"
            else:
                new_prod_type = raw_prod_type
            validated_data["production_type"] = new_prod_type

            new_yarn_name_id = new_yarn_name.id if hasattr(new_yarn_name, "id") else new_yarn_name
            new_yarn_type_id = new_yarn_type.id if hasattr(new_yarn_type, "id") else new_yarn_type
            new_yarn_count_id = new_yarn_count.id if hasattr(new_yarn_count, "id") else new_yarn_count

            category_changed = (
                old_stock and (
                    old_stock.yarn_name_id != new_yarn_name_id
                    or old_stock.yarn_type_id != new_yarn_type_id
                    or old_stock.yarn_count_id != new_yarn_count_id
                    or old_stock.production_type != (new_prod_type or "").strip()
                )
            )

            if category_changed:
                new_stock = get_or_create_yarn_stock(
                    yarn_name=new_yarn_name,
                    yarn_type=new_yarn_type,
                    yarn_count=new_yarn_count,
                    production_type=new_prod_type,
                    user=user,
                )
                # Verify old stock won't become negative
                locked_old = YarnStock.objects.select_for_update().get(pk=old_stock.pk)
                remaining_bags = locked_old.intakes.exclude(pk=instance.pk).aggregate(Sum("bags"))["bags__sum"] or 0
                dispatched_bags = locked_old.outcomes.aggregate(Sum("outcome_bags"))["outcome_bags__sum"] or 0
                if remaining_bags < dispatched_bags:
                    old_name = locked_old.yarn_name.name if locked_old.yarn_name else ""
                    raise serializers.ValidationError({
                        "yarnName": [
                            f"Cannot change yarn category: previous stock pool '{old_name}' "
                            f"has dispatched outcomes ({dispatched_bags} bags) exceeding remaining intakes ({remaining_bags} bags)."
                        ]
                    })
                instance.stock = new_stock

            for k in ["yarnName", "yarnType", "yarnCount", "yarnNameId", "yarnTypeId", "yarnCountId"]:
                validated_data.pop(k, None)

            for attr, value in validated_data.items():
                setattr(instance, attr, value)

            instance.calculate_intake_fields()
            instance.save()

            if category_changed and old_stock:
                locked_old = YarnStock.objects.select_for_update().get(pk=old_stock.pk)
                recalculate_yarn_stock(locked_old)
            if instance.stock:
                locked_curr = YarnStock.objects.select_for_update().get(pk=instance.stock.pk)
                recalculate_yarn_stock(locked_curr)

            from .services import recalculate_yarn_intake_stock
            recalculate_yarn_intake_stock(instance)
            instance.refresh_from_db()
            return instance
