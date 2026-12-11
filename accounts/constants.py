"""
Complete Permissions Matrix Schema for ABC Weaving Factory ERP.
"""

MODULE_PERMISSIONS = [
    {
        "module": "dashboard",
        "name": "Dashboard",
        "permissions": [
            {"code": "dashboard.view", "name": "View Dashboard", "description": "View dashboard KPIs and statistics"},
            {"code": "dashboard.export", "name": "Export Dashboard", "description": "Export analytics summary reports"},
        ]
    },
    {
        "module": "user_management",
        "name": "User Management",
        "permissions": [
            {"code": "users.view", "name": "View Users", "description": "View user lists and detailed user profiles"},
            {"code": "users.add", "name": "Add Users", "description": "Create/onboard new user accounts"},
            {"code": "users.edit", "name": "Edit Users", "description": "Update user profile and work data"},
            {"code": "users.delete", "name": "Delete Users", "description": "Delete/deactivate user accounts"},
            {"code": "users.status", "name": "Manage User Status", "description": "Toggle status (Active/Inactive/Suspended/Pending)"},
            {"code": "users.reset_pwd", "name": "Reset Password", "description": "Admin reset password"},
            {"code": "roles.manage", "name": "Manage Roles", "description": "Create/Edit roles and assign permissions"},
            {"code": "activity.view", "name": "View Activities", "description": "Inspect audit trail activity logs"},
        ]
    },
    {
        "module": "raw_manufacturing",
        "name": "Raw Manufacturing",
        "permissions": [
            {"code": "mfg.view", "name": "View Manufacturing", "description": "View raw manufacturing flow & stats"},
            {"code": "mfg.add", "name": "Add Manufacturing Batch", "description": "Add new manufacturing batch records"},
            {"code": "mfg.edit", "name": "Edit Manufacturing Batch", "description": "Modify active manufacturing entries"},
            {"code": "mfg.delete", "name": "Delete Manufacturing Batch", "description": "Delete manufacturing batch records"},
            {"code": "mfg.assign", "name": "Assign Warp Beams", "description": "Assign warp beams to looms"},
            {"code": "mfg.status", "name": "Update Machine Status", "description": "Update machine / batch operational status"},
        ]
    },
    {
        "module": "raw_material",
        "name": "Raw Material",
        "permissions": [
            {"code": "yarn.view", "name": "View Yarn", "description": "View yarn stock and lot numbers"},
            {"code": "yarn.add", "name": "Add Yarn Intake", "description": "Record yarn arrivals and vendor intake"},
            {"code": "yarn.edit", "name": "Edit Yarn Details", "description": "Modify yarn counts, bag rates, weights"},
            {"code": "yarn.delete", "name": "Delete Yarn Intake", "description": "Delete raw material intake entries"},
        ]
    },
    {
        "module": "yarn_buyer",
        "name": "Yarn Buyers",
        "permissions": [
            {"code": "yarn_buyer.view", "name": "View Yarn Buyers", "description": "View yarn buyer list and details"},
            {"code": "yarn_buyer.add", "name": "Add Yarn Buyer", "description": "Create new yarn buyer records"},
            {"code": "yarn_buyer.edit", "name": "Edit Yarn Buyer", "description": "Update yarn buyer details"},
            {"code": "yarn_buyer.delete", "name": "Delete Yarn Buyer", "description": "Delete yarn buyer records"},
        ]
    },
    {
        "module": "sizing",
        "name": "Sizing",
        "permissions": [
            {"code": "sizing.view", "name": "View Sizing Units", "description": "View sizing unit list and details"},
            {"code": "sizing.add", "name": "Add Sizing Unit", "description": "Create new sizing unit records"},
            {"code": "sizing.edit", "name": "Edit Sizing Unit", "description": "Update sizing unit details"},
            {"code": "sizing.delete", "name": "Delete Sizing Unit", "description": "Delete sizing unit records"},
        ]
    },
    {
        "module": "warping",
        "name": "Warping",
        "permissions": [
            {"code": "warping.view", "name": "View Warping Units", "description": "View warping unit list and details"},
            {"code": "warping.add", "name": "Add Warping Unit", "description": "Create new warping unit records"},
            {"code": "warping.edit", "name": "Edit Warping Unit", "description": "Update warping unit details"},
            {"code": "warping.delete", "name": "Delete Warping Unit", "description": "Delete warping unit records"},
        ]
    },
    {
        "module": "yarn_stock",
        "name": "Yarn Stock",
        "permissions": [
            {"code": "yarn_stock.view", "name": "View Yarn Stock", "description": "View shared yarn inventory pools and stock balance"},
            {"code": "yarn_stock.edit", "name": "Reconcile Yarn Stock", "description": "Reconcile and adjust yarn stock pools"},
        ]
    },
    {
        "module": "b_grade_yarn",
        "name": "B-Grade Yarn",
        "permissions": [
            {"code": "b_grade_yarn.view", "name": "View B-Grade Yarn", "description": "View B-grade yarn stock and batches"},
            {"code": "b_grade_yarn.add", "name": "Add B-Grade Yarn", "description": "Create new B-grade yarn records"},
            {"code": "b_grade_yarn.edit", "name": "Edit B-Grade Yarn", "description": "Update B-grade yarn quantities and counts"},
            {"code": "b_grade_yarn.delete", "name": "Delete B-Grade Yarn", "description": "Delete B-grade yarn records"},
        ]
    },
    {
        "module": "yarn_intake",
        "name": "Yarn Intake",
        "permissions": [
            {"code": "yarn_intake.view", "name": "View Yarn Intakes", "description": "View yarn intake records and stock summary"},
            {"code": "yarn_intake.add", "name": "Add Yarn Intake", "description": "Record new yarn intake from supplier"},
            {"code": "yarn_intake.edit", "name": "Edit Yarn Intake", "description": "Modify yarn intake quantities and rates"},
            {"code": "yarn_intake.delete", "name": "Delete Yarn Intake", "description": "Delete yarn intake records"},
        ]
    },
    {
        "module": "yarn_outcome",
        "name": "Yarn Outcome",
        "permissions": [
            {"code": "yarn_outcome.view", "name": "View Yarn Outcomes", "description": "View yarn outcome (sizing/weft/sold) records"},
            {"code": "yarn_outcome.add", "name": "Add Yarn Outcome", "description": "Record yarn dispatched for sizing, weft, or sold"},
            {"code": "yarn_outcome.edit", "name": "Edit Yarn Outcome", "description": "Modify yarn outcome quantities and type"},
            {"code": "yarn_outcome.delete", "name": "Delete Yarn Outcome", "description": "Delete yarn outcome records and return stock"},
        ]
    },
    {
        "module": "suppliers",
        "name": "Suppliers",
        "permissions": [
            {"code": "suppliers.view", "name": "View Suppliers", "description": "View supplier directory, balances, and ledgers"},
            {"code": "suppliers.add", "name": "Add Supplier", "description": "Register new yarn and material suppliers"},
            {"code": "suppliers.edit", "name": "Edit Supplier", "description": "Update supplier profiles, status, and ledger payments"},
            {"code": "suppliers.delete", "name": "Delete Supplier", "description": "Delete inactive supplier records"},
        ]
    },
    {
        "module": "customers",
        "name": "Customers",
        "permissions": [
            {"code": "customers.view", "name": "View Customers", "description": "View customer directory, dues, and cloth ledgers"},
            {"code": "customers.add", "name": "Add Customer", "description": "Register new cloth buyers and customers"},
            {"code": "customers.edit", "name": "Edit Customer", "description": "Update customer details, status, and receipts"},
            {"code": "customers.delete", "name": "Delete Customer", "description": "Delete inactive customer records"},
        ]
    },
    {
        "module": "dropdown_values",
        "name": "Dropdown Values",
        "permissions": [
            {"code": "dropdown_values.view", "name": "View Dropdown Values", "description": "View yarn names, yarn types, yarn counts, and inventory categories"},
            {"code": "dropdown_values.add", "name": "Add Dropdown Value", "description": "Create new master dropdown values"},
            {"code": "dropdown_values.edit", "name": "Edit Dropdown Value", "description": "Update existing dropdown values and status"},
            {"code": "dropdown_values.delete", "name": "Delete Dropdown Value", "description": "Delete inactive dropdown values"},
        ]
    },
    {
        "module": "wastage",
        "name": "Wastage",
        "permissions": [
            {"code": "wastage.view", "name": "View Wastage", "description": "View sizing and warping waste material breakdown by set"},
        ]
    },
    {
        "module": "calculator",
        "name": "Calculator",
        "permissions": [
            {"code": "calculator.view", "name": "Access Calculator", "description": "Access Monthly Expense, Bana (Weft), Tana (Warp), and General calculators"},
        ]
    },
    {
        "module": "beams",
        "name": "Warp Beams",
        "permissions": [
            {"code": "beams.view", "name": "View Warp Beams", "description": "View available and mounted warp beams"},
            {"code": "beams.add", "name": "Add Warp Beam", "description": "Register new warp beams"},
            {"code": "beams.edit", "name": "Edit Warp Beam", "description": "Edit beam length and cuts"},
            {"code": "beams.delete", "name": "Delete Warp Beam", "description": "Delete beam entries"},
            {"code": "beams.assign", "name": "Mount Beam to Loom", "description": "Mount beam on active loom machine"},
        ]
    },
    {
        "module": "looms",
        "name": "Looms",
        "permissions": [
            {"code": "looms.view", "name": "Monitor Looms", "description": "Monitor looms & daily meterage output"},
            {"code": "looms.add", "name": "Register Loom", "description": "Register new loom machines"},
            {"code": "looms.edit", "name": "Edit Loom Info", "description": "Modify loom RPM, model, or status"},
            {"code": "looms.delete", "name": "Decommission Loom", "description": "Decommission / remove loom"},
            {"code": "looms.assign_beam", "name": "Loom Beam Mount/Dismount", "description": "Mount / Dismount beam from loom"},
            {"code": "looms.production", "name": "Log Daily Production", "description": "Log daily fabric meters produced"},
        ]
    },
    {
        "module": "cloth",
        "name": "Cloth Production & Stock",
        "permissions": [
            {"code": "cloth.view", "name": "View Cloth Production", "description": "View cloth patches, raw stock, and cloth names"},
            {"code": "cloth.add", "name": "Add Cloth Production", "description": "Create cloth patches and cloth names"},
            {"code": "cloth.edit", "name": "Edit Cloth Production", "description": "Modify cloth patches and cloth names"},
            {"code": "cloth.delete", "name": "Delete Cloth Production", "description": "Delete cloth patches and cloth names"},
            {"code": "stock.view", "name": "View Cloth Stock", "description": "View consolidated cloth stock, clean stock, and defected stock"},
            {"code": "stock.manage", "name": "Manage Cloth Stock", "description": "Allocate clean and defected stock against patches"},
            {"code": "cloth.dismount", "name": "Dismount Beam & Reconcile", "description": "Dismount beam from loom and reconcile production"},
        ]
    },
    {
        "module": "purchases",
        "name": "Purchases",
        "permissions": [
            {"code": "po.view", "name": "View Purchases", "description": "View purchase orders & vendor invoices"},
            {"code": "po.add", "name": "Create Purchase Order", "description": "Create purchase orders"},
            {"code": "po.edit", "name": "Edit Purchase Order", "description": "Modify purchase order details"},
            {"code": "po.delete", "name": "Cancel Purchase Order", "description": "Cancel purchase orders"},
            {"code": "po.approve", "name": "Approve Purchase Order", "description": "Authorize purchase order payments"},
        ]
    },
    {
        "module": "sales",
        "name": "Sales",
        "permissions": [
            {"code": "sale.view", "name": "View Sales", "description": "View sales orders & fabric billing"},
            {"code": "sale.add", "name": "Create Sales Invoice", "description": "Create client sales invoices"},
            {"code": "sale.edit", "name": "Edit Sales Invoice", "description": "Edit sales invoices"},
            {"code": "sale.delete", "name": "Void Sales Order", "description": "Void sales orders"},
            {"code": "sale.dispatch", "name": "Dispatch Sales Order", "description": "Issue gate passes and mark dispatched"},
        ]
    },
    {
        "module": "bank_accounts",
        "name": "Bank Accounts",
        "permissions": [
            {"code": "bank.view", "name": "View Bank Accounts", "description": "View bank accounts, transaction history, and balance statements"},
            {"code": "bank.add", "name": "Add Bank Account", "description": "Create company bank accounts with opening balance"},
            {"code": "bank.edit", "name": "Edit Bank Account", "description": "Update bank account credentials and settings"},
            {"code": "bank.delete", "name": "Delete Bank Account", "description": "Delete or close bank accounts"},
            {"code": "bank.transaction", "name": "Record Bank Transaction", "description": "Record credit deposits and debit payments"},
        ]
    },
    {
        "module": "expenses",
        "name": "Expenses",
        "permissions": [
            {"code": "expense.view", "name": "View Expenses", "description": "View factory expenses including bills, oil, store, and other expenses"},
            {"code": "expense.add", "name": "Record Expense", "description": "Record new factory expense entries"},
            {"code": "expense.edit", "name": "Edit Expense", "description": "Modify existing factory expense entries"},
            {"code": "expense.delete", "name": "Delete Expense", "description": "Delete factory expense entries"},
        ]
    },
    {
        "module": "inventory",
        "name": "Inventory",
        "permissions": [
            {"code": "inv.view", "name": "Inspect Inventory", "description": "Inspect spare parts and fabric store"},
            {"code": "inv.add", "name": "Add Inventory SKU", "description": "Add inventory SKUs"},
            {"code": "inv.edit", "name": "Edit Inventory SKU", "description": "Edit items and minimum stock limits"},
            {"code": "inv.delete", "name": "Delete Inventory SKU", "description": "Delete inventory items"},
            {"code": "inv.adjust", "name": "Adjust Stock Balance", "description": "Perform stock balance adjustments"},
        ]
    },
    {
        "module": "workforce",
        "name": "Workforce",
        "permissions": [
            {"code": "emp.view", "name": "View Workforce", "description": "View employee directory & wages"},
            {"code": "emp.add", "name": "Onboard Worker", "description": "Onboard factory workers"},
            {"code": "emp.edit", "name": "Edit Worker Details", "description": "Update employee designations & wages"},
            {"code": "emp.delete", "name": "Offboard Worker", "description": "Offboard workers"},
            {"code": "payroll.process", "name": "Process Payroll", "description": "Calculate and generate monthly payroll"},
        ]
    },
    {
        "module": "attendance",
        "name": "Attendance",
        "permissions": [
            {"code": "att.view", "name": "View Attendance", "description": "View daily biometric clock-ins"},
            {"code": "att.mark", "name": "Record Manual Attendance", "description": "Record manual check-in / late entries"},
            {"code": "att.edit", "name": "Edit Clock Timestamps", "description": "Edit clock-in / clock-out timestamps"},
            {"code": "att.export", "name": "Export Attendance", "description": "Export attendance sheets"},
        ]
    },
    {
        "module": "reports",
        "name": "Reports",
        "permissions": [
            {"code": "rep.view", "name": "Access Reports", "description": "Access reporting analytics"},
            {"code": "rep.generate", "name": "Generate Reports", "description": "Run date-range financial & mfg queries"},
            {"code": "rep.export", "name": "Export Reports", "description": "Download formal balance & stock PDFs"},
        ]
    },
    {
        "module": "settings",
        "name": "Settings",
        "permissions": [
            {"code": "settings.view", "name": "View Settings", "description": "View ERP configuration"},
            {"code": "settings.company", "name": "Company Settings", "description": "Update company registration & address"},
            {"code": "settings.security", "name": "Security Settings", "description": "Configure 2FA, session timeouts & audit rules"},
        ]
    },
]

# Flat list of all valid permission codes
ALL_PERMISSION_CODES = [
    perm["code"]
    for group in MODULE_PERMISSIONS
    for perm in group["permissions"]
]

# Lookup map from permission code to metadata
PERMISSION_LOOKUP = {
    perm["code"]: {
        "code": perm["code"],
        "name": perm["name"],
        "description": perm["description"],
        "module": group["module"],
        "module_name": group["name"],
    }
    for group in MODULE_PERMISSIONS
    for perm in group["permissions"]
}
