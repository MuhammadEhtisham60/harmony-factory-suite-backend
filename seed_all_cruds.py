"""
Comprehensive CRUD seed script for Harmony Factory Suite.
Creates at least 5 realistic, interconnected records for every CRUD entity
while preserving existing User / Role accounts.
"""

import os
from datetime import timedelta
from decimal import Decimal

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.db import transaction, connection
from django.utils import timezone

from accounts.models import User
from audit_logs.models import ActivityLog
from audit_logs.utils import log_activity

from factory.bank_account.models import BankAccount, BankTransaction
from factory.expense.models import Expense
from factory.purchase.supplier.models import Supplier, SupplierBankAccount
from factory.sales.customer.models import Customer, CustomerBankAccount
from factory.sales.customer_ledger.models import ClothSale, ClothCustomerPayment

from factory.loom.models import Loom, LoomFloorSetting
from factory.beam.models import Beam, BeamLoading, Production, BeamDismountReconciliation
from factory.beam.services import (
    load_beam_onto_loom,
    record_production_entry,
    dismount_beam_loading,
)

from factory.yarn.yarn_buyer.models import YarnBuyer
from factory.yarn.yarn_name.models import YarnName
from factory.yarn.yarn_type.models import YarnType
from factory.yarn.yarn_count.models import YarnCount
from factory.yarn.yarn_stock.models import YarnStock
from factory.yarn.yarn_stock.services import get_or_create_yarn_stock, recalculate_yarn_stock
from factory.yarn.yarn_intake.models import (
    YarnIntake,
    YarnOutcome,
    YarnOutcomeItem,
    YarnOutcomeBGradeItem,
)
from factory.yarn.yarn_intake.services import recalculate_yarn_intake_stock
from factory.yarn.b_grade_yarn.models import BGradeYarn
from factory.yarn.sizing.models import Sizing, SizingOutcome, SizingBeamAssignment
from factory.yarn.sizing.services import (
    assign_beams_to_outcome,
    create_sizing_outcome,
)
from factory.yarn.warping.models import Warping
from factory.yarn.supplier_ledger.models import YarnSupplierPayment

from factory.cloth.models import (
    ClothName,
    ClothPatch,
    ClothStock,
    CleanClothStock,
    DefectedClothStock,
    ClothOutgoing,
    ClothOutgoingItem,
)
from factory.cloth.services import (
    create_cloth_patch,
    create_clean_cloth_stock,
    create_defected_cloth_stock,
    create_cloth_outgoing,
)

from factory.inventory.category.models import InventoryCategory
from factory.inventory.unit.models import InventoryUnit
from factory.inventory.item.models import InventoryItem
from factory.inventory.purchase.models import InventoryPurchase, InventoryPurchaseItem
from factory.inventory.transaction.models import InventoryTransaction
from factory.inventory.ledger.models import InventoryLedger, InventoryPayment
from factory.inventory.services import (
    create_opening_stock_ledger,
    confirm_purchase,
    process_transaction,
    record_purchase_payment,
)

from factory.worker_salary.models import (
    Worker,
    WorkerAttendance,
    PowerLoomSalaryPeriod,
    WorkerAdvance,
    WorkerSalaryPayment,
    WorkerSalaryLedger,
)
from factory.worker_salary.services import (
    record_daily_attendance,
    record_worker_advance,
    finalize_salary_period,
    record_salary_payment,
)


def main():
    today = timezone.localdate()
    user = User.objects.filter(is_superuser=True).first() or User.objects.first()
    if not user:
        raise RuntimeError("No user found in accounts_user.")

    with transaction.atomic():
        # 1. LoomFloorSetting singleton
        floor_setting = LoomFloorSetting.get_solo()
        floor_setting.weft_yarn_rate_per_lb = Decimal("285.00")
        floor_setting.updated_by = user
        floor_setting.save()

        # 2. Bank Accounts (5) + Direct Bank Transactions (5)
        bank_specs = [
            ("Meezan Bank", "ABC Weaving Pvt Ltd", "PK01MEZN000112233445", "Gulberg Branch", "0201", Decimal("8500000.00")),
            ("HBL", "ABC Weaving Operations", "PK02HABB000998877661", "Clock Tower Faisalabad", "0042", Decimal("6200000.00")),
            ("MCB Bank", "ABC Weaving Trading", "PK03MUCB000554433221", "Main Market Branch", "0118", Decimal("4800000.00")),
            ("UBL", "ABC Weaving Payroll", "PK04UNIL000776655442", "Industrial Estate", "0312", Decimal("3900000.00")),
            ("Bank Alfalah", "ABC Weaving Reserve", "PK05ALFH000332211998", "D-Ground Branch", "0145", Decimal("5100000.00")),
        ]
        banks = []
        for idx, (bname, title, accno, br, brc, opbal) in enumerate(bank_specs, start=1):
            ba = BankAccount.objects.create(
                bank_name=bname,
                account_title=title,
                account_number=accno,
                iban=accno,
                branch_name=br,
                branch_code=brc,
                account_type=BankAccount.AccountType.CURRENT,
                opening_balance=opbal,
                opening_date=today - timedelta(days=60),
                status=BankAccount.Status.ACTIVE,
                notes=f"Primary operational bank account #{idx}",
                created_by=user,
                updated_by=user,
            )
            banks.append(ba)
            # Add an initial Credit deposit so each account has activity
            BankTransaction.objects.create(
                account=ba,
                transaction_type=BankTransaction.TransactionType.CREDIT,
                amount=Decimal("250000.00") * idx,
                date=today - timedelta(days=30 - idx),
                payment_method=BankTransaction.PaymentMethod.ONLINE_TRANSFER,
                reference_number=f"DEP-INIT-{idx:03d}",
                party_name="Working Capital Injection",
                description=f"Capital reserve deposit #{idx}",
                created_by=user,
                updated_by=user,
            )

        # 3. Suppliers (6) & SupplierBankAccounts (5+)
        supplier_specs = [
            ("Crescent Spinning Mills", "Crescent Group", "+92 41 8765431", "Tariq Mehmood", "crescent@mills.pk", "Supplier", Supplier.SupplierType.YARN),
            ("Kohinoor Yarn Traders", "Kohinoor Textile", "+92 42 35871234", "Muhammad Asif", "kohinoor@yarn.pk", "Supplier", Supplier.SupplierType.YARN),
            ("Nishat Spinning Corp", "Nishat Group", "+92 42 35761730", "Bilal Ahmed", "nishat@spinning.pk", "Supplier", Supplier.SupplierType.YARN),
            ("Sapphire Fibres Ltd", "Sapphire Mills", "+92 42 111000100", "Shahid Khan", "sapphire@fibres.pk", "Supplier", Supplier.SupplierType.YARN),
            ("Fazal Cloth & Sizing Co", "Fazal Group", "+92 61 4512345", "Khurram Shahzad", "fazal@mills.pk", "Supplier", Supplier.SupplierType.YARN),
            ("Faisalabad Loom Spares & Oils", "FLS Industrial", "+92 41 8540912", "Rizwan Ullah", "spares@fls.pk", "Supplier", Supplier.SupplierType.SPARE_PARTS),
        ]
        suppliers = []
        for idx, (sname, cname, phone, cp, email, _tag, stype) in enumerate(supplier_specs, start=1):
            sup = Supplier.objects.create(
                supplier_name=sname,
                company_name=cname,
                phone=phone,
                contact_person=cp,
                email=email,
                address=f"Plot #{idx*10}, Industrial Zone, Faisalabad",
                supplier_type=stype,
                registration_number=f"NTN-400{idx}20-{idx}",
                status=Supplier.StatusChoices.ACTIVE,
                created_by=user,
                updated_by=user,
            )
            suppliers.append(sup)
            SupplierBankAccount.objects.create(
                supplier=sup,
                bank_name=banks[(idx - 1) % len(banks)].bank_name,
                account_title=sname,
                account_number=f"SUPACC-00{idx}98765",
                branch_name="Industrial Branch",
                is_primary=True,
            )

        # 4. Customers (6) & CustomerBankAccounts (6)
        customer_specs = [
            ("Al-Madina Fabrics", "Al-Madina Group", "+92 41 2610101", "Haji Farooq", "orders@almadina.pk", Customer.CustomerType.WHOLESALER),
            ("Sitara Export Textiles", "Sitara Exports", "+92 41 8810202", "Kamran Siddiq", "import@sitaraexp.pk", Customer.CustomerType.EXPORTER),
            ("Sadaf Cloth House", "Sadaf Trading", "+92 42 37651122", "Nadeem Qureshi", "sadaf@clothhouse.pk", Customer.CustomerType.DISTRIBUTOR),
            ("Chenab Dyeing & Finishing", "Chenab Processors", "+92 41 8750303", "Waqas Javed", "purchasing@chenabdf.pk", Customer.CustomerType.MANUFACTURER),
            ("Ravi Greige Traders", "Ravi Merchants", "+92 42 36682244", "Salman Tariq", "salman@ravigreige.pk", Customer.CustomerType.WHOLESALER),
            ("Gulshan Apparels Supply", "Gulshan Tex", "+92 21 35048899", "Zainab Raza", "zainab@gulshantex.pk", Customer.CustomerType.EXPORTER),
        ]
        customers = []
        for idx, (cname, comp, phone, cp, email, ctype) in enumerate(customer_specs, start=1):
            cust = Customer.objects.create(
                customer_name=cname,
                company_name=comp,
                phone=phone,
                contact_person=cp,
                email=email,
                address=f"Shop #{idx*5}, Cloth Market, Faisalabad",
                customer_type=ctype,
                registration_number=f"STRN-700{idx}10-{idx}",
                status=Customer.StatusChoices.ACTIVE,
                created_by=user,
                updated_by=user,
            )
            customers.append(cust)
            CustomerBankAccount.objects.create(
                customer=cust,
                bank_name=banks[(idx - 1) % len(banks)].bank_name,
                account_title=cname,
                account_number=f"CUSACC-00{idx}45612",
                branch_name="Cloth Market Branch",
                is_primary=True,
            )

        # 5. Yarn Buyers (5)
        yarn_buyers = []
        for idx in range(1, 6):
            yb = YarnBuyer.objects.create(
                buyer_name=f"Yarn Buyer #{idx} - {['Awan Yarn', 'Bhatti Traders', 'Cheema Mills', 'Dar Spinning', 'Elahi Yarn'][idx-1]}",
                company_name=f"YB Enterprises {idx}",
                phone_no=f"+92 300 555010{idx}",
                email=f"yb{idx}@yarnmarket.pk",
                address=f"Yarn Market Block {idx}, Faisalabad",
                city="Faisalabad",
                country="Pakistan",
                status="Active",
                created_by=user,
                updated_by=user,
            )
            yarn_buyers.append(yb)

        # 6. Yarn Name (5), Yarn Type (5), Yarn Count (5)
        yarn_names = [
            YarnName.objects.create(name=n, description=f"{n} weaving yarn", status="Active", created_by=user, updated_by=user)
            for n in ["Cotton Combed", "Carded Cotton", "PC 65/35 Blend", "CVC 60/40", "Organic Cotton"]
        ]
        yarn_types = [
            YarnType.objects.create(name=t, description=f"{t} grade", status="Active", created_by=user, updated_by=user)
            for t in ["Warp", "Weft", "Compact", "Ring Spun", "Slub"]
        ]
        yarn_counts = [
            YarnCount.objects.create(name=c, description=f"Count {c}", status="Active", created_by=user, updated_by=user)
            for c in ["40/1", "30/1", "20/1", "60/1", "40/2"]
        ]

        # 7. Sizing Units (5) & Warping Units (5)
        sizings = [
            Sizing.objects.create(
                sizing_name=name,
                contact_person=f"Master {name.split()[0]}",
                phone_no=f"+92 321 777020{idx}",
                email=f"sizing{idx}@factory.pk",
                address=f"Sargodha Road Unit {idx}, Faisalabad",
                status="Active",
                created_by=user,
                updated_by=user,
            )
            for idx, name in enumerate(
                ["Bismillah Sizing Unit", "Madina Sizing Works", "Rehman Sizing Mills", "National Sizing Co", "Starlight Sizing Unit"],
                start=1,
            )
        ]
        warpings = [
            Warping.objects.create(
                warping_name=name,
                contact_person=f"Ustad {name.split()[0]}",
                phone_no=f"+92 333 888030{idx}",
                email=f"warping{idx}@factory.pk",
                address=f"Jhang Road Block {idx}, Faisalabad",
                status="Active",
                created_by=user,
                updated_by=user,
            )
            for idx, name in enumerate(
                ["Pak Warping Unit", "Sultan Warping Works", "Ghousia Warping Mill", "Hilal Warping Unit", "City Warping Works"],
                start=1,
            )
        ]

        # 8. Cloth Qualities / ClothName (5)
        cloth_specs = [
            ("40x40 / 72x68 / 63\"", "40/1", "40/1", Decimal("72.00"), Decimal("68.00"), Decimal("63.00")),
            ("30x30 / 68x64 / 63\"", "30/1", "30/1", Decimal("68.00"), Decimal("64.00"), Decimal("63.00")),
            ("40x40 / 80x72 / 98\"", "40/1", "40/1", Decimal("80.00"), Decimal("72.00"), Decimal("98.00")),
            ("20x20 / 60x60 / 63\"", "20/1", "20/1", Decimal("60.00"), Decimal("60.00"), Decimal("63.00")),
            ("60x60 / 92x88 / 65\"", "60/1", "60/1", Decimal("92.00"), Decimal("88.00"), Decimal("65.00")),
        ]
        cloth_names = []
        for cname, wc, wec, rc, pc, rw in cloth_specs:
            cn = ClothName.objects.create(
                name=cname,
                warp_count=wc,
                weft_count=wec,
                reed_count=rc,
                pick_count=pc,
                reed_width=rw,
                description=f"Standard woven quality {cname}",
                created_by=user,
                updated_by=user,
            )
            cloth_names.append(cn)

        # 9. Looms (15): 5 for active production, 5 cycled/completed -> available, 3 extra available, 1 maintenance, 1 inactive
        looms = []
        for idx in range(1, 16):
            status = Loom.StatusChoices.AVAILABLE
            if idx == 14:
                status = Loom.StatusChoices.MAINTENANCE
            elif idx == 15:
                status = Loom.StatusChoices.INACTIVE
            looms.append(
                Loom.objects.create(
                    loom_code=f"L-{idx:03d}",
                    loom_name=f"Airjet Loom {idx:02d}",
                    model_number=f"TSUDAKOMA-ZAX-{idx}",
                    width=Decimal("63.00") if idx != 3 else Decimal("98.00"),
                    installation_date=today - timedelta(days=365),
                    location=f"Hall {'A' if idx <= 8 else 'B'} - Bay {idx}",
                    status=status,
                    notes=f"High speed weaving loom #{idx}",
                    created_by=user,
                    updated_by=user,
                )
            )

        # 10. Beams (25)
        beams = []
        for idx in range(1, 26):
            beams.append(
                Beam.objects.create(
                    beam_name=f"Warp Beam {idx:02d}",
                    beam_number=f"BM-{idx:03d}",
                    yarn_count=yarn_counts[(idx - 1) % 5].name,
                    warp_count=40,
                    total_ends=4500 + idx * 50,
                    length=Decimal("2200.00"),
                    width=Decimal("63.00"),
                    weight=Decimal("320.00"),
                    status=Beam.StatusChoices.AVAILABLE,
                    notes=f"Flange beam #{idx:02d}",
                    created_by=user,
                    updated_by=user,
                )
            )

        # 11. Yarn Intakes (6) -> Creates 5+ YarnStock pools + 5 YarnSupplierPayments
        intakes = []
        intake_specs = [
            (yarn_names[0], yarn_types[0], yarn_counts[0], suppliers[0], "YIN-2026-001", 120, 24, Decimal("45.36"), Decimal("295.00"), "Self"),
            (yarn_names[1], yarn_types[1], yarn_counts[1], suppliers[1], "YIN-2026-002", 120, 24, Decimal("45.36"), Decimal("275.00"), "Self"),
            (yarn_names[2], yarn_types[2], yarn_counts[2], suppliers[2], "YIN-2026-003", 120, 24, Decimal("45.36"), Decimal("260.00"), "Self"),
            (yarn_names[3], yarn_types[3], yarn_counts[3], suppliers[3], "YIN-2026-004", 120, 24, Decimal("45.36"), Decimal("335.00"), "Self"),
            (yarn_names[4], yarn_types[4], yarn_counts[4], suppliers[4], "YIN-2026-005", 120, 24, Decimal("45.36"), Decimal("310.00"), "Self"),
            (yarn_names[0], yarn_types[0], yarn_counts[0], suppliers[0], "YIN-2026-006", 60, 24, Decimal("45.36"), Decimal("298.00"), "Self"),
        ]
        for idx, (yn, yt, yc, sup, set_no, bags, cpb, wpb, rplb, ptype) in enumerate(intake_specs, start=1):
            stock = get_or_create_yarn_stock(
                yarn_name=yn, yarn_type=yt, yarn_count=yc, production_type=ptype, user=user
            )
            intake = YarnIntake(
                yarn_name=yn,
                yarn_type=yt,
                yarn_count=yc,
                set_no=set_no,
                intake_date=today - timedelta(days=25 - idx),
                supplier=sup,
                stock=stock,
                production_type=ptype,
                bags=bags,
                cones_per_bag=cpb,
                rate_per_lb=rplb,
                weight_per_bag_kg=wpb,
                created_by=user,
                updated_by=user,
            )
            intake.calculate_intake_fields()
            intake.init_remaining_stock()
            intake.save()
            recalculate_yarn_stock(YarnStock.objects.select_for_update().get(pk=stock.pk))
            intakes.append(intake)

        # 5 YarnSupplierPayments linked to BankAccounts
        for idx in range(5):
            intake = intakes[idx]
            pay_amt = Decimal("500000.00") + (idx * Decimal("50000.00"))
            YarnSupplierPayment.objects.create(
                supplier=intake.supplier,
                yarn_intake=intake,
                bank_account=banks[idx],
                amount=pay_amt,
                payment_date=today - timedelta(days=20 - idx),
                payment_method=YarnSupplierPayment.PaymentMethod.ONLINE_TRANSFER,
                reference_number=f"YSUP-PAY-{idx+1:03d}",
                notes=f"Partial yarn batch settlement for {intake.set_no}",
                created_by=user,
            )

        # 12. BGradeYarn (5)
        b_grades = []
        for idx in range(5):
            kg_val = Decimal("120.00") + Decimal(idx * 15)
            bg = BGradeYarn.objects.create(
                yarn_name=yarn_names[idx],
                yarn_type=yarn_types[idx],
                yarn_count=yarn_counts[idx],
                production_type="Self",
                cones=48 + idx * 6,
                weight_kg=kg_val,
                weight_lb=(kg_val * Decimal("2.20462")).quantize(Decimal("0.000001")),
                lot_number=f"BG-LOT-{idx+1:03d}",
                entry_date=today - timedelta(days=18 - idx),
                remarks=f"Leftover sizing/warping B-grade cones #{idx+1}",
                created_by=user,
                updated_by=user,
            )
            b_grades.append(bg)

        # 13. YarnOutcomes:
        #   - 5 Sizing outcomes (each takes 2 beams: beams[idx*2], beams[idx*2+1]) -> returned via 5 SizingOutcomes!
        #   - 5 Warping outcomes (each takes 1 beam: beams[10+idx], plus 1 BGrade item) -> returned via 5 Warping SizingOutcomes!
        #   - 5 Weft/Sold outcomes
        sizing_outcomes = []
        for idx in range(5):
            intake = intakes[idx]
            yo = YarnOutcome.objects.create(
                stock=intake.stock,
                outcome_type=YarnOutcome.OutcomeTypeChoices.SIZING,
                outcome_bags=20,
                outcome_cones_per_bag=24,
                outcome_weight_per_bag_kg=intake.weight_per_bag_kg,
                sizing=sizings[idx],
                outcome_date=today - timedelta(days=16 - idx),
                notes=f"Sizing dispatch for Set-{idx+1:03d}",
                created_by=user,
                updated_by=user,
            )
            YarnOutcomeItem.objects.create(
                yarn_outcome=yo,
                yarn_intake=intake,
                bags=20,
                cones_per_bag=24,
                weight_per_bag_kg=intake.weight_per_bag_kg,
            )
            yo.calculate_outcome_fields()
            yo.save()
            recalculate_yarn_intake_stock(YarnIntake.objects.select_for_update().get(pk=intake.pk))

            pair_beams = [beams[idx * 2], beams[idx * 2 + 1]]
            assign_beams_to_outcome(outcome=yo, beam_ids=[b.id for b in pair_beams], user=user)

            # Create SizingOutcome returning the 2 beams (both become LOADED!)
            b_lengths = {str(pair_beams[0].id): 2000, str(pair_beams[1].id): 2000}
            so = create_sizing_outcome(
                yarn_outcome=yo,
                outcome_date=today - timedelta(days=14 - idx),
                remarks=f"Returned sized set SET-{idx+1:03d}",
                beam_ids=[b.id for b in pair_beams],
                beam_yarn_length=b_lengths,
                user=user,
                set_no=f"SET-{idx+1:03d}",
                bill_number=f"SBILL-{idx+1:04d}",
                sizing_name=sizings[idx].sizing_name,
                total_bags_on_sizing=20,
                bag_packing_cone=24,
                total_cones=480,
                return_bags=Decimal("1.000000"),
                return_cones=Decimal("4.000000"),
                width=cloth_names[idx].reed_width,
                set_length_meter=Decimal("4000.0000"),
                total_tarr=int(cloth_names[idx].reed_count * cloth_names[idx].reed_width / 2) if idx < 4 else 5980,
                yarn_beam="2 Beams",
                count=yarn_counts[idx].name,
                total_set_lumbai=Decimal("4000.000000"),
                total_set_shortage=Decimal("2.000000"),
                rate_per_kg=Decimal("48.000000"),
                net_weight_kg=Decimal("820.0000"),
                total_rate=Decimal("39360.00"),
                amount_paid=Decimal("20000.00"),
            )
            sizing_outcomes.append(so)

        # 5 Warping outcomes + 5 Warping SizingOutcomes + 5 BGrade items consumed
        for idx in range(5):
            intake = intakes[idx]
            yo_w = YarnOutcome.objects.create(
                stock=intake.stock,
                outcome_type=YarnOutcome.OutcomeTypeChoices.WARPING,
                outcome_bags=12,
                outcome_cones_per_bag=24,
                outcome_weight_per_bag_kg=intake.weight_per_bag_kg,
                warping=warpings[idx],
                outcome_date=today - timedelta(days=12 - idx),
                notes=f"Warping dispatch WRP-{idx+1:03d}",
                created_by=user,
                updated_by=user,
            )
            YarnOutcomeItem.objects.create(
                yarn_outcome=yo_w,
                yarn_intake=intake,
                bags=12,
                cones_per_bag=24,
                weight_per_bag_kg=intake.weight_per_bag_kg,
            )
            bg = b_grades[idx]
            YarnOutcomeBGradeItem.objects.create(
                yarn_outcome=yo_w,
                b_grade_yarn=bg,
                cones=6,
                weight_kg=Decimal("10.000000"),
                weight_lb=Decimal("22.046200"),
            )
            bg.cones = max(0, bg.cones - 6)
            bg.weight_kg = max(Decimal("0"), bg.weight_kg - Decimal("10.000000"))
            bg.weight_lb = max(Decimal("0"), bg.weight_lb - Decimal("22.046200"))
            bg.save(update_fields=["cones", "weight_kg", "weight_lb", "updated_at"])

            yo_w.calculate_outcome_fields()
            yo_w.save()
            recalculate_yarn_intake_stock(YarnIntake.objects.select_for_update().get(pk=intake.pk))

            w_beam = beams[10 + idx]
            assign_beams_to_outcome(outcome=yo_w, beam_ids=[w_beam.id], user=user)
            create_sizing_outcome(
                yarn_outcome=yo_w,
                outcome_date=today - timedelta(days=10 - idx),
                remarks=f"Warping return WRP-{idx+1:03d}",
                beam_ids=[w_beam.id],
                beam_yarn_length={str(w_beam.id): 1800},
                user=user,
                set_no=f"WRP-{idx+1:03d}",
                bill_number=f"WBILL-{idx+1:04d}",
                sizing_name=warpings[idx].warping_name,
                total_bags_on_sizing=12,
                bag_packing_cone=24,
                total_cones=288,
                width=cloth_names[idx].reed_width,
                set_length_meter=Decimal("1800.0000"),
                count=yarn_counts[idx].name,
                total_set_lumbai=Decimal("1800.000000"),
                total_set_shortage=Decimal("1.500000"),
                rate_per_kg=Decimal("32.000000"),
                net_weight_kg=Decimal("500.0000"),
                total_rate=Decimal("16000.00"),
                amount_paid=Decimal("8000.00"),
            )

        # Leave 5 beams (beams[20..24]) in SIZING status on an extra outcome? No, keep 5 beams AVAILABLE (15..19) & 5 SIZING (20..24)
        for idx in range(5):
            intake = intakes[idx]
            otype = YarnOutcome.OutcomeTypeChoices.WEFT if idx < 3 else YarnOutcome.OutcomeTypeChoices.SOLD
            yo_extra = YarnOutcome.objects.create(
                stock=intake.stock,
                outcome_type=otype,
                outcome_bags=8,
                outcome_cones_per_bag=24,
                outcome_weight_per_bag_kg=intake.weight_per_bag_kg,
                yarn_buyer=yarn_buyers[idx] if otype == YarnOutcome.OutcomeTypeChoices.SOLD else None,
                outcome_date=today - timedelta(days=8 - idx),
                notes=f"{otype} dispatch #{idx+1}",
                created_by=user,
                updated_by=user,
            )
            YarnOutcomeItem.objects.create(
                yarn_outcome=yo_extra,
                yarn_intake=intake,
                bags=8,
                cones_per_bag=24,
                weight_per_bag_kg=intake.weight_per_bag_kg,
            )
            yo_extra.calculate_outcome_fields()
            yo_extra.save()
            recalculate_yarn_intake_stock(YarnIntake.objects.select_for_update().get(pk=intake.pk))

        # Put beams[20..24] at sizing status on sizing outcomes for realism
        for idx in range(5):
            b = beams[20 + idx]
            b.status = Beam.StatusChoices.SIZING
            b.sizing = sizings[idx]
            b.save(update_fields=["status", "sizing", "updated_at"])

        # 14. Mount Beams on Looms (10 BeamLoadings total):
        #   - 5 active (beams[0], beams[2], beams[4], beams[6], beams[8] on looms[0..4]) -> active on Loom Floor!
        #   - 5 cycled + dismounted (beams[1], beams[3], beams[5], beams[7], beams[9] on looms[5..9]) -> 5 BeamDismountReconciliation records!
        active_loadings = []
        dismount_loadings = []

        for idx in range(5):
            so = sizing_outcomes[idx]
            cn = cloth_names[idx]

            # Active loading on looms[0..4]
            b_active = beams[idx * 2]
            l_active = looms[idx]
            ld_active = load_beam_onto_loom(
                sizing_outcome=so,
                beam_or_id=b_active,
                loom_or_id=l_active,
                cloth_name=cn,
                shortage=Decimal("2.00"),
                lakhai=Decimal("5.00"),
                warping_sizing_cost_per_meter=Decimal("10.00"),
                warp_rate_per_meter=Decimal("58.50") + Decimal(idx * 2),
                warp_weight_per_meter=Decimal("0.215000"),
                production_per_day=Decimal("285.00"),
                loom_rpm=Decimal("550.00"),
                working_hours=Decimal("24.00"),
                sizing_bill=so.total_rate,
                likhai_cost=Decimal("10000.00"),
                expected_length=Decimal("1960.000000"),
                installation_date=today - timedelta(days=9 - idx),
                user=user,
            )
            active_loadings.append(ld_active)

            # Second beam of each set mounted on looms[5..9], cut patches, record production, then dismount
            b_done = beams[idx * 2 + 1]
            l_done = looms[5 + idx]
            ld_done = load_beam_onto_loom(
                sizing_outcome=so,
                beam_or_id=b_done,
                loom_or_id=l_done,
                cloth_name=cn,
                shortage=Decimal("2.00"),
                lakhai=Decimal("5.00"),
                warping_sizing_cost_per_meter=Decimal("10.00"),
                warp_rate_per_meter=Decimal("58.50") + Decimal(idx * 2),
                warp_weight_per_meter=Decimal("0.215000"),
                production_per_day=Decimal("285.00"),
                loom_rpm=Decimal("550.00"),
                working_hours=Decimal("24.00"),
                sizing_bill=so.total_rate,
                likhai_cost=Decimal("10000.00"),
                expected_length=Decimal("1960.000000"),
                installation_date=today - timedelta(days=13 - idx),
                user=user,
            )
            dismount_loadings.append(ld_done)

        # 15. Record Production (10 entries: 5 active, 5 dismounted) + Cut Cloth Patches (25 patches: 5 per quality)
        patches_by_quality = {cn.id: [] for cn in cloth_names}
        for idx in range(5):
            ld_done = dismount_loadings[idx]
            ld_active = active_loadings[idx]
            cn = cloth_names[idx]

            # Record Production entries (10 total)
            record_production_entry(
                beam_loading_or_id=ld_done,
                production_date=today - timedelta(days=11 - idx),
                meters_produced=Decimal("1920.00"),
                shift="Morning",
                operator_name=f"Operator {idx+1}",
                remarks="Completed beam run",
                beam_emptied=False,
                user=user,
            )
            record_production_entry(
                beam_loading_or_id=ld_active,
                production_date=today - timedelta(days=3),
                meters_produced=Decimal("640.00"),
                shift="Night",
                operator_name=f"Operator {idx+6}",
                remarks="Active shift production",
                beam_emptied=False,
                user=user,
            )

            # Cut 3 patches from completed loading + 2 patches from active loading = 5 patches per quality (25 total)
            for p_seq in range(1, 4):
                p = create_cloth_patch(
                    beam_loading_or_id=ld_done,
                    patch_number=f"patch-{ld_done.sizing_outcome.set_no.lower()}-{ld_done.loom.loom_code.lower()}--{p_seq:04d}",
                    cloth_name_or_id=cn,
                    patch_date=today - timedelta(days=11 - idx),
                    productive_length=Decimal("640.000000"),
                    bundle_count=1,
                    remarks=f"Completed beam roll #{p_seq}",
                    user=user,
                )
                patches_by_quality[cn.id].append(p)

            for p_seq in range(1, 3):
                p = create_cloth_patch(
                    beam_loading_or_id=ld_active,
                    patch_number=f"patch-{ld_active.sizing_outcome.set_no.lower()}-{ld_active.loom.loom_code.lower()}--{p_seq:04d}",
                    cloth_name_or_id=cn,
                    patch_date=today - timedelta(days=2),
                    productive_length=Decimal("320.000000"),
                    bundle_count=1,
                    remarks=f"Active loom roll #{p_seq}",
                    user=user,
                )
                patches_by_quality[cn.id].append(p)

            # Dismount the completed loading (creates 5 BeamDismountReconciliation rows)
            dismount_beam_loading(
                beam_loading_or_id=ld_done,
                dismount_date=today - timedelta(days=9 - idx),
                remarks=f"Beam finished on {ld_done.loom.loom_code}",
                is_beam_finished=(idx != 4),
                remaining_beam_length=Decimal("40.00") if idx == 4 else None,
                user=user,
            )

        # 16. Clean & Defected Cloth Allocations:
        #   For each quality (5 patches: 3x 640m, 2x 320m):
        #     - Patch 0 (640m): 625m Clean + 15m Defect -> dispatched in Outgoing!
        #     - Patch 1 (640m): 640m Clean -> dispatched in Outgoing!
        #     - Patch 2 (640m): 630m Clean + 10m Defect -> stays In Stock (Clean stock available!)
        #     - Patch 3 (320m): 320m Clean -> stays In Stock (Clean stock available!)
        #     - Patch 4 (320m): Unallocated -> shows in Pending Raw Patches!
        for idx, cn in enumerate(cloth_names):
            stock = ClothStock.objects.get(cloth_name=cn)
            q_patches = patches_by_quality[cn.id]

            create_defected_cloth_stock(
                cloth_stock_or_id=stock,
                cloth_patch_or_id=q_patches[0],
                defect_type="Broken Pick",
                total_length=Decimal("15.000000"),
                stock_date=today - timedelta(days=8 - idx),
                defect_description="Minor weft breakage at start of than",
                user=user,
            )
            create_clean_cloth_stock(
                cloth_stock_or_id=stock,
                cloth_patch_or_id=q_patches[0],
                total_length=Decimal("625.000000"),
                stock_date=today - timedelta(days=8 - idx),
                remarks="Clean graded after defect cut",
                user=user,
            )
            create_clean_cloth_stock(
                cloth_stock_or_id=stock,
                cloth_patch_or_id=q_patches[1],
                total_length=Decimal("640.000000"),
                stock_date=today - timedelta(days=8 - idx),
                remarks="100% clean A-grade roll",
                user=user,
            )
            create_defected_cloth_stock(
                cloth_stock_or_id=stock,
                cloth_patch_or_id=q_patches[2],
                defect_type="Oil Stain",
                total_length=Decimal("10.000000"),
                stock_date=today - timedelta(days=4),
                defect_description="Edge oil spot removed",
                user=user,
            )
            create_clean_cloth_stock(
                cloth_stock_or_id=stock,
                cloth_patch_or_id=q_patches[2],
                total_length=Decimal("630.000000"),
                stock_date=today - timedelta(days=4),
                remarks="Clean stock ready for sale",
                user=user,
            )
            create_clean_cloth_stock(
                cloth_stock_or_id=stock,
                cloth_patch_or_id=q_patches[3],
                total_length=Decimal("320.000000"),
                stock_date=today - timedelta(days=2),
                remarks="Fresh loom cut graded clean",
                user=user,
            )

        # 17. ClothOutgoing (5 dispatches -> 10 ClothOutgoingItem + 5 ClothSale)
        #     & ClothCustomerPayment (>= 5 payments: 3 Cash auto-created + 2 Credit partial payments)
        sales_created = []
        for idx, cn in enumerate(cloth_names):
            q_patches = patches_by_quality[cn.id]
            is_credit = idx >= 3
            outgoing = create_cloth_outgoing(
                cloth_name_or_id=cn,
                patch_ids=[q_patches[0].id, q_patches[1].id],
                outgoing_date=today - timedelta(days=6 - idx),
                customer_or_id=customers[idx],
                rate_per_meter=Decimal("155.00") + Decimal(idx * 10),
                payment_type="Credit" if is_credit else "Cash",
                credit_days=15 if is_credit else None,
                payment_method="Online Transfer" if not is_credit else "Cash",
                bank_account_or_id=banks[idx] if not is_credit else None,
                reference_number=f"OUT-REF-{idx+1:03d}",
                vehicle_no=f"FDW-{1200 + idx * 17}",
                remarks=f"Dispatched 2 A-grade Thans to {customers[idx].customer_name}",
                user=user,
            )
            if outgoing.cloth_sale:
                sales_created.append((idx, outgoing.cloth_sale))

        # Add partial receipts against the 2 Credit sales so ClothCustomerPayment also has 5 records
        for idx, sale in sales_created:
            if sale.payment_type == ClothSale.PaymentTypeChoices.CREDIT:
                partial_amt = (sale.total_amount * Decimal("0.40")).quantize(Decimal("0.01"))
                ClothCustomerPayment.objects.create(
                    customer=sale.customer,
                    cloth_sale=sale,
                    bank_account=banks[idx],
                    amount=partial_amt,
                    payment_date=today - timedelta(days=1),
                    payment_method=ClothCustomerPayment.PaymentMethod.ONLINE_TRANSFER,
                    reference_number=f"CUST-PART-{idx+1:03d}",
                    cheque_status=ClothCustomerPayment.ChequeStatus.APPROVED,
                    notes=f"Partial advance settlement against {sale.invoice_number}",
                    created_by=user,
                )

        # 18. General Store Inventory CRUDs (5 each)
        inv_categories = [
            InventoryCategory.objects.create(name=name, description=f"{name} inventory", created_by=user)
            for name in ["Loom Spare Parts", "Lubricants & Oils", "Electrical Components", "Sizing Auxiliaries", "Workshop Tools"]
        ]
        inv_units = [
            InventoryUnit.objects.create(name=n, abbreviation=abbr)
            for n, abbr in [("Pieces", "pcs"), ("Liters", "L"), ("Kilograms", "kg"), ("Meters", "m"), ("Boxes", "box")]
        ]
        inv_item_specs = [
            ("Picker Stick Assembly", inv_categories[0], inv_units[0], Decimal("40"), Decimal("10"), Decimal("850.00")),
            ("Loom Spindle Oil ISO-68", inv_categories[1], inv_units[1], Decimal("200"), Decimal("50"), Decimal("620.00")),
            ("Proximity Sensor 24V", inv_categories[2], inv_units[0], Decimal("25"), Decimal("5"), Decimal("1450.00")),
            ("Modified Maize Starch", inv_categories[3], inv_units[2], Decimal("500"), Decimal("100"), Decimal("240.00")),
            ("Allen Key & Spanner Set", inv_categories[4], inv_units[4], Decimal("15"), Decimal("3"), Decimal("3200.00")),
        ]
        inv_items = []
        for idx, (iname, cat, unit, open_stk, min_stk, pprice) in enumerate(inv_item_specs, start=1):
            it = InventoryItem.objects.create(
                item_name=iname,
                category=cat,
                unit=unit,
                description=f"Standard factory stock: {iname}",
                storage_location=f"Store Rack {chr(64+idx)}-{idx}",
                opening_stock=open_stk,
                minimum_stock_level=min_stk,
                current_stock=open_stk,
                purchase_price=pprice,
                preferred_supplier=suppliers[5],
                status=InventoryItem.StatusChoices.ACTIVE,
                created_by=user,
                updated_by=user,
            )
            create_opening_stock_ledger(it, user)
            inv_items.append(it)

        # 5 InventoryPurchases + 5 InventoryPurchaseItems + Confirm + 5 InventoryPayments
        for idx in range(5):
            it = inv_items[idx]
            qty = Decimal("20.0000")
            line_total = (qty * it.purchase_price).quantize(Decimal("0.01"))
            po = InventoryPurchase.objects.create(
                supplier=suppliers[idx],
                purchase_date=today - timedelta(days=15 - idx),
                reference_number=f"BILL-INV-{idx+1:03d}",
                notes=f"Replenishment order #{idx+1} for {it.item_name}",
                total_amount=line_total,
                amount_paid=Decimal("0.00"),
                amount_due=line_total,
                payment_status=InventoryPurchase.PaymentStatusChoices.PENDING,
                status=InventoryPurchase.StatusChoices.DRAFT,
                created_by=user,
            )
            InventoryPurchaseItem.objects.create(
                purchase=po,
                inventory_item=it,
                quantity=qty,
                unit_price=it.purchase_price,
                total_price=line_total,
            )
            confirm_purchase(po, user)
            record_purchase_payment(
                po,
                {
                    "payment_amount": (line_total * Decimal("0.50")).quantize(Decimal("0.01")) if idx % 2 == 0 else line_total,
                    "payment_date": today - timedelta(days=10 - idx),
                    "payment_method": "Online Transfer",
                    "bank_account": banks[idx].id,
                    "reference_number": f"INVPAY-{idx+1:03d}",
                    "notes": f"Settlement for {po.purchase_number}",
                },
                user=user,
            )

        # 5 InventoryTransactions (Stock Out)
        for idx in range(5):
            it = inv_items[idx]
            tx = InventoryTransaction.objects.create(
                transaction_date=today - timedelta(days=5 - idx),
                inventory_item=it,
                transaction_type=InventoryTransaction.TransactionTypeChoices.STOCK_OUT,
                quantity=Decimal("5.0000"),
                notes=f"Issued to weaving floor for loom {looms[idx].loom_code}",
                issued_to=f"Technician {idx+1}",
                related_area=f"Hall A - Loom {looms[idx].loom_code}",
                created_by=user,
            )
            process_transaction(tx, user)

        # 19. Worker Salary & Attendance CRUDs (5 Workers, 25 Attendances, 5 Advances, 5 SalaryPeriods, 5 SalaryPayments)
        worker_specs = [
            ("Imran Ali", "33100-1122334-1", "0300-7112201", Worker.LoomTypeChoices.POWER_LOOM, Decimal("1600.00"), Decimal("0.00"), "Senior Weaver"),
            ("Rashid Mehmood", "33100-2233445-3", "0301-7112202", Worker.LoomTypeChoices.POWER_LOOM, Decimal("1500.00"), Decimal("0.00"), "Power Loom Weaver"),
            ("Muhammad Usman", "33100-3344556-5", "0302-7112203", Worker.LoomTypeChoices.POWER_LOOM, Decimal("1550.00"), Decimal("0.00"), "Shift Fitter"),
            ("Niaz Ahmed", "33100-4455667-7", "0303-7112204", Worker.LoomTypeChoices.MANUAL_LOOM, Decimal("0.00"), Decimal("18.50"), "Manual Loom Master"),
            ("Sajid Hussain", "33100-5566778-9", "0304-7112205", Worker.LoomTypeChoices.MANUAL_LOOM, Decimal("0.00"), Decimal("17.00"), "Manual Loom Weaver"),
        ]
        for idx, (wname, cnic, phone, ltype, dwage, pmrate, desig) in enumerate(worker_specs, start=1):
            w = Worker.objects.create(
                name=wname,
                cnic=cnic,
                phone=phone,
                loom_type=ltype,
                daily_wage_rate=dwage,
                per_meter_rate=pmrate,
                preferred_payment_cycle=Worker.PaymentCycleChoices.WEEKLY,
                designation=desig,
                status=Worker.StatusChoices.ACTIVE,
                joining_date=today - timedelta(days=180),
                address=f"Chak Jhumra Road, House #{idx*4}, Faisalabad",
                created_by=user,
            )
            # 5 days attendance
            for d_off in range(7, 2, -1):
                att_date = today - timedelta(days=d_off)
                att_status = WorkerAttendance.AttendanceStatusChoices.HALF_DAY if d_off == 4 and idx == 2 else WorkerAttendance.AttendanceStatusChoices.PRESENT
                record_daily_attendance(
                    worker=w,
                    date=att_date,
                    status=att_status,
                    meters_produced=Decimal("85.00") if ltype == Worker.LoomTypeChoices.MANUAL_LOOM else Decimal("0.00"),
                    notes=f"Shift log day {8 - d_off}",
                    user=user,
                )
            # Advance
            record_worker_advance(
                worker=w,
                amount=Decimal("2000.00"),
                advance_date=today - timedelta(days=5),
                payment_method="Online Transfer",
                bank_account=banks[idx - 1],
                notes=f"Weekly kharchi advance for {wname}",
                user=user,
            )
            # Finalize Salary Period
            sp = finalize_salary_period(
                worker=w,
                start_date=today - timedelta(days=7),
                end_date=today - timedelta(days=3),
                payment_cycle=Worker.PaymentCycleChoices.WEEKLY,
                overtime_amount=Decimal("500.00"),
                notes=f"Weekly salary settlement for {wname}",
                user=user,
            )
            # Salary Payment
            pay_amt = min(Decimal("4000.00"), sp.net_payable_balance) if sp.net_payable_balance > Decimal("0") else Decimal("2500.00")
            record_salary_payment(
                worker=w,
                amount=pay_amt,
                salary_period=sp,
                payment_date=today - timedelta(days=1),
                payment_method="Online Transfer",
                bank_account=banks[idx - 1],
                reference_number=f"SALPAY-{idx:03d}",
                notes=f"Salary disbursement to {wname}",
                user=user,
            )

        # 20. Factory Expenses (5 records)
        expense_specs = [
            ("FESCO Industrial Electricity Bill", Expense.Category.BILLS, Decimal("185000.00"), Expense.PaymentMethod.BANK_TRANSFER, "FESCO Faisalabad", "BILL-ELC-001"),
            ("SNGPL Gas Utility Bill", Expense.Category.BILLS, Decimal("64500.00"), Expense.PaymentMethod.BANK_TRANSFER, "SNGPL Regional Office", "BILL-GAS-002"),
            ("Air-Jet Loom Gear & Spindle Oil", Expense.Category.OIL_EXPENSE, Decimal("42000.00"), Expense.PaymentMethod.CASH, "Shell Industrial Lubricants", "OIL-INV-003"),
            ("Heald Wires & Reed Cleaning Store", Expense.Category.STORE_EXPENSE, Decimal("28500.00"), Expense.PaymentMethod.ONLINE, "Faisalabad Mill Store", "STR-INV-004"),
            ("Generator Diesel & Shed Maintenance", Expense.Category.OTHER, Decimal("35000.00"), Expense.PaymentMethod.CASH, "PSO Fleet Station", "OTH-VCH-005"),
        ]
        for idx, (title, cat, amt, method, paid_to, ref_no) in enumerate(expense_specs):
            Expense.objects.create(
                title=title,
                category=cat,
                amount=amt,
                date=today - timedelta(days=6 - idx),
                payment_method=method,
                bank_account=banks[idx] if method != Expense.PaymentMethod.CASH else None,
                paid_to=paid_to,
                reference_number=ref_no,
                notes=f"Factory operational expense — {title}",
                created_by=user,
                updated_by=user,
            )

        # Ensure audit log has plenty of records
        log_activity(
            request=None,
            action="Seed Database",
            description="Seeded minimum 5 interconnected records across all factory CRUD modules.",
            module="System Seeder",
            status="Success",
            user=user,
        )

    # Print verification table counts
    cur = connection.cursor()
    cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
    for (t,) in cur.fetchall():
        cur.execute(f'SELECT COUNT(*) FROM "{t}"')
        print(f"{t}: {cur.fetchone()[0]}")


if __name__ == "__main__":
    main()
