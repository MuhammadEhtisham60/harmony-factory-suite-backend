from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from factory.purchase.supplier.models import Supplier
from factory.yarn.yarn_name.models import YarnName
from factory.yarn.yarn_type.models import YarnType
from factory.yarn.yarn_count.models import YarnCount
from factory.yarn.yarn_intake.models import YarnIntake, YarnOutcome
from factory.yarn.sizing.models import Sizing


class YarnOutcomeConesDispatchTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_superuser(
            username="cone_tester",
            email="cone_tester@example.com",
            password="Password123!",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.supplier = Supplier.objects.create(supplier_name="Kohinoor Yarn Traders")
        self.yarn_name = YarnName.objects.create(name="Sapphire")
        self.yarn_type = YarnType.objects.create(name="Cotton")
        self.yarn_count = YarnCount.objects.create(name="40/1")
        self.sizing = Sizing.objects.create(sizing_name="Fazal Sizing")

        # Create 82 bags @ 24 c/b = 1968 cones
        intake_res = self.client.post(
            "/api/v1/yarn-intakes/",
            {
                "supplier": self.supplier.id,
                "yarnName": self.yarn_name.id,
                "yarnType": self.yarn_type.id,
                "yarnCount": self.yarn_count.id,
                "productionType": "Self",
                "bags": 82,
                "conesPerBag": 24,
                "weightPerBagKg": "45.36",
                "ratePerLb": "310.00",
                "intakeDate": "2026-12-01",
            },
            format="json",
        )
        self.assertEqual(intake_res.status_code, 201, intake_res.content)
        self.intake = YarnIntake.objects.get(pk=intake_res.data["data"]["id"])

    def test_dispatch_bags_and_cones_deducts_and_restores_stock(self):
        # 1. Dispatch 10 bags + 4 cones (= 244 cones) from 82 bags (1968 cones)
        # Remaining should be 1968 - 244 = 1724 cones = 71 bags + 20 cones
        res = self.client.post(
            "/api/v1/yarn-outcomes/",
            {
                "outcomeType": "Sizing",
                "sizing": self.sizing.id,
                "outcomeDate": "2026-12-11",
                "intakes": [
                    {
                        "yarnIntake": self.intake.id,
                        "bags": 10,
                        "cones": 4,
                        "conesPerBag": 24,
                        "weightPerBagKg": "45.36",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.content)
        data = res.data.get("data", res.data)
        self.assertEqual(data["outcomeBags"], 10)
        self.assertEqual(data["outcomeCones"], 4)
        self.assertEqual(data["totalSetCones"], 244)

        self.intake.refresh_from_db()
        self.assertEqual(self.intake.remaining_cones, 1724)
        self.assertEqual(self.intake.remaining_bags, 71)

        # 2. Dispatch 0 bags + 20 cones (loose cones only) -> remaining 1704 cones = 71 bags + 0 cones
        res2 = self.client.post(
            "/api/v1/yarn-outcomes/",
            {
                "outcomeType": "Weft",
                "outcomeDate": "2026-12-11",
                "intakes": [
                    {
                        "yarnIntake": self.intake.id,
                        "bags": 0,
                        "cones": 20,
                        "conesPerBag": 24,
                        "weightPerBagKg": "45.36",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(res2.status_code, 201, res2.content)
        self.intake.refresh_from_db()
        self.assertEqual(self.intake.remaining_cones, 1704)
        self.assertEqual(self.intake.remaining_bags, 71)

        # 3. Attempting to overdraw (71 bags + 1 cone > 1704 cones) should fail with 400
        res3 = self.client.post(
            "/api/v1/yarn-outcomes/",
            {
                "outcomeType": "Weft",
                "outcomeDate": "2026-12-11",
                "intakes": [
                    {
                        "yarnIntake": self.intake.id,
                        "bags": 71,
                        "cones": 1,
                        "conesPerBag": 24,
                        "weightPerBagKg": "45.36",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(res3.status_code, 400)

        # 4. Delete both outcomes and verify stock is restored to 82 bags / 1968 cones
        outcome1_id = data["id"]
        outcome2_id = res2.data.get("data", res2.data)["id"]
        self.assertEqual(self.client.delete(f"/api/v1/yarn-outcomes/{outcome2_id}/").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/v1/yarn-outcomes/{outcome1_id}/").status_code, 200)
        self.intake.refresh_from_db()
        self.assertEqual(self.intake.remaining_cones, 1968)
        self.assertEqual(self.intake.remaining_bags, 82)
