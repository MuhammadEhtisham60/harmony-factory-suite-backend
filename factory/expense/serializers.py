"""
Serializers for Factory Expenses.
Supports camelCase and snake_case interop.
"""

from decimal import Decimal
from django.db import transaction
from rest_framework import serializers

from factory.bank_account.models import BankAccount, BankTransaction
from .models import Expense


PAYMENT_METHOD_TO_BANK_METHOD = {
    Expense.PaymentMethod.BANK_TRANSFER: BankTransaction.PaymentMethod.ONLINE_TRANSFER,
    Expense.PaymentMethod.CHEQUE: BankTransaction.PaymentMethod.CHEQUE,
    Expense.PaymentMethod.ONLINE: BankTransaction.PaymentMethod.ONLINE_TRANSFER,
    Expense.PaymentMethod.OTHER: BankTransaction.PaymentMethod.OTHER,
}


class ExpenseSerializer(serializers.ModelSerializer):
    paymentMethod = serializers.CharField(source="payment_method", required=False)
    bankAccount = serializers.PrimaryKeyRelatedField(
        source="bank_account",
        queryset=BankAccount.objects.all(),
        required=False,
        allow_null=True,
    )
    bankAccountId = serializers.IntegerField(source="bank_account_id", read_only=True)
    bankAccountName = serializers.SerializerMethodField()
    bankTransactionId = serializers.IntegerField(source="bank_transaction_id", read_only=True)
    paidTo = serializers.CharField(source="paid_to", required=False, allow_blank=True)
    referenceNumber = serializers.CharField(source="reference_number", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    createdBy = serializers.SerializerMethodField()
    updatedBy = serializers.SerializerMethodField()

    class Meta:
        model = Expense
        fields = [
            "id",
            "title",
            "category",
            "amount",
            "date",
            "payment_method",
            "paymentMethod",
            "bank_account",
            "bankAccount",
            "bankAccountId",
            "bankAccountName",
            "bank_transaction",
            "bankTransactionId",
            "paid_to",
            "paidTo",
            "reference_number",
            "referenceNumber",
            "notes",
            "created_at",
            "createdAt",
            "updated_at",
            "updatedAt",
            "createdBy",
            "updatedBy",
        ]
        read_only_fields = ["bank_transaction"]
        extra_kwargs = {
            "payment_method": {"required": False},
            "bank_account": {"required": False, "allow_null": True},
            "paid_to": {"required": False, "allow_blank": True},
            "reference_number": {"required": False, "allow_blank": True},
            "notes": {"required": False, "allow_blank": True},
        }

    def get_bankAccountName(self, obj):
        if not obj.bank_account:
            return None
        return f"{obj.bank_account.bank_name} - {obj.bank_account.account_title}"

    def get_createdBy(self, obj):
        if not obj.created_by:
            return None
        return {
            "id": obj.created_by.id,
            "username": getattr(obj.created_by, "username", ""),
            "name": getattr(obj.created_by, "get_full_name", lambda: "")() or getattr(obj.created_by, "username", ""),
        }

    def get_updatedBy(self, obj):
        if not obj.updated_by:
            return None
        return {
            "id": obj.updated_by.id,
            "username": getattr(obj.updated_by, "username", ""),
            "name": getattr(obj.updated_by, "get_full_name", lambda: "")() or getattr(obj.updated_by, "username", ""),
        }

    def validate_title(self, value):
        cleaned = str(value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Expense title is required.")
        return cleaned

    def validate_amount(self, value):
        if value is None or Decimal(value) <= Decimal("0.00"):
            raise serializers.ValidationError("Amount must be greater than 0.")
        return value

    def validate(self, attrs):
        payment_method = attrs.get(
            "payment_method",
            getattr(self.instance, "payment_method", Expense.PaymentMethod.CASH),
        )
        bank_account = attrs.get(
            "bank_account",
            getattr(self.instance, "bank_account", None),
        )

        # If paid in Cash, clear any bank account link
        if payment_method == Expense.PaymentMethod.CASH:
            attrs["bank_account"] = None
            bank_account = None

        if bank_account and bank_account.status != BankAccount.Status.ACTIVE:
            raise serializers.ValidationError(
                {
                    "bankAccount": (
                        f"Bank account '{bank_account.bank_name}' is currently '{bank_account.status}'. "
                        "Only Active bank accounts can be used for expenses."
                    )
                }
            )
        return attrs

    def _sync_bank_transaction(self, expense, user):
        old_tx = expense.bank_transaction
        if old_tx:
            expense.bank_transaction = None
            expense.save(update_fields=["bank_transaction"])
            old_tx.delete()

        if expense.bank_account and expense.payment_method != Expense.PaymentMethod.CASH:
            bank_method = PAYMENT_METHOD_TO_BANK_METHOD.get(
                expense.payment_method,
                BankTransaction.PaymentMethod.OTHER,
            )
            tx = BankTransaction.objects.create(
                account=expense.bank_account,
                transaction_type=BankTransaction.TransactionType.DEBIT,
                amount=expense.amount,
                date=expense.date,
                payment_method=bank_method,
                cheque_status=BankTransaction.ChequeStatus.APPROVED,
                reference_number=expense.reference_number or "",
                party_name=expense.paid_to or expense.title,
                description=f"Expense ({expense.category}): {expense.title}"
                + (f" — {expense.notes}" if expense.notes else ""),
                created_by=user,
                updated_by=user,
            )
            expense.bank_transaction = tx
            expense.save(update_fields=["bank_transaction"])

    @transaction.atomic
    def create(self, validated_data):
        request = self.context.get("request")
        user = request.user if request and request.user.is_authenticated else None
        validated_data["created_by"] = user
        validated_data["updated_by"] = user
        expense = super().create(validated_data)
        self._sync_bank_transaction(expense, user)
        return expense

    @transaction.atomic
    def update(self, instance, validated_data):
        request = self.context.get("request")
        user = request.user if request and request.user.is_authenticated else None
        validated_data["updated_by"] = user
        expense = super().update(instance, validated_data)
        self._sync_bank_transaction(expense, user)
        return expense
