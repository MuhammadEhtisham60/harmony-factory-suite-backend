from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from factory.bank_account.models import BankAccount
from factory.cloth.models import ClothName
from factory.expense.models import Expense
from factory.sales.customer.models import Customer
from factory.sales.customer_ledger.models import ClothSale


class ReportsOverviewAPITestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_superuser(
            username="reports_admin",
            email="reports_admin@example.com",
            password="Password123!",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        today = timezone.localdate()
        self.customer = Customer.objects.create(customer_name="Al-Fatah Fabrics")
        self.cloth = ClothName.objects.create(name="40x40 Lawn")
        ClothSale.objects.create(
            customer=self.customer,
            cloth_name=self.cloth,
            sale_date=today,
            quantity_meters=Decimal("1000.00"),
            rate_per_meter=Decimal("250.00"),
            total_amount=Decimal("250000.00"),
            amount_paid=Decimal("150000.00"),
            amount_due=Decimal("100000.00"),
        )
        Expense.objects.create(
            title="Electricity Bill",
            category=Expense.Category.BILLS,
            amount=Decimal("30000.00"),
            date=today,
        )
        BankAccount.objects.create(
            bank_name="Meezan Bank",
            account_title="ABC Weaving",
            account_number="99887766",
            opening_balance=Decimal("500000.00"),
            status=BankAccount.Status.ACTIVE,
        )

    def test_reports_overview_aggregates_live_data(self):
        res = self.client.get("/api/v1/reports/overview/?months=6")
        self.assertEqual(res.status_code, 200, res.content)
        data = res.data
        self.assertEqual(data["summary"]["totalSales"], 250000.0)
        self.assertEqual(data["summary"]["totalExpenses"], 30000.0)
        self.assertEqual(data["summary"]["netProfit"], 220000.0)
        self.assertEqual(data["summary"]["totalBankBalance"], 500000.0)
        self.assertEqual(len(data["monthlyTrend"]), 6)
        self.assertEqual(len(data["topCustomers"]), 1)
        self.assertEqual(data["topCustomers"][0]["name"], "Al-Fatah Fabrics")
        self.assertGreaterEqual(len(data["latestRecords"]), 2)

