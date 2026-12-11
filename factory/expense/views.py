"""
Views for Factory Expenses.
Provides CRUD and summary metrics by category and time period.
"""

from decimal import Decimal
from django.db import transaction
from django.db.models import Sum, Count
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.viewsets import ModelViewSet
from rest_framework.decorators import action
from django_filters.rest_framework import DjangoFilterBackend

from accounts.pagination import StandardResultsSetPagination
from accounts.permissions import HasERPModulePermission
from audit_logs.utils import log_activity

from .models import Expense
from .serializers import ExpenseSerializer
from .filters import ExpenseFilter


class ExpenseViewSet(ModelViewSet):
    """
    CRUD ModelViewSet for Factory Expenses.

    Endpoints:
        GET    /api/v1/expenses/          – List expenses (paginated, filterable)
        POST   /api/v1/expenses/          – Record a new expense
        GET    /api/v1/expenses/{id}/     – Retrieve expense details
        PUT    /api/v1/expenses/{id}/     – Update expense
        PATCH  /api/v1/expenses/{id}/     – Partial update
        DELETE /api/v1/expenses/{id}/     – Delete expense (and linked bank transaction if any)
        GET    /api/v1/expenses/summary/  – Consolidated totals & category breakdown
    """

    queryset = Expense.objects.select_related(
        "bank_account",
        "bank_transaction",
        "created_by",
        "updated_by",
    ).all()
    serializer_class = ExpenseSerializer
    permission_classes = [IsAuthenticated, HasERPModulePermission]
    pagination_class = StandardResultsSetPagination

    permission_map = {
        "GET": ["expense.view", "bank.view"],
        "POST": ["expense.add", "bank.add", "bank.transaction"],
        "PUT": ["expense.edit", "bank.edit", "bank.transaction"],
        "PATCH": ["expense.edit", "bank.edit", "bank.transaction"],
        "DELETE": ["expense.delete", "bank.delete", "bank.transaction"],
    }

    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = ExpenseFilter
    search_fields = [
        "title",
        "category",
        "paid_to",
        "reference_number",
        "notes",
    ]
    ordering_fields = [
        "date",
        "amount",
        "category",
        "title",
        "created_at",
    ]
    ordering = ["-date", "-created_at"]

    def perform_create(self, serializer):
        expense = serializer.save()
        log_activity(
            self.request,
            action="CREATE",
            description=(
                f"Recorded {expense.category} expense '{expense.title}' "
                f"of PKR {expense.amount} on {expense.date}"
            ),
            module="Expenses",
        )

    def perform_update(self, serializer):
        expense = serializer.save()
        log_activity(
            self.request,
            action="UPDATE",
            description=(
                f"Updated {expense.category} expense '{expense.title}' "
                f"(PKR {expense.amount})"
            ),
            module="Expenses",
        )

    @transaction.atomic
    def perform_destroy(self, instance):
        desc = f"Deleted {instance.category} expense '{instance.title}' of PKR {instance.amount}"
        linked_tx = instance.bank_transaction
        super().perform_destroy(instance)
        if linked_tx:
            linked_tx.delete()
        log_activity(
            self.request,
            action="DELETE",
            description=desc,
            module="Expenses",
        )

    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        """
        Returns consolidated expense totals and category breakdown.
        Respects optional date_from, date_to, payment_method, and search query params.
        """
        qs = Expense.objects.all()
        filterset = ExpenseFilter(request.GET, queryset=qs)
        if filterset.is_valid():
            qs = filterset.qs

        today = timezone.localdate()
        month_start = today.replace(day=1)

        total_agg = qs.aggregate(
            total_amount=Sum("amount"),
            total_count=Count("id"),
        )
        this_month_amount = (
            Expense.objects.filter(date__gte=month_start, date__lte=today)
            .aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        today_amount = (
            Expense.objects.filter(date=today)
            .aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )

        # Breakdown by category
        category_rows = (
            qs.values("category")
            .annotate(total=Sum("amount"), count=Count("id"))
        )
        category_map = {
            row["category"]: {
                "total": row["total"] or Decimal("0.00"),
                "count": row["count"] or 0,
            }
            for row in category_rows
        }

        by_category = {}
        for cat_value, _ in Expense.Category.choices:
            by_category[cat_value] = category_map.get(
                cat_value,
                {"total": Decimal("0.00"), "count": 0},
            )

        return Response(
            {
                "totalAmount": total_agg["total_amount"] or Decimal("0.00"),
                "totalCount": total_agg["total_count"] or 0,
                "thisMonthAmount": this_month_amount,
                "todayAmount": today_amount,
                "billsAmount": by_category[Expense.Category.BILLS]["total"],
                "billsCount": by_category[Expense.Category.BILLS]["count"],
                "oilExpenseAmount": by_category[Expense.Category.OIL_EXPENSE]["total"],
                "oilExpenseCount": by_category[Expense.Category.OIL_EXPENSE]["count"],
                "storeExpenseAmount": by_category[Expense.Category.STORE_EXPENSE]["total"],
                "storeExpenseCount": by_category[Expense.Category.STORE_EXPENSE]["count"],
                "otherAmount": by_category[Expense.Category.OTHER]["total"],
                "otherCount": by_category[Expense.Category.OTHER]["count"],
                "byCategory": by_category,
            }
        )
