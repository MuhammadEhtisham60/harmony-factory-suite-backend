"""
Serializers for the Loom module.
"""

from rest_framework import serializers
from .models import Loom


class LoomListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for list / table views.
    """
    loomCode = serializers.CharField(source="loom_code")
    loomName = serializers.CharField(source="loom_name")
    modelNumber = serializers.CharField(
        source="model_number", required=False, allow_blank=True
    )
    installationDate = serializers.DateField(
        source="installation_date", required=False, allow_null=True
    )
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        model = Loom
        fields = [
            "id",
            "loomCode",
            "loomName",
            "modelNumber",
            "width",
            "installationDate",
            "location",
            "status",
            "currentBeamId",
            "currentBeamNo",
            "currentLoadingId",
            "currentSetNo",
            "currentBillNo",
            "clothQuality",
            "clothName",
            "beamLength",
            "producedMeters",
            "remainingMeters",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]

    currentBeamId = serializers.SerializerMethodField()
    currentBeamNo = serializers.SerializerMethodField()
    currentLoadingId = serializers.SerializerMethodField()
    currentSetNo = serializers.SerializerMethodField()
    currentBillNo = serializers.SerializerMethodField()
    clothQuality = serializers.SerializerMethodField()
    clothName = serializers.SerializerMethodField()
    beamLength = serializers.SerializerMethodField()
    producedMeters = serializers.SerializerMethodField()
    remainingMeters = serializers.SerializerMethodField()

    def _get_active_loading(self, obj):
        # Iterate the prefetched `beam_loadings` (see LoomViewSet.queryset) instead of
        # calling .filter(), which bypasses the prefetch cache and hits the DB per loom.
        if not hasattr(obj, "_cached_active_loading"):
            obj._cached_active_loading = next(
                (
                    bl for bl in obj.beam_loadings.all()
                    if bl.status in ("Loaded", "In Production")
                ),
                None,
            )
        return obj._cached_active_loading

    def get_currentBeamId(self, obj):
        loading = self._get_active_loading(obj)
        return loading.beam.id if loading and loading.beam else None

    def get_currentBeamNo(self, obj):
        loading = self._get_active_loading(obj)
        return loading.beam.beam_number if loading and loading.beam else None

    def get_currentLoadingId(self, obj):
        loading = self._get_active_loading(obj)
        return loading.id if loading else None

    def get_currentSetNo(self, obj):
        loading = self._get_active_loading(obj)
        return loading.sizing_outcome.set_no if loading and loading.sizing_outcome else ""

    def get_currentBillNo(self, obj):
        loading = self._get_active_loading(obj)
        if loading and loading.sizing_outcome:
            return loading.sizing_outcome.bill_number or loading.sizing_outcome.set_bill or ""
        return ""

    def get_clothQuality(self, obj):
        loading = self._get_active_loading(obj)
        return loading.cloth_quality if loading else ""

    def get_clothName(self, obj):
        loading = self._get_active_loading(obj)
        if loading and loading.cloth_name:
            return loading.cloth_name.name
        return loading.cloth_quality if loading else ""

    def get_beamLength(self, obj):
        loading = self._get_active_loading(obj)
        if not loading:
            return 0.0
        beam = loading.beam
        so = loading.sizing_outcome
        if beam and beam.length:
            return float(beam.length)
        if loading.expected_length:
            return float(loading.expected_length)
        if so and so.set_length_meter:
            total_beams = so.total_beams or 1
            return round(float(so.set_length_meter) / float(total_beams), 2)
        return 0.0

    def get_producedMeters(self, obj):
        loading = self._get_active_loading(obj)
        if not loading:
            return 0.0
        if hasattr(obj, "_cached_produced_meters"):
            return obj._cached_produced_meters
        # Sum over prefetched relations in Python (no extra aggregate queries).
        patch_total = (
            sum((p.productive_length or 0) for p in loading.cloth_patches.all() if p.parent_patch_id is None)
            if hasattr(loading, "cloth_patches")
            else 0
        )
        prod_total = (
            sum((p.meters_produced or 0) for p in loading.productions.all())
            if hasattr(loading, "productions")
            else 0
        )
        total = max(float(patch_total or 0), float(prod_total or 0))
        obj._cached_produced_meters = round(float(total), 2)
        return obj._cached_produced_meters

    def get_remainingMeters(self, obj):
        total_len = self.get_beamLength(obj)
        produced = self.get_producedMeters(obj)
        if total_len <= 0:
            return 0.0
        return max(0.0, round(total_len - produced, 2))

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


class LoomDetailSerializer(serializers.ModelSerializer):
    """
    Full serializer for create / retrieve / update operations.
    """
    loomCode = serializers.CharField(source="loom_code")
    loomName = serializers.CharField(source="loom_name")
    modelNumber = serializers.CharField(
        source="model_number", required=False, allow_blank=True, default=""
    )
    width = serializers.DecimalField(
        max_digits=15, decimal_places=6, required=False, allow_null=True
    )
    installationDate = serializers.DateField(
        source="installation_date", required=False, allow_null=True
    )
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        model = Loom
        fields = [
            "id",
            "loomCode",
            "loomName",
            "modelNumber",
            "width",
            "installationDate",
            "location",
            "status",
            "notes",
            "currentBeamId",
            "currentBeamNo",
            "currentLoadingId",
            "currentSetNo",
            "currentBillNo",
            "clothQuality",
            "clothName",
            "beamLength",
            "producedMeters",
            "remainingMeters",
            "createdBy",
            "updatedBy",
            "createdAt",
            "updatedAt",
        ]
        read_only_fields = ["id", "createdAt", "updatedAt", "createdBy", "updatedBy"]

    currentBeamId = serializers.SerializerMethodField()
    currentBeamNo = serializers.SerializerMethodField()
    currentLoadingId = serializers.SerializerMethodField()
    currentSetNo = serializers.SerializerMethodField()
    currentBillNo = serializers.SerializerMethodField()
    clothQuality = serializers.SerializerMethodField()
    clothName = serializers.SerializerMethodField()
    beamLength = serializers.SerializerMethodField()
    producedMeters = serializers.SerializerMethodField()
    remainingMeters = serializers.SerializerMethodField()

    def _get_active_loading(self, obj):
        # Iterate the prefetched `beam_loadings` (see LoomViewSet.queryset) instead of
        # calling .filter(), which bypasses the prefetch cache and hits the DB per loom.
        if not hasattr(obj, "_cached_active_loading"):
            obj._cached_active_loading = next(
                (
                    bl for bl in obj.beam_loadings.all()
                    if bl.status in ("Loaded", "In Production")
                ),
                None,
            )
        return obj._cached_active_loading

    def get_currentBeamId(self, obj):
        loading = self._get_active_loading(obj)
        return loading.beam.id if loading and loading.beam else None

    def get_currentBeamNo(self, obj):
        loading = self._get_active_loading(obj)
        return loading.beam.beam_number if loading and loading.beam else None

    def get_currentLoadingId(self, obj):
        loading = self._get_active_loading(obj)
        return loading.id if loading else None

    def get_currentSetNo(self, obj):
        loading = self._get_active_loading(obj)
        return loading.sizing_outcome.set_no if loading and loading.sizing_outcome else ""

    def get_currentBillNo(self, obj):
        loading = self._get_active_loading(obj)
        if loading and loading.sizing_outcome:
            return loading.sizing_outcome.bill_number or loading.sizing_outcome.set_bill or ""
        return ""

    def get_clothQuality(self, obj):
        loading = self._get_active_loading(obj)
        return loading.cloth_quality if loading else ""

    def get_clothName(self, obj):
        loading = self._get_active_loading(obj)
        if loading and loading.cloth_name:
            return loading.cloth_name.name
        return loading.cloth_quality if loading else ""

    def get_beamLength(self, obj):
        loading = self._get_active_loading(obj)
        if not loading:
            return 0.0
        beam = loading.beam
        so = loading.sizing_outcome
        if beam and beam.length:
            return float(beam.length)
        if loading.expected_length:
            return float(loading.expected_length)
        if so and so.set_length_meter:
            total_beams = so.total_beams or 1
            return round(float(so.set_length_meter) / float(total_beams), 2)
        return 0.0

    def get_producedMeters(self, obj):
        loading = self._get_active_loading(obj)
        if not loading:
            return 0.0
        if hasattr(obj, "_cached_produced_meters"):
            return obj._cached_produced_meters
        # Sum over prefetched relations in Python (no extra aggregate queries).
        patch_total = (
            sum((p.productive_length or 0) for p in loading.cloth_patches.all() if p.parent_patch_id is None)
            if hasattr(loading, "cloth_patches")
            else 0
        )
        prod_total = (
            sum((p.meters_produced or 0) for p in loading.productions.all())
            if hasattr(loading, "productions")
            else 0
        )
        total = max(float(patch_total or 0), float(prod_total or 0))
        obj._cached_produced_meters = round(float(total), 2)
        return obj._cached_produced_meters

    def get_remainingMeters(self, obj):
        total_len = self.get_beamLength(obj)
        produced = self.get_producedMeters(obj)
        if total_len <= 0:
            return 0.0
        return max(0.0, round(total_len - produced, 2))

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

    # ------------------------------------------------------------------ #
    # Validation
    # ------------------------------------------------------------------ #

    def validate_loomCode(self, value):  # noqa: N802
        loom_id = self.instance.id if self.instance else None
        if (
            Loom.objects
            .filter(loom_code__iexact=value)
            .exclude(id=loom_id)
            .exists()
        ):
            raise serializers.ValidationError(
                "A loom with this code already exists."
            )
        return value

    # ------------------------------------------------------------------ #
    # Create / Update  (auto-assign created_by / updated_by)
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
