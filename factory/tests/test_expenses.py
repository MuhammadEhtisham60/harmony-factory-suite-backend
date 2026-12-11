from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from factory.bank_account.models import BankAccount, BankTransaction
from factory.expense.models import Expense


class ExpenseAPITestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_superuser(
            username="expense_admin",
            email="expense_admin@example.com",
            password="Password123!",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.bank = BankAccount.objects.create(
            bank_name="Meezan Bank",
            account_title="ABC Weaving",
            account_number="0101-999888777",
            opening_balance=Decimal("100000.00"),
            status=BankAccount.Status.ACTIVE,
        )

    def test_create_list_summary_update_delete_expense(self):
        # Create Cash expense (Bills)
        res1 = self.client.post(
            "/api/v1/expenses/",
            {
                "title": "Electricity Bill - Nov",
                "category": "Bills",
                "amount": "25000.00",
                "date": "2026-12-10",
                "paymentMethod": "Cash",
                "paidTo": "WAPDA",
                "referenceNumber": "BILL-1001",
                "notes": "Factory main meter",
            },
            format="json",
        )
        self.assertEqual(res1.status_code, 201, res1.content)
        exp1_id = res1.data["id"]

        # Create Bank Transfer expense (Oil Expense)
        res2 = self.client.post(
            "/api/v1/expenses/",
            {
                "title": "Loom Machine Oil 200L",
                "category": "Oil Expense",
                "amount": "15000.00",
                "date": "2026-12-11",
                "paymentMethod": "Bank Transfer",
                "bankAccount": self.bank.id,
                "paidTo": "PSO Lubricant Dealer",
            },
            format="json",
        )
        self.assertEqual(res2.status_code, 201, res2.content)
        exp2_id = res2.data["id"]
        self.assertIsNotNone(res2.data["bankTransactionId"])

        # Bank balance should reflect debit of 15,000
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("85000.00"))

        # Create Store Expense
        res3 = self.client.post(
            "/api/v1/expenses/",
            {
                "title": "Shuttle & Pickers",
                "category": "Store Expense",
                "amount": "5500.00",
                "date": "2026-12-11",
                "paymentMethod": "Cash",
            },
            format="json",
        )
        self.assertEqual(res3.status_code, 201)

        # Summary endpoint
        summary_res = self.client.get("/api/v1/expenses/summary/")
        self.assertEqual(summary_res.status_code, 200)
        self.assertEqual(Decimal(str(summary_res.data["totalAmount"])), Decimal("45500.00"))
        self.assertEqual(summary_res.data["totalCount"], 3)
        self.assertEqual(Decimal(str(summary_res.data["billsAmount"])), Decimal("25000.00"))
        self.assertEqual(Decimal(str(summary_res.data["oilExpenseAmount"])), Decimal("15000.00"))
        self.assertEqual(Decimal(str(summary_res.data["storeExpenseAmount"])), Decimal("5500.00"))
        self.assertEqual(Decimal(str(summary_res.data["otherAmount"])), Decimal("0.00"))

        # Filter by category
        list_res = self.client.get("/api/v1/expenses/?category=Oil+Expense")
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(list_res.data["count"], 1)

        # Update bank expense amount and verify bank balance adjusts
        upd_res = self.client.patch(
            f"/api/v1/expenses/{exp2_id}/",
            {"amount": "18000.00"},
            format="json",
        )
        self.assertEqual(upd_res.status_code, 200)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("82000.00"))

        # Delete bank expense and verify bank balance is restored
        del_res = self.client.delete(f"/api/v1/expenses/{exp2_id}/")
        self.assertEqual(del_res.status_code, 204)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("100000.00"))
        self.assertEqual(BankTransaction.objects.filter(account=self.bank).count(), 0)
        self.assertEqual(Expense.objects.count(), 2)
