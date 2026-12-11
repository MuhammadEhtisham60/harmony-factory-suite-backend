from django.contrib import admin
from .models import Expense


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("id", "date", "category", "title", "amount", "payment_method", "paid_to", "reference_number")
    list_filter = ("category", "payment_method", "date")
    search_fields = ("title", "paid_to", "reference_number", "notes")
    ordering = ("-date", "-created_at")
