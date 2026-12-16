"""
Sizing model for the Yarn module.
Represents a sizing unit/party that yarn can be sent to.
"""

from decimal import Decimal
from django.db import models
from django.conf import settings


class Sizing(models.Model):
    """
    A sizing unit or party that receives yarn for the sizing process.
    Referenced from YarnOutcome when outcome_type == 'Sizing'.
    """

    class StatusChoices(models.TextChoices):
        ACTIVE = "Active", "Active"
        INACTIVE = "Inactive", "Inactive"

    sizing_name = models.CharField(max_length=255)

    contact_person = models.CharField(
        max_length=255,
        blank=True,
        default=""
    )

    phone_no = models.CharField(
        max_length=50,
        blank=True,
        default=""
    )

    email = models.EmailField(
        blank=True,
        default=""
    )

    address = models.TextField(
        blank=True,
        default=""
    )

    status = models.CharField(
        max_length=50,
        choices=StatusChoices.choices,
        default=StatusChoices.ACTIVE
    )

    notes = models.TextField(
        blank=True,
        default=""
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_sizings"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_sizings"
    )

    class Meta:
        ordering = ["sizing_name"]
        verbose_name = "Sizing"
        verbose_name_plural = "Sizings"

    def __str__(self):
        return self.sizing_name


class SizingOutcome(models.Model):
    """
    Represents the return of a Set from Sizing: "What Set came back from Sizing?"
    Maintains all sizing set specifications, yarn usage, and shortage metrics.
    Can be loaded onto multiple existing Beams via BeamLoading.
    """
    yarn_outcome = models.ForeignKey(
        "factory.YarnOutcome",
        on_delete=models.PROTECT,
        related_name="sizing_outcomes"
    )

    set_bill = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Set bill / invoice number"
    )

    bill_number = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Bill number for the sizing/warping outcome"
    )

    bill_receipt = models.FileField(
        upload_to="sizing_outcome_receipts/",
        null=True,
        blank=True,
        help_text="Optional bill receipt photo or PDF"
    )

    # ── Waste Material ────────────────────────────────────────────────────
    gule_bags = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0.0000"),
        blank=True,
        help_text="Number of gule bags"
    )
    gule_bags_weight = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0.0000"),
        blank=True,
        help_text="Weight of gule bags (kg)"
    )
    empty_bags = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0.0000"),
        blank=True,
        help_text="Number of empty bags"
    )
    paper_bags = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0.0000"),
        blank=True,
        help_text="Number of paper bags"
    )
    waste_bags = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0.0000"),
        blank=True,
        help_text="Number of waste bags"
    )
    waste_bags_weight = models.DecimalField(
        max_digits=15,
        decimal_places=4,
        default=Decimal("0.0000"),
        blank=True,
        help_text="Weight of waste bags (kg)"
    )

    outcome_date = models.DateField()

    set_no = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Sizing Set Number"
    )

    sizing_name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Name of the Sizing Unit"
    )

    total_bags_on_sizing = models.PositiveIntegerField(
        default=0,
        help_text="Total bags sent/processed on sizing"
    )

    bag_packing_cone = models.PositiveIntegerField(
        default=0,
        help_text="Packing cones per bag"
    )

    total_cones = models.PositiveIntegerField(
        default=0,
        help_text="Total cones on sizing"
    )

    b_grade_cones = models.PositiveIntegerField(
        default=0,
        help_text="Total B-grade cones on sizing or warping outcome set"
    )

    consumed_b_grade_cones = models.PositiveIntegerField(
        default=0,
        help_text="Consumed / Lagat B-grade cones on sizing or warping set"
    )

    return_b_grade_cones = models.PositiveIntegerField(
        default=0,
        help_text="Returned B-grade cones back to yarn intake/stock"
    )

    remaining_b_grade_cones = models.PositiveIntegerField(
        default=0,
        help_text="Remaining B-grade cones kept at warping/sizing mill"
    )

    remaining_bags_on_sizing_stock = models.PositiveIntegerField(
        default=0,
        help_text="Remaining bags on sizing stock"
    )

    remaining_cones_on_sizing_stock = models.PositiveIntegerField(
        default=0,
        help_text="Remaining cones on sizing stock"
    )

    merged_sizing_bags = models.PositiveIntegerField(
        default=0,
        help_text="Bags merged from previous sizing stock into this set"
    )

    merged_sizing_cones = models.PositiveIntegerField(
        default=0,
        help_text="Cones merged from previous sizing stock into this set"
    )

    merged_b_grade_cones = models.PositiveIntegerField(
        default=0,
        null=True,
        blank=True,
        help_text="B-grade cones merged from previous set balance into this set"
    )

    merged_from_set_nos = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Set numbers whose balance was merged into this set"
    )

    return_bags = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Bags returned from sizing back to yarn intake/stock"
    )

    return_cones = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Cones returned from sizing back to yarn intake/stock"
    )

    one_empty_cone_weight = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        blank=True,
        help_text="Tare weight of one empty cone (kg)"
    )

    return_cones_weight_with_yarn = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        blank=True,
        help_text="Gross weight of returned cones with yarn (kg)"
    )

    return_cones_weight_without_yarn = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        blank=True,
        help_text="Tare weight of returned cones without yarn (kg)"
    )

    returned_cones_yarn_weight_kg = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        blank=True,
        help_text="Net yarn weight on returned cones (kg)"
    )

    returned_cones_yarn_weight_lb = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=Decimal("0.000000"),
        blank=True,
        help_text="Net yarn weight on returned cones (lb)"
    )

    return_price = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        blank=True,
        help_text="Merged return price of returned bags and cones (Rs)"
    )

    lagat_bags = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=0,
        help_text="Lagat in bags"
    )

    lagat_cones = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        default=0,
        help_text="Lagat in cones"
    )

    brand = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="Yarn Brand / Mill"
    )

    width = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Fabric / Reed width in inches"
    )

    set_length_meter = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Set length in meters"
    )

    set_length_gaz = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Set length in gaz (yards)"
    )

    total_tarr = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Total ends / Tarr count"
    )

    yarn_beam = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Yarn beam count / identifier"
    )

    back_beam = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Back beam count / identifier"
    )

    count = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Yarn Count (e.g. 20/1, 40/1)"
    )

    total_set_lumbai = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Total set length / lumbai"
    )

    total_set_shortage = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Total set shortage"
    )

    rate_per_kg = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        default=0,
        help_text="Rate per KG for sizing"
    )

    net_weight_kg = models.DecimalField(
        max_digits=15,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Net weight in KG"
    )

    total_rate = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Total rate of net weight (net_weight_kg * rate_per_kg)"
    )

    class PaymentStatusChoices(models.TextChoices):
        UNPAID = "Unpaid", "Unpaid"
        PARTIALLY_PAID = "Partially Paid", "Partially Paid"
        PAID = "Paid", "Paid"

    amount_paid = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Amount paid for sizing charges"
    )

    amount_due = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=Decimal("0.000000"),
        help_text="Amount due for sizing charges (total_rate - amount_paid)"
    )

    payment_status = models.CharField(
        max_length=30,
        choices=PaymentStatusChoices.choices,
        default=PaymentStatusChoices.UNPAID,
        help_text="Payment status: Unpaid, Partially Paid, Paid"
    )

    remarks = models.TextField(
        blank=True,
        default=""
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_sizing_outcomes"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_sizing_outcomes"
    )

    class Meta:
        ordering = ["-outcome_date", "-id"]
        verbose_name = "Sizing Outcome"
        verbose_name_plural = "Sizing Outcomes"
        indexes = [
            models.Index(fields=["-outcome_date"], name="factory_so_date_idx"),
            models.Index(fields=["set_no"], name="factory_so_setno_idx"),
        ]

    def __init__(self, *args, **kwargs):
        # Backward compatibility: resolve yarn_outcome from legacy sizing kwargs if provided
        sizing = kwargs.pop("sizing", None)
        if sizing and "yarn_outcome" not in kwargs:
            from factory.yarn.yarn_intake.models import YarnIntake, Supplier, YarnOutcome
            from django.utils import timezone
            yo = getattr(sizing, "yarn_outcomes", None)
            yo_inst = yo.filter(outcome_type=YarnOutcome.OutcomeTypeChoices.SIZING).first() if yo else None
            if not yo_inst:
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
                        intake_date=kwargs.get("outcome_date") or timezone.now().date(),
                    )
                yo_inst = YarnOutcome.objects.create(
                    yarn_intake=intake,
                    outcome_type=YarnOutcome.OutcomeTypeChoices.SIZING,
                    sizing=sizing,
                    outcome_bags=0,
                    outcome_weight_per_bag_kg=0,
                    outcome_date=kwargs.get("outcome_date") or timezone.now().date(),
                )
            kwargs["yarn_outcome"] = yo_inst
        super().__init__(*args, **kwargs)

    def __str__(self):
        set_str = f" Set #{self.set_no}" if self.set_no else ""
        bill_str = f" Bill #{self.set_bill}" if self.set_bill else ""
        s_name = self.sizing_name
        if not s_name and self.yarn_outcome and hasattr(self.yarn_outcome, "sizing") and self.yarn_outcome.sizing:
            s_name = self.yarn_outcome.sizing.sizing_name
        return f"Sizing Outcome #{self.id}{set_str}{bill_str} ({s_name or 'N/A'})"

    @classmethod
    def generate_next_set_no(cls):
        """
        Auto-generates sequential set identifiers like SET-001, SET-002, ...
        Finds the highest existing numeric suffix matching SET-<number>
        and returns the next 3-digit zero-padded set number.
        """
        import re
        existing = cls.objects.filter(set_no__istartswith="SET-").values_list("set_no", flat=True)
        max_num = 0
        for val in existing:
            match = re.match(r"^SET-(\d+)$", str(val).strip(), re.IGNORECASE)
            if match:
                try:
                    num = int(match.group(1))
                    if num > max_num:
                        max_num = num
                except ValueError:
                    pass
        next_num = max_num + 1
        candidate = f"SET-{next_num:03d}"
        while cls.objects.filter(set_no__iexact=candidate).exists():
            next_num += 1
            candidate = f"SET-{next_num:03d}"
        return candidate

    def save(self, *args, **kwargs):
        if not self.set_no or not str(self.set_no).strip():
            self.set_no = self.generate_next_set_no()
        if self.yarn_outcome_id:
            yo = getattr(self, "yarn_outcome", None)
            if yo:
                if not self.sizing_name and getattr(yo, "sizing", None):
                    self.sizing_name = yo.sizing.sizing_name
                if not self.total_bags_on_sizing:
                    self.total_bags_on_sizing = getattr(yo, "total_set_bags", yo.outcome_bags)
                if not self.b_grade_cones and getattr(yo, "b_grade_cones", 0):
                    self.b_grade_cones = yo.b_grade_cones
                if not self.merged_sizing_bags and getattr(yo, "merged_sizing_bags", 0):
                    self.merged_sizing_bags = yo.merged_sizing_bags
                if not self.merged_sizing_cones and getattr(yo, "merged_sizing_cones", 0):
                    self.merged_sizing_cones = yo.merged_sizing_cones
                if not self.merged_b_grade_cones and getattr(yo, "merged_b_grade_cones", 0):
                    self.merged_b_grade_cones = yo.merged_b_grade_cones
                if not self.merged_from_set_nos and hasattr(yo, "merged_from_sizing_outcomes") and yo.merged_from_sizing_outcomes.exists():
                    set_nos = [s.set_no or f"SET-{s.id}" for s in yo.merged_from_sizing_outcomes.all()]
                    self.merged_from_set_nos = ", ".join(dict.fromkeys(set_nos))
        if not self.total_cones and self.total_bags_on_sizing and self.bag_packing_cone:
            self.total_cones = (self.total_bags_on_sizing * self.bag_packing_cone) + (self.merged_sizing_cones or 0)
        if self.b_grade_cones is not None:
            self.return_b_grade_cones = max(0, (self.b_grade_cones or 0) - (self.consumed_b_grade_cones or 0) - (self.remaining_b_grade_cones or 0))
        if (
            self.total_rate is None
            and self.rate_per_kg is not None
            and self.net_weight_kg is not None
            and Decimal(str(self.rate_per_kg)) > Decimal("0")
            and Decimal(str(self.net_weight_kg)) > Decimal("0")
        ):
            self.total_rate = Decimal(str(self.rate_per_kg)) * Decimal(str(self.net_weight_kg))

        # Calculate amount_due and payment_status preserving full precision
        total = self.total_rate if self.total_rate is not None else Decimal("0.000000")
        paid = self.amount_paid if self.amount_paid is not None else Decimal("0.000000")

        if total > Decimal("0.000000"):
            if paid >= total:
                self.amount_due = Decimal("0.000000")
                self.payment_status = self.PaymentStatusChoices.PAID
            elif paid > Decimal("0.000000"):
                self.amount_due = total - paid
                self.payment_status = self.PaymentStatusChoices.PARTIALLY_PAID
            else:
                self.amount_due = total
                self.payment_status = self.PaymentStatusChoices.UNPAID
        else:
            if paid > Decimal("0.000000"):
                self.amount_due = Decimal("0.000000")
                self.payment_status = self.PaymentStatusChoices.PAID
            else:
                self.amount_due = Decimal("0.000000")
                if not self.payment_status:
                    self.payment_status = self.PaymentStatusChoices.UNPAID

        super().save(*args, **kwargs)
        if self.yarn_outcome_id:
            from factory.yarn.sizing.services import (
                sync_sizing_outcome_to_intake,
                sync_sizing_outcome_to_b_grade_stock,
                sync_yarn_outcome_status,
            )
            sync_sizing_outcome_to_intake(self)
            sync_sizing_outcome_to_b_grade_stock(self)
            sync_yarn_outcome_status(self.yarn_outcome)

    def delete(self, *args, **kwargs):
        yo = self.yarn_outcome
        super().delete(*args, **kwargs)
        if yo:
            from factory.yarn.sizing.services import (
                sync_sizing_outcome_to_intake,
                sync_sizing_outcome_to_b_grade_stock,
                sync_yarn_outcome_status,
            )
            sync_sizing_outcome_to_intake(yo)
            sync_sizing_outcome_to_b_grade_stock(yo)
            sync_yarn_outcome_status(yo)

    @property
    def sizing(self):
        """Backward compatibility property returning the linked Sizing instance via yarn_outcome."""
        return self.yarn_outcome.sizing if self.yarn_outcome else None

    @property
    def sizing_id(self):
        """Backward compatibility property returning the sizing ID via yarn_outcome."""
        return self.yarn_outcome.sizing_id if self.yarn_outcome else None

    @property
    def total_beams(self):
        # Return count of distinct physical beams assigned to this sizing set
        if self.yarn_outcome_id:
            from factory.beam.models import Beam
            count = Beam.objects.filter(sizing_assignments__yarn_outcome_id=self.yarn_outcome_id).distinct().count()
            if count > 0:
                return count
        if self.pk and hasattr(self, "beam_loadings") and self.beam_loadings.exists():
            return self.beam_loadings.values("beam_id").distinct().count()
        return 0



class SizingBeamAssignment(models.Model):
    """
    Junction and history record connecting an existing Beam to a YarnOutcome.
    Maintains complete audit history of all sizing cycles a physical Beam undergoes.
    A Beam can only have one active (ASSIGNED or IN_USE) assignment at any given time.
    """

    class StatusChoices(models.TextChoices):
        ASSIGNED = "ASSIGNED", "Assigned"
        IN_USE = "IN_USE", "In Use"
        RECEIVED = "RECEIVED", "Received"
        COMPLETED = "COMPLETED", "Completed"
        RELEASED = "RELEASED", "Released"

    yarn_outcome = models.ForeignKey(
        "factory.YarnOutcome",
        on_delete=models.PROTECT,
        related_name="beam_assignments"
    )

    beam = models.ManyToManyField(
        "factory.Beam",
        blank=True,
        related_name="sizing_assignments"
    )

    beam_yarn_length = models.JSONField(
        default=dict,
        blank=True
    )

    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.ASSIGNED
    )

    assigned_at = models.DateTimeField(
        auto_now_add=True
    )

    released_at = models.DateTimeField(
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_sizing_beam_assignments"
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_sizing_beam_assignments"
    )

    class Meta:
        ordering = ["-assigned_at", "-id"]
        verbose_name = "Sizing Beam Assignment"
        verbose_name_plural = "Sizing Beam Assignments"
        indexes = [
            models.Index(
                fields=["yarn_outcome", "status"],
                name="factory_sba_yo_stat_idx"
            ),
        ]

    def __init__(self, *args, **kwargs):
        self._initial_beams = kwargs.pop("beam", None)
        if self._initial_beams is None:
            self._initial_beams = kwargs.pop("beams", None)
        sizing_outcome = kwargs.pop("sizing_outcome", None)
        if sizing_outcome and "yarn_outcome" not in kwargs:
            yo = getattr(sizing_outcome, "yarn_outcome", None)
            if not yo and hasattr(sizing_outcome, "sizing") and sizing_outcome.sizing:
                yo = sizing_outcome.sizing.yarn_outcomes.filter(outcome_type="Sizing").first()
            if yo:
                kwargs["yarn_outcome"] = yo
        super().__init__(*args, **kwargs)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if hasattr(self, "_initial_beams") and self._initial_beams is not None:
            beams_to_add = self._initial_beams
            if not hasattr(beams_to_add, "__iter__") or isinstance(beams_to_add, (str, bytes)):
                beams_to_add = [beams_to_add]
            # If active status, verify none of the beams are already in an active assignment
            if self.status in [self.StatusChoices.ASSIGNED, self.StatusChoices.IN_USE]:
                for b in beams_to_add:
                    b_id = getattr(b, "id", b)
                    if b_id:
                        already_active = SizingBeamAssignment.objects.filter(
                            beam__id=b_id,
                            status__in=[self.StatusChoices.ASSIGNED, self.StatusChoices.IN_USE],
                        ).exclude(id=self.id).exists()
                        if already_active:
                            from django.db import IntegrityError
                            raise IntegrityError(f"Beam {b_id} is already in an active sizing assignment.")
            self.beam.set(beams_to_add)
            self._initial_beams = None

    def __str__(self):
        b_count = self.beam.count() if self.id else 0
        return f"Assignment #{self.id}: {b_count} beam(s) -> YarnOutcome #{self.yarn_outcome_id} ({self.status})"

    def get_beam_yarn_length(self, beam_id):
        if not self.beam_yarn_length or not isinstance(self.beam_yarn_length, dict):
            return None
        key_str = str(beam_id)
        if key_str in self.beam_yarn_length:
            return self.beam_yarn_length[key_str]
        if isinstance(beam_id, int) and beam_id in self.beam_yarn_length:
            return self.beam_yarn_length[beam_id]
        return None

    @property
    def beams(self):
        return self.beam

    @property
    def beam_id(self):
        first_b = self.beam.first() if self.id else None
        return first_b.id if first_b else None

    @property
    def beam_ids(self):
        return list(self.beam.values_list("id", flat=True)) if self.id else []

    @property
    def is_active(self):
        return self.status in [
            self.StatusChoices.ASSIGNED,
            self.StatusChoices.IN_USE,
            self.StatusChoices.RECEIVED,
        ]

    @property
    def sizing_outcome(self):
        if self.yarn_outcome:
            return self.yarn_outcome.sizing_outcomes.first()
        return None

    @property
    def sizing_outcome_id(self):
        so = self.sizing_outcome
        return so.id if so else None


