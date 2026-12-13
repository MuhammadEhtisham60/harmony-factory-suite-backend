"""
Real-time Reports API for Harmony Factory Suite.
Aggregates live financial, production, inventory, expense, and payroll metrics
directly from the database.
"""

from datetime import date, timedelta
from decimal import Decimal
from django.db.models import Sum, Count, Q, F, ExpressionWrapper, DecimalField
from django.db.models.functions import TruncMonth
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import HasERPModulePermission
from factory.bank_account.models import BankAccount
from factory.cloth.models import ClothPatch, ClothOutgoing
from factory.expense.models import Expense
from factory.inventory.purchase.models import InventoryPurchase
from factory.loom.models import Loom
from factory.sales.customer_ledger.models import ClothSale
from factory.worker_salary.models import WorkerSalaryPayment
from factory.yarn.yarn_intake.models import YarnIntake, YarnOutcome
from factory.yarn.yarn_stock.models import YarnStock


def _parse_date(val):
    if not val:
        return None
    try:
        return date.fromisoformat(str(val).strip())
    except ValueError:
        return None


def _month_start(d):
    return date(d.year, d.month, 1)


def _add_months(d, delta):
    m = d.month - 1 + delta
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, 1)


def _to_float(val):
    if val is None:
        return 0.0
    return float(Decimal(str(val)).quantize(Decimal("0.01")))


class ReportsOverviewView(APIView):
    """
    GET /api/v1/reports/overview/
    Optional query params:
      - date_from (YYYY-MM-DD)
      - date_to (YYYY-MM-DD)
      - months (int, default 6; 0 = all time)
    """

    permission_classes = [IsAuthenticated, HasERPModulePermission]
    required_permission = "rep.view"

    def get(self, request):
        today = timezone.localdate()
        date_from = _parse_date(request.query_params.get("date_from"))
        date_to = _parse_date(request.query_params.get("date_to"))

        try:
            months_param = int(request.query_params.get("months", 6))
        except (TypeError, ValueError):
            months_param = 6

        if not date_from and not date_to:
            if months_param > 0:
                date_to = today
                date_from = _add_months(_month_start(today), -(months_param - 1))
        elif date_from and not date_to:
            date_to = today

        # Helper to filter a queryset by a date field
        def apply_range(qs, field_name):
            if date_from:
                qs = qs.filter(**{f"{field_name}__gte": date_from})
            if date_to:
                qs = qs.filter(**{f"{field_name}__lte": date_to})
            return qs

        # ─── 1. Sales (ClothSale + Sold YarnOutcome) ─────────────────────
        cloth_sales_qs = apply_range(
            ClothSale.objects.exclude(status=ClothSale.StatusChoices.CANCELLED),
            "sale_date",
        )
        cloth_sales_agg = cloth_sales_qs.aggregate(
            total_amount=Sum("total_amount"),
            total_paid=Sum("amount_paid"),
            total_due=Sum("amount_due"),
            total_meters=Sum("quantity_meters"),
            count=Count("id"),
        )
        cloth_sales_amount = cloth_sales_agg["total_amount"] or Decimal("0.00")
        sales_collected = cloth_sales_agg["total_paid"] or Decimal("0.00")
        sales_receivable = cloth_sales_agg["total_due"] or Decimal("0.00")
        cloth_sales_meters = cloth_sales_agg["total_meters"] or Decimal("0.00")
        cloth_sales_count = cloth_sales_agg["count"] or 0

        yarn_sales_qs = apply_range(
            YarnOutcome.objects.filter(outcome_type=YarnOutcome.OutcomeTypeChoices.SOLD),
            "outcome_date",
        )
        yarn_sales_agg = yarn_sales_qs.aggregate(
            total_amount=Sum("total_price"),
            count=Count("id"),
        )
        yarn_sales_amount = yarn_sales_agg["total_amount"] or Decimal("0.00")
        yarn_sales_count = yarn_sales_agg["count"] or 0

        total_sales = cloth_sales_amount + yarn_sales_amount

        # ─── 2. Purchases (YarnIntake + InventoryPurchase) ───────────────
        yarn_intakes_qs = apply_range(YarnIntake.objects.all(), "intake_date")
        yarn_val_expr = ExpressionWrapper(
            F("net_weight_lb") * F("rate_per_lb"),
            output_field=DecimalField(max_digits=18, decimal_places=2),
        )
        yarn_intakes_agg = yarn_intakes_qs.aggregate(
            calc_val=Sum(yarn_val_expr),
            total_rate_val=Sum("total_rate"),
            total_bags=Sum("bags"),
            count=Count("id"),
        )
        yarn_purchases_amount = (
            yarn_intakes_agg["calc_val"]
            or yarn_intakes_agg["total_rate_val"]
            or Decimal("0.00")
        )
        yarn_purchases_bags = yarn_intakes_agg["total_bags"] or 0
        yarn_purchases_count = yarn_intakes_agg["count"] or 0

        inv_purchases_qs = apply_range(
            InventoryPurchase.objects.filter(status=InventoryPurchase.StatusChoices.CONFIRMED),
            "purchase_date",
        )
        inv_purchases_agg = inv_purchases_qs.aggregate(
            total_amount=Sum("total_amount"),
            total_due=Sum("amount_due"),
            count=Count("id"),
        )
        inv_purchases_amount = inv_purchases_agg["total_amount"] or Decimal("0.00")
        inv_purchases_due = inv_purchases_agg["total_due"] or Decimal("0.00")
        inv_purchases_count = inv_purchases_agg["count"] or 0

        total_purchases = yarn_purchases_amount + inv_purchases_amount

        # ─── 3. Factory Expenses ─────────────────────────────────────────
        expenses_qs = apply_range(Expense.objects.all(), "date")
        expenses_agg = expenses_qs.aggregate(
            total_amount=Sum("amount"),
            count=Count("id"),
        )
        total_expenses = expenses_agg["total_amount"] or Decimal("0.00")
        expenses_count = expenses_agg["count"] or 0

        expense_cat_rows = (
            expenses_qs.values("category")
            .annotate(total=Sum("amount"), count=Count("id"))
        )
        expense_cat_map = {
            row["category"]: {
                "category": row["category"],
                "amount": _to_float(row["total"]),
                "count": row["count"] or 0,
            }
            for row in expense_cat_rows
        }
        expense_breakdown = [
            expense_cat_map.get(cat, {"category": cat, "amount": 0.0, "count": 0})
            for cat, _ in Expense.Category.choices
        ]

        # ─── 4. Worker Salaries Paid ─────────────────────────────────────
        salaries_qs = apply_range(WorkerSalaryPayment.objects.all(), "payment_date")
        salaries_agg = salaries_qs.aggregate(
            total_amount=Sum("amount"),
            count=Count("id"),
        )
        total_salaries = salaries_agg["total_amount"] or Decimal("0.00")
        salaries_count = salaries_agg["count"] or 0

        net_profit = total_sales - total_purchases - total_expenses - total_salaries

        # ─── 5. Bank & Production Snapshot ───────────────────────────────
        bank_agg = BankAccount.objects.filter(status=BankAccount.Status.ACTIVE).aggregate(
            total_balance=Sum("current_balance"),
            count=Count("id"),
        )
        total_bank_balance = bank_agg["total_balance"] or Decimal("0.00")
        active_bank_accounts = bank_agg["count"] or 0

        patches_qs = apply_range(ClothPatch.objects.all(), "patch_date")
        patches_agg = patches_qs.aggregate(
            total_meters=Sum("productive_length"),
            count=Count("id"),
        )
        total_cut_meters = patches_agg["total_meters"] or Decimal("0.00")
        total_cut_patches = patches_agg["count"] or 0

        outgoing_qs = apply_range(ClothOutgoing.objects.all(), "outgoing_date")
        outgoing_agg = outgoing_qs.aggregate(
            total_meters=Sum("total_meters"),
            count=Count("id"),
        )
        cloth_outgoing_meters = outgoing_agg["total_meters"] or Decimal("0.00")
        cloth_outgoing_count = outgoing_agg["count"] or 0

        total_looms = Loom.objects.count()
        active_looms = Loom.objects.filter(
            status__in=["Production", "Running"]
        ).count()

        yarn_stock_agg = YarnStock.objects.aggregate(
            bags=Sum("remaining_bags"),
            cones=Sum("remaining_cones"),
            value=Sum("remaining_total_price"),
        )

        # ─── 6. Monthly Trend Series ─────────────────────────────────────
        # Determine month buckets for chart
        chart_end = _month_start(date_to or today)
        if date_from:
            chart_start = _month_start(date_from)
        else:
            # All-time: show last 12 months in chart (or from earliest data within 12mo)
            chart_start = _add_months(chart_end, -11)

        month_keys = []
        cursor = chart_start
        # Cap at 24 months for clean chart rendering
        while cursor <= chart_end and len(month_keys) < 24:
            month_keys.append(cursor)
            cursor = _add_months(cursor, 1)

        monthly_map = {
            m: {
                "monthKey": m.strftime("%Y-%m"),
                "month": m.strftime("%b %Y") if len(month_keys) > 6 or m.year != today.year else m.strftime("%b"),
                "sales": 0.0,
                "purchases": 0.0,
                "expenses": 0.0,
                "salaries": 0.0,
                "profit": 0.0,
                "productionMeters": 0.0,
            }
            for m in month_keys
        }

        def add_monthly(qs, date_field, value_expr, target_key):
            rows = (
                qs.annotate(m=TruncMonth(date_field))
                .values("m")
                .annotate(val=Sum(value_expr))
            )
            for row in rows:
                m_val = row["m"]
                if not m_val:
                    continue
                m_date = m_val.date() if hasattr(m_val, "date") else m_val
                m_key = date(m_date.year, m_date.month, 1)
                if m_key in monthly_map:
                    monthly_map[m_key][target_key] = round(
                        monthly_map[m_key][target_key] + _to_float(row["val"]), 2
                    )

        add_monthly(cloth_sales_qs, "sale_date", "total_amount", "sales")
        add_monthly(yarn_sales_qs, "outcome_date", "total_price", "sales")
        add_monthly(yarn_intakes_qs, "intake_date", yarn_val_expr, "purchases")
        add_monthly(inv_purchases_qs, "purchase_date", "total_amount", "purchases")
        add_monthly(expenses_qs, "date", "amount", "expenses")
        add_monthly(salaries_qs, "payment_date", "amount", "salaries")
        add_monthly(patches_qs, "patch_date", "productive_length", "productionMeters")

        monthly_trend = []
        for m in month_keys:
            row = monthly_map[m]
            row["profit"] = round(
                row["sales"] - row["purchases"] - row["expenses"] - row["salaries"], 2
            )
            monthly_trend.append(row)

        # ─── 7. Top Customers & Top Suppliers ────────────────────────────
        top_customers_qs = (
            cloth_sales_qs.values("customer__id", "customer__customer_name")
            .annotate(
                total_amount=Sum("total_amount"),
                total_paid=Sum("amount_paid"),
                total_due=Sum("amount_due"),
                total_meters=Sum("quantity_meters"),
                orders=Count("id"),
            )
            .order_by("-total_amount")[:5]
        )
        top_customers = [
            {
                "id": r["customer__id"],
                "name": r["customer__customer_name"] or "Customer",
                "totalAmount": _to_float(r["total_amount"]),
                "paid": _to_float(r["total_paid"]),
                "due": _to_float(r["total_due"]),
                "meters": _to_float(r["total_meters"]),
                "orders": r["orders"] or 0,
            }
            for r in top_customers_qs
        ]

        top_suppliers_qs = (
            yarn_intakes_qs.values("supplier__id", "supplier__supplier_name")
            .annotate(
                total_amount=Sum(yarn_val_expr),
                total_bags=Sum("bags"),
                deliveries=Count("id"),
            )
            .order_by("-total_amount")[:5]
        )
        top_suppliers = [
            {
                "id": r["supplier__id"],
                "name": r["supplier__supplier_name"] or "Supplier",
                "totalAmount": _to_float(r["total_amount"]),
                "bags": r["total_bags"] or 0,
                "deliveries": r["deliveries"] or 0,
            }
            for r in top_suppliers_qs
        ]

        # ─── 8. Latest Real Records ──────────────────────────────────────
        latest_records = []

        for s in cloth_sales_qs.select_related("customer", "cloth_name").order_by("-sale_date", "-id")[:5]:
            latest_records.append({
                "id": f"sale-{s.id}",
                "ref": s.invoice_number or f"SALE-{s.id}",
                "party": s.customer.customer_name if s.customer else "Customer",
                "subtitle": f"{s.cloth_name.name if s.cloth_name else 'Cloth'} · {_to_float(s.quantity_meters)} m",
                "type": "Sale",
                "date": str(s.sale_date),
                "amount": _to_float(s.total_amount),
                "isInflow": True,
            })

        for y in yarn_intakes_qs.select_related("supplier", "yarn_name", "yarn_count").order_by("-intake_date", "-id")[:5]:
            val = (Decimal(str(y.net_weight_lb or 0)) * Decimal(str(y.rate_per_lb or 0))) or y.total_rate
            latest_records.append({
                "id": f"yarn-{y.id}",
                "ref": y.set_no or f"YIN-{y.id}",
                "party": y.supplier.supplier_name if y.supplier else "Yarn Supplier",
                "subtitle": f"{y.yarn_name.name if y.yarn_name else 'Yarn'} {y.yarn_count.name if y.yarn_count else ''} · {y.bags} bags",
                "type": "Yarn Purchase",
                "date": str(y.intake_date),
                "amount": _to_float(val),
                "isInflow": False,
            })

        for ip in inv_purchases_qs.select_related("supplier").order_by("-purchase_date", "-id")[:5]:
            latest_records.append({
                "id": f"inv-{ip.id}",
                "ref": ip.purchase_number,
                "party": ip.supplier.supplier_name if ip.supplier else "Supplier",
                "subtitle": "Inventory Purchase",
                "type": "Inventory Purchase",
                "date": str(ip.purchase_date),
                "amount": _to_float(ip.total_amount),
                "isInflow": False,
            })

        for exp in expenses_qs.order_by("-date", "-id")[:5]:
            latest_records.append({
                "id": f"exp-{exp.id}",
                "ref": exp.reference_number or f"EXP-{exp.id}",
                "party": exp.title,
                "subtitle": f"{exp.category}" + (f" · {exp.paid_to}" if exp.paid_to else ""),
                "type": "Expense",
                "date": str(exp.date),
                "amount": _to_float(exp.amount),
                "isInflow": False,
            })

        for sp in salaries_qs.select_related("worker").order_by("-payment_date", "-id")[:5]:
            latest_records.append({
                "id": f"sal-{sp.id}",
                "ref": sp.payment_number,
                "party": sp.worker.name if sp.worker else "Worker",
                "subtitle": f"Salary · {sp.payment_method}",
                "type": "Salary",
                "date": str(sp.payment_date),
                "amount": _to_float(sp.amount),
                "isInflow": False,
            })

        latest_records.sort(key=lambda r: r["date"], reverse=True)
        latest_records = latest_records[:12]

        return Response({
            "filters": {
                "dateFrom": str(date_from) if date_from else None,
                "dateTo": str(date_to) if date_to else None,
                "months": months_param,
            },
            "summary": {
                "totalSales": _to_float(total_sales),
                "clothSalesAmount": _to_float(cloth_sales_amount),
                "clothSalesMeters": _to_float(cloth_sales_meters),
                "clothSalesCount": cloth_sales_count,
                "salesCollected": _to_float(sales_collected),
                "salesReceivable": _to_float(sales_receivable),
                "yarnSalesAmount": _to_float(yarn_sales_amount),
                "yarnSalesCount": yarn_sales_count,
                "totalPurchases": _to_float(total_purchases),
                "yarnPurchasesAmount": _to_float(yarn_purchases_amount),
                "yarnPurchasesBags": yarn_purchases_bags,
                "yarnPurchasesCount": yarn_purchases_count,
                "inventoryPurchasesAmount": _to_float(inv_purchases_amount),
                "inventoryPurchasesDue": _to_float(inv_purchases_due),
                "inventoryPurchasesCount": inv_purchases_count,
                "totalExpenses": _to_float(total_expenses),
                "expensesCount": expenses_count,
                "totalSalaries": _to_float(total_salaries),
                "salariesCount": salaries_count,
                "netProfit": _to_float(net_profit),
                "totalBankBalance": _to_float(total_bank_balance),
                "activeBankAccounts": active_bank_accounts,
            },
            "production": {
                "totalCutMeters": _to_float(total_cut_meters),
                "totalCutPatches": total_cut_patches,
                "clothOutgoingMeters": _to_float(cloth_outgoing_meters),
                "clothOutgoingCount": cloth_outgoing_count,
                "activeLooms": active_looms,
                "totalLooms": total_looms,
                "yarnStockBags": yarn_stock_agg["bags"] or 0,
                "yarnStockCones": yarn_stock_agg["cones"] or 0,
                "yarnStockValue": _to_float(yarn_stock_agg["value"]),
            },
            "monthlyTrend": monthly_trend,
            "expenseBreakdown": expense_breakdown,
            "topCustomers": top_customers,
            "topSuppliers": top_suppliers,
            "latestRecords": latest_records,
        })
