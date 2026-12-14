import os
import sys
from pathlib import Path

# Add project root to sys.path
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django_setup = False
import django
django.setup()

from django.db import transaction, connection
from django.apps import apps
from accounts.models import User, Role

# Models that should be cleared (all operational & factory data, logs, sessions)
CLEAR_APP_LABELS = {'factory', 'audit_logs'}
ADDITIONAL_MODELS = {'admin.LogEntry', 'sessions.Session'}

def run_clear():
    # Identify target models (all operational & factory data, logs, sessions; preserve accounts/auth)
    target_models = []
    target_tables = set()

    for model in apps.get_models(include_auto_created=True):
        if model._meta.app_label in CLEAR_APP_LABELS or model._meta.label in ADDITIONAL_MODELS:
            target_models.append(model)
            target_tables.add(model._meta.db_table)

    sorted_tables = sorted(target_tables)
    print(f"Found {len(target_models)} models ({len(sorted_tables)} tables) to clear.")
    print(f"Active DB host: {connection.settings_dict.get('HOST')} / {connection.settings_dict.get('NAME')}")

    print("\nStarting data clearance inside transaction...")
    with transaction.atomic():
        with connection.cursor() as cursor:
            if sorted_tables:
                union_sql = " UNION ALL ".join(
                    f"SELECT '{t}' AS tbl, COUNT(*) AS cnt FROM \"{t}\"" for t in sorted_tables
                )
                cursor.execute(union_sql)
                for tbl, cnt in cursor.fetchall():
                    if cnt > 0:
                        print(f"  [CLEARING] {tbl}: {cnt} record(s)")
                quoted = ", ".join(f'"{t}"' for t in sorted_tables)
                cursor.execute(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE;")
                print(f"\nTruncated {len(sorted_tables)} table(s) and reset all primary key sequences to 1.")

    print("\nDatabase data cleared successfully!")
    print("\nPreserved Users:")
    for u in User.objects.select_related("role").all():
        role_name = u.role.name if u.role else "No Role"
        print(f"  - Username: {u.username} | Email: {u.email} | Superuser: {u.is_superuser} | Role: {role_name}")

    print("\nPreserved Roles:")
    for r in Role.objects.all():
        print(f"  - Role: {r.name} (System: {r.is_system})")

if __name__ == '__main__':
    run_clear()
