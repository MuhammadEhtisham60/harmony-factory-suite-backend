"""
Models for Cloth Production and Inventory.

Includes:
- ClothName: Master registry of cloth names/qualities.
- ClothPatch: Individual cloth patch/bundle produced on a loom from a mounted beam.
- ClothStock: Consolidated master stock record per ClothName (clean stock only).
- CleanClothStock: Clean cloth inventory classified from patches.
- DefectedClothStock: Defective cloth inventory classified from patches.
"""

from decimal import Decimal
from django.db import models
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import Max, Sum
from django.utils import timezone


class ClothName(models.Model):
    """
    Master list of cloth names / fabric quality specifications.
    Enforces normalized whitespace and case-insensitive uniqueness.
    """
    name = models.CharField(
        max_length=150,
        unique=True,
        help_text="Cloth name / quality title (e.g. Cotton 40/40, Poplin 60/60)"
    )

    warp_count = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Warp yarn count (e.g. 40/1, 20/1)"
    )

    weft_count = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Weft yarn count (e.g. 40/1, 20/1)"
    )

    reed_count = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Reed count / dents per inch"
    )

    pick_count = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Pick count / PPI"
    )

    reed_width = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Reed width in inches"
    )

    description = models.TextField(
        blank=True,
        default="",
        help_text="Optional description, construction details, or remarks"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_cloth_names"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_cloth_names"
    )

    class Meta:
        ordering = ["name"]
        verbose_name = "Cloth Name"
        verbose_name_plural = "Cloth Names"

    def clean(self):
        super().clean()
        if self.name:
            self.name = self.name.strip()
            qs = ClothName.objects.filter(name__iexact=self.name)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError({"name": ["Cloth name with this name already exists (case-insensitive)."]})
        if self.warp_count:
            self.warp_count = self.warp_count.strip()
        if self.weft_count:
            self.weft_count = self.weft_count.strip()

    def save(self, *args, **kwargs):
        if self.name:
            self.name = self.name.strip()
        if self.warp_count:
            self.warp_count = self.warp_count.strip()
        if self.weft_count:
            self.weft_count = self.weft_count.strip()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class ClothPatch(models.Model):
    """
    Individual cloth patch/bundle removed from a Loom.
    Bound to the exact BeamLoading production cycle, Beam, and Loom.
    Preserved permanently as historical production record.
    """
    class StatusChoices(models.TextChoices):
        IN_STOCK = "In Stock", "In Stock"
        SOLD = "Sold", "Sold"
        SPLIT = "Split", "Split"

    parent_patch = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="split_children",
        help_text="Parent patch when this roll was created by splitting a larger patch"
    )

    loom = models.ForeignKey(
        "factory.Loom",
        on_delete=models.PROTECT,
        related_name="cloth_patches",
        help_text="Loom where this patch was woven"
    )

    beam = models.ForeignKey(
        "factory.Beam",
        on_delete=models.PROTECT,
        related_name="cloth_patches",
        help_text="Warp beam installed when patch was woven"
    )

    beam_loading = models.ForeignKey(
        "factory.BeamLoading",
        on_delete=models.PROTECT,
        related_name="cloth_patches",
        help_text="Specific beam-loading production cycle"
    )

    patch_number = models.CharField(
        max_length=100,
        unique=True,
        help_text="Unique patch identifier (e.g. PATCH-2026-0001)"
    )

    serial_number = models.PositiveIntegerField(
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        help_text="Unique sequential cut patch number across all patches (1, 2, 3, ...)"
    )

    cloth_name = models.ForeignKey(
        ClothName,
        on_delete=models.PROTECT,
        related_name="cloth_patches",
        help_text="Cloth name / quality master reference"
    )

    patch_date = models.DateField(
        help_text="Date patch was cut and removed from loom"
    )

    bundle_count = models.PositiveIntegerField(
        default=1,
        help_text="Number of bundles/rolls in this patch"
    )

    productive_length = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        help_text="Measured actual cloth length for that patch in meters"
    )

    weft_yarn_rate_per_lb = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Daily rate of weft yarn per lb (Rs./lb) applied at the time of cut patch"
    )

    weft_weight_per_meter = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Wazan of weft per meter (lb/m) = ((Pick * Arz) / Knot) * 0.00062 * 2.2046"
    )

    weft_rate_per_meter = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Calculated weft rate per meter (Rs./m) = weft_weight_per_meter * weft_yarn_rate_per_lb"
    )

    weft_cost = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Weft cost added to this cut patch (Rs.) = weft_rate_per_meter * productive_length"
    )

    lakhai_cost_per_meter = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Lakhai / drawing cost per meter (Rs./m) applied at the time of cut patch"
    )

    warping_sizing_cost_per_meter = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Warping / sizing cost per meter (Rs./m) applied at the time of cut patch"
    )

    warp_rate_per_meter = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Warp rate per meter (Rs./m) applied at the time of cut patch"
    )

    status = models.CharField(
        max_length=30,
        choices=StatusChoices.choices,
        default=StatusChoices.IN_STOCK,
        db_index=True,
        help_text="Dispatch/sale status of this cloth patch (In Stock, Sold, or Split)"
    )

    sample_length = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Total cloth length removed as sample(s); remaining usable cloth bears full cost"
    )

    total_cost_override = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Proportional total cost inherited from parent patch on split"
    )

    remarks = models.TextField(
        blank=True,
        default="",
        help_text="Operator notes or quality observations"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_cloth_patches"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_cloth_patches"
    )

    class Meta:
        ordering = ["-patch_date", "-id"]
        verbose_name = "Cloth Patch"
        verbose_name_plural = "Cloth Patches"
        indexes = [
            models.Index(fields=["patch_number"], name="factory_cp_patch_no_idx"),
            models.Index(fields=["beam_loading"], name="factory_cp_bl_idx"),
            models.Index(fields=["cloth_name"], name="factory_cp_cn_idx"),
            models.Index(fields=["patch_date"], name="factory_cp_date_idx"),
        ]

    def save(self, *args, **kwargs):
        if self.serial_number is None:
            max_serial = ClothPatch.objects.aggregate(m=Max("serial_number"))["m"] or 0
            self.serial_number = max_serial + 1
        super().save(*args, **kwargs)

    def __str__(self):
        cloth_title = self.cloth_name.name if self.cloth_name else "Unknown"
        return f"Patch #{self.patch_number} ({cloth_title}) - {self.productive_length}m"

    @property
    def clean_allocated_length(self):
        total = self.clean_stocks.aggregate(s=Sum("total_length"))["s"]
        return total if total is not None else Decimal("0.000000")

    @property
    def defected_allocated_length(self):
        total = self.defected_stocks.aggregate(s=Sum("total_length"))["s"]
        return total if total is not None else Decimal("0.000000")

    @property
    def classified_length(self):
        return (
            self.clean_allocated_length
            + self.defected_allocated_length
            + Decimal(str(self.sample_length or 0))
        )

    @property
    def usable_length(self):
        rem = (
            Decimal(str(self.productive_length or 0))
            - self.defected_allocated_length
            - Decimal(str(self.sample_length or 0))
        )
        return rem if rem > Decimal("0") else Decimal("0.000000")

    @property
    def unallocated_length(self):
        rem = Decimal(str(self.productive_length or 0)) - self.classified_length
        return rem if rem > Decimal("0") else Decimal("0.000000")


class ClothStock(models.Model):
    """
    Consolidated master stock record per ClothName.
    total_length represents CLEAN STOCK ONLY.
    Defective stock is calculated separately.
    """
    cloth_name = models.OneToOneField(
        ClothName,
        on_delete=models.PROTECT,
        related_name="stock",
        help_text="Target cloth name master reference"
    )

    total_length = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Total clean stock length in meters (Clean stock only; never includes defected stock)"
    )

    total_stock_cost = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Cumulative total cost (Rs.) of all clean fabric currently in stock"
    )

    average_cost_per_meter = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Weighted average cost per meter = total_stock_cost / total_length"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_cloth_stocks"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_cloth_stocks"
    )

    class Meta:
        ordering = ["cloth_name__name"]
        verbose_name = "Cloth Stock"
        verbose_name_plural = "Cloth Stocks"

    def __str__(self):
        cloth_title = self.cloth_name.name if self.cloth_name else "Unknown"
        return f"{cloth_title} Stock ({self.total_length}m clean)"


class CleanClothStock(models.Model):
    """
    Individual clean-stock records linked to originating patches.
    total_length must be strictly positive.
    The sum of clean + defected lengths for a patch cannot exceed productive_length.
    """
    cloth_stock = models.ForeignKey(
        ClothStock,
        on_delete=models.PROTECT,
        related_name="clean_records",
        help_text="Consolidated master cloth stock"
    )

    cloth_patch = models.ForeignKey(
        ClothPatch,
        on_delete=models.PROTECT,
        related_name="clean_stocks",
        help_text="Originating cloth patch"
    )

    total_length = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        help_text="Clean cloth length in meters (> 0)"
    )

    unit_cost_per_meter = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Production set cost per meter (Rs./m) applied to this stock-in record"
    )

    total_cost = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Total cost contribution (Rs.) of this stock record = total_length * unit_cost_per_meter"
    )

    stock_date = models.DateField(
        help_text="Stock classification date"
    )

    remarks = models.TextField(
        blank=True,
        default="",
        help_text="Inspection or allocation remarks"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_clean_cloth_stocks"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_clean_cloth_stocks"
    )

    class Meta:
        ordering = ["-stock_date", "-id"]
        verbose_name = "Clean Cloth Stock"
        verbose_name_plural = "Clean Cloth Stocks"
        indexes = [
            models.Index(fields=["cloth_stock", "stock_date"], name="factory_ccs_stock_dt_idx"),
            models.Index(fields=["cloth_patch"], name="factory_ccs_patch_idx"),
        ]

    def __str__(self):
        patch_no = self.cloth_patch.patch_number if self.cloth_patch else "N/A"
        return f"Clean Stock #{self.id} for Patch {patch_no} ({self.total_length}m)"


class DefectedClothStock(models.Model):
    """
    Individual defective-stock records linked to originating patches.
    total_length must be strictly positive.
    The sum of clean + defected lengths for a patch cannot exceed productive_length.
    """
    cloth_stock = models.ForeignKey(
        ClothStock,
        on_delete=models.PROTECT,
        related_name="defected_records",
        help_text="Consolidated master cloth stock"
    )

    cloth_patch = models.ForeignKey(
        ClothPatch,
        on_delete=models.PROTECT,
        related_name="defected_stocks",
        help_text="Originating cloth patch"
    )

    defect_type = models.CharField(
        max_length=150,
        help_text="Type of defect (e.g. Oil Stain, Warp Break, Slub, Hole, Mispick, Broken Ends)"
    )

    defect_description = models.TextField(
        blank=True,
        default="",
        help_text="Detailed description of defect"
    )

    total_length = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        help_text="Defective cloth length in meters (> 0)"
    )

    stock_date = models.DateField(
        help_text="Defect classification date"
    )

    remarks = models.TextField(
        blank=True,
        default="",
        help_text="Inspection or allocation remarks"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_defected_cloth_stocks"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_defected_cloth_stocks"
    )

    class Meta:
        ordering = ["-stock_date", "-id"]
        verbose_name = "Defected Cloth Stock"
        verbose_name_plural = "Defected Cloth Stocks"
        indexes = [
            models.Index(fields=["cloth_stock", "stock_date"], name="factory_dcs_stock_dt_idx"),
            models.Index(fields=["cloth_patch"], name="factory_dcs_patch_idx"),
            models.Index(fields=["defect_type"], name="factory_dcs_type_idx"),
        ]

    def __str__(self):
        patch_no = self.cloth_patch.patch_number if self.cloth_patch else "N/A"
        return f"Defect #{self.id} ({self.defect_type}) for Patch {patch_no} ({self.total_length}m)"


class ClothOutgoing(models.Model):
    """
    Records an outgoing cloth dispatch / sale gate pass for a specific Cloth Quality,
    linking one or more ClothPatch rolls (Thans) and marking each selected patch as Sold.
    """
    class PaymentTypeChoices(models.TextChoices):
        CASH = "Cash", "Cash"
        CREDIT = "Credit", "Credit"

    outgoing_number = models.CharField(
        max_length=60,
        unique=True,
        blank=True,
        db_index=True,
        help_text="Unique outgoing dispatch / receipt identifier (e.g. OUT-2026-0001)"
    )

    cloth_name = models.ForeignKey(
        ClothName,
        on_delete=models.PROTECT,
        related_name="cloth_outgoings",
        help_text="Cloth quality / fabric specification dispatched"
    )

    customer = models.ForeignKey(
        "factory.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cloth_outgoings",
        help_text="Optional buyer / customer receiving the cloth dispatch"
    )

    outgoing_date = models.DateField(
        default=timezone.localdate,
        db_index=True,
        help_text="Date of cloth dispatch"
    )

    no_of_patches = models.PositiveIntegerField(
        default=0,
        help_text="Number of cloth patches / thans included in this dispatch"
    )

    total_meters = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Total meters of cloth dispatched across selected patches"
    )

    rate_per_meter = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Optional sale rate per meter (Rs./m)"
    )

    total_amount = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Total outgoing sale value (Rs.) = total_meters * rate_per_meter"
    )

    payment_type = models.CharField(
        max_length=20,
        choices=PaymentTypeChoices.choices,
        default=PaymentTypeChoices.CASH,
        db_index=True,
        help_text="Sale payment mode: Cash or Credit"
    )

    credit_days = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Credit period in days after which payment is due (when sold on Credit)"
    )

    due_date = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Payment due date for Credit dispatches (outgoing_date + credit_days)"
    )

    cloth_sale = models.OneToOneField(
        "factory.ClothSale",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cloth_outgoing",
        help_text="Linked ClothSale ledger entry posted to Customer Ledger"
    )

    vehicle_no = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Optional transport vehicle / bilty reference"
    )

    remarks = models.TextField(
        blank=True,
        default="",
        help_text="Dispatch notes or gate pass remarks"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_cloth_outgoings"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_cloth_outgoings"
    )

    class Meta:
        ordering = ["-outgoing_date", "-id"]
        verbose_name = "Cloth Outgoing"
        verbose_name_plural = "Cloth Outgoings"
        indexes = [
            models.Index(fields=["cloth_name", "outgoing_date"], name="factory_co_cn_date_idx"),
            models.Index(fields=["outgoing_number"], name="factory_co_out_no_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self.outgoing_number:
            year = timezone.localdate().year
            last_obj = ClothOutgoing.objects.order_by("-id").first()
            next_id = (last_obj.id + 1) if last_obj else 1
            candidate = f"OUT-{year}-{next_id:04d}"
            while ClothOutgoing.objects.filter(outgoing_number=candidate).exists():
                next_id += 1
                candidate = f"OUT-{year}-{next_id:04d}"
            self.outgoing_number = candidate
        super().save(*args, **kwargs)

    def __str__(self):
        q_name = self.cloth_name.name if self.cloth_name else "Cloth"
        return f"{self.outgoing_number} - {q_name} ({self.no_of_patches} Patches / {self.total_meters}m)"


class ClothOutgoingItem(models.Model):
    """
    Individual ClothPatch / Than line item included in a ClothOutgoing receipt.
    Preserves a full snapshot for printing the Than List receipt.
    """
    outgoing = models.ForeignKey(
        ClothOutgoing,
        on_delete=models.CASCADE,
        related_name="items",
        help_text="Parent cloth outgoing dispatch"
    )

    cloth_patch = models.ForeignKey(
        ClothPatch,
        on_delete=models.PROTECT,
        related_name="outgoing_items",
        help_text="Sold / dispatched cloth patch"
    )

    than_number = models.PositiveIntegerField(
        default=1,
        help_text="Sequential Than number in this dispatch list"
    )

    patch_number = models.CharField(
        max_length=100,
        help_text="Snapshot of patch identifier"
    )

    set_no = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Snapshot of sizing set number"
    )

    loom_code = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="Snapshot of loom code"
    )

    beam_number = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Snapshot of warp beam number"
    )

    patch_date = models.DateField(
        null=True,
        blank=True,
        help_text="Original cut patch date"
    )

    meters = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        help_text="Meters dispatched for this Than"
    )

    unit_cost_per_meter = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Effective clean cost per meter at dispatch time"
    )

    total_cost = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Effective cost contribution for this Than"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["than_number", "id"]
        verbose_name = "Cloth Outgoing Item"
        verbose_name_plural = "Cloth Outgoing Items"
        unique_together = [("outgoing", "cloth_patch")]

    def __str__(self):
        return f"Than #{self.than_number} - {self.patch_number} ({self.meters}m)"


class ClothPatchSample(models.Model):
    """
    Audit log for sample cloth removed from a ClothPatch.
    Remaining usable cloth on the patch bears the full original production cost.
    """
    cloth_patch = models.ForeignKey(
        ClothPatch,
        on_delete=models.CASCADE,
        related_name="sample_records",
        help_text="Cloth patch from which the sample was taken"
    )
    sample_length = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        help_text="Sample cloth length removed in meters"
    )
    sample_date = models.DateField(
        default=timezone.localdate,
        help_text="Date sample was taken"
    )
    recipient = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="Buyer, QC lab, or party receiving the sample"
    )
    remarks = models.TextField(
        blank=True,
        default="",
        help_text="Notes or reason for taking sample"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_cloth_patch_samples"
    )

    class Meta:
        ordering = ["-sample_date", "-id"]
        verbose_name = "Cloth Patch Sample"
        verbose_name_plural = "Cloth Patch Samples"

    def __str__(self):
        return f"Sample {self.sample_length}m from {self.cloth_patch.patch_number}"


