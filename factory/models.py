"""
Aggregated models for the factory app.
Imports all models from subpackages so Django core commands (e.g. dumpdata) recognize them.
"""

from factory.purchase.supplier.models import Supplier, SupplierBankAccount
from factory.sales.customer.models import Customer, CustomerBankAccount
from factory.loom.models import Loom, LoomFloorSetting
from factory.beam.models import Beam, BeamLoading, Production, BeamDismountReconciliation
from factory.yarn.yarn_buyer.models import YarnBuyer
from factory.yarn.yarn_name.models import YarnName
from factory.yarn.yarn_type.models import YarnType
from factory.yarn.yarn_count.models import YarnCount
from factory.yarn.yarn_stock.models import YarnStock
from factory.yarn.yarn_intake.models import YarnIntake, YarnOutcome, YarnOutcomeItem, YarnOutcomeBGradeItem
from factory.yarn.sizing.models import Sizing, SizingOutcome, SizingBeamAssignment
from factory.yarn.warping.models import Warping
from factory.yarn.b_grade_yarn.models import BGradeYarn
from factory.cloth.models import ClothName, ClothPatch, ClothPatchSample, ClothStock, CleanClothStock, DefectedClothStock, ClothOutgoing, ClothOutgoingItem
from factory.bank_account.models import BankAccount, BankTransaction
from factory.expense.models import Expense
from factory.sales.customer_ledger.models import ClothSale, ClothCustomerPayment
from factory.inventory.category.models import InventoryCategory
from factory.inventory.unit.models import InventoryUnit
from factory.inventory.item.models import InventoryItem
from factory.inventory.purchase.models import InventoryPurchase, InventoryPurchaseItem
from factory.inventory.transaction.models import InventoryTransaction
from factory.inventory.ledger.models import InventoryLedger, InventoryPayment
from factory.worker_salary.models import (
    Worker,
    WorkerAttendance,
    PowerLoomSalaryPeriod,
    WorkerAdvance,
    WorkerSalaryPayment,
    WorkerSalaryLedger,
)

