from decimal import Decimal
from django.db import models
from django.conf import settings
from django.utils import timezone

from factory.bank_account.models import BankAccount, BankTransaction


class Expense(models.Model):
    class Category(models.TextChoices):
        BILLS = "Bills", "Bills"
        OIL_EXPENSE = "Oil Expense", "Oil Expense"
        STORE_EXPENSE = "Store Expense", "Store Expense"
        OTHER = "Other", "Other"

    class PaymentMethod(models.TextChoices):
        CASH = "Cash", "Cash"
        BANK_TRANSFER = "Bank Transfer", "Bank Transfer"
        CHEQUE = "Cheque", "Cheque"
        ONLINE = "Online", "Online"
        OTHER = "Other", "Other"

    title = models.CharField(
        max_length=255,
        help_text="Short description of the expense (e.g. Electricity Bill, Machine Oil, Store Parts)",
    )
    category = models.CharField(
        max_length=50,
        choices=Category.choices,
        default=Category.OTHER,
        db_index=True,
    )
    amount = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        help_text="Expense amount in PKR (must be > 0)",
    )
    date = models.DateField(default=timezone.localdate, db_index=True)

    payment_method = models.CharField(
        max_length=50,
        choices=PaymentMethod.choices,
        default=PaymentMethod.CASH,
    )
    bank_account = models.ForeignKey(
        BankAccount,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses",
        help_text="Optional bank account used to pay this expense",
    )
    bank_transaction = models.OneToOneField(
        BankTransaction,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expense_record",
        help_text="Auto-linked bank debit transaction if paid from a bank account",
    )

    paid_to = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Vendor, utility company, or person paid",
    )
    reference_number = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Bill number, receipt number, or voucher reference",
    )
    notes = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_expenses",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_expenses",
    )

    class Meta:
        ordering = ["-date", "-created_at"]
        verbose_name = "Expense"
        verbose_name_plural = "Expenses"

    def __str__(self):
        return f"{self.category} - {self.title} ({self.amount} on {self.date})"
