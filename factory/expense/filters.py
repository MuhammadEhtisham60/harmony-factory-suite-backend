"""
Filters for Factory Expenses.
"""

import django_filters
from django.db import models
from .models import Expense


class ExpenseFilter(django_filters.FilterSet):
    search = django_filters.CharFilter(method="filter_search")
    category = django_filters.CharFilter(field_name="category", lookup_expr="iexact")
    payment_method = django_filters.CharFilter(field_name="payment_method", lookup_expr="iexact")
    bank_account = django_filters.NumberFilter(field_name="bank_account_id")
    date_from = django_filters.DateFilter(field_name="date", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="date", lookup_expr="lte")
    amount_min = django_filters.NumberFilter(field_name="amount", lookup_expr="gte")
    amount_max = django_filters.NumberFilter(field_name="amount", lookup_expr="lte")

    class Meta:
        model = Expense
        fields = [
            "search",
            "category",
            "payment_method",
            "bank_account",
            "date_from",
            "date_to",
            "amount_min",
            "amount_max",
        ]

    def filter_search(self, queryset, name, value):
        if not value:
            return queryset
        val = str(value).strip()
        return queryset.filter(
            models.Q(title__icontains=val)
            | models.Q(category__icontains=val)
            | models.Q(paid_to__icontains=val)
            | models.Q(reference_number__icontains=val)
            | models.Q(notes__icontains=val)
        )
