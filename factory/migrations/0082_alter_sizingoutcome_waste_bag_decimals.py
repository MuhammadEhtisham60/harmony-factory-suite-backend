from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("factory", "0081_production_set_cost_and_cloth_stock_cost"),
    ]

    operations = [
        migrations.AlterField(
            model_name="sizingoutcome",
            name="empty_bags",
            field=models.DecimalField(
                blank=True,
                decimal_places=4,
                default=Decimal("0.0000"),
                help_text="Number of empty bags",
                max_digits=15,
            ),
        ),
        migrations.AlterField(
            model_name="sizingoutcome",
            name="gule_bags",
            field=models.DecimalField(
                blank=True,
                decimal_places=4,
                default=Decimal("0.0000"),
                help_text="Number of gule bags",
                max_digits=15,
            ),
        ),
        migrations.AlterField(
            model_name="sizingoutcome",
            name="paper_bags",
            field=models.DecimalField(
                blank=True,
                decimal_places=4,
                default=Decimal("0.0000"),
                help_text="Number of paper bags",
                max_digits=15,
            ),
        ),
        migrations.AlterField(
            model_name="sizingoutcome",
            name="waste_bags",
            field=models.DecimalField(
                blank=True,
                decimal_places=4,
                default=Decimal("0.0000"),
                help_text="Number of waste bags",
                max_digits=15,
            ),
        ),
    ]
