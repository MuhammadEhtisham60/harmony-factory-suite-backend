from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("factory", "0082_alter_sizingoutcome_waste_bag_decimals"),
    ]

    operations = [
        migrations.AddField(
            model_name="sizingoutcome",
            name="one_empty_cone_weight",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=Decimal("0.000000"),
                help_text="Tare weight of one empty cone (kg)",
                max_digits=15,
            ),
        ),
        migrations.AddField(
            model_name="sizingoutcome",
            name="return_cones_weight_with_yarn",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=Decimal("0.000000"),
                help_text="Gross weight of returned cones with yarn (kg)",
                max_digits=15,
            ),
        ),
        migrations.AddField(
            model_name="sizingoutcome",
            name="return_cones_weight_without_yarn",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=Decimal("0.000000"),
                help_text="Tare weight of returned cones without yarn (kg)",
                max_digits=15,
            ),
        ),
        migrations.AddField(
            model_name="sizingoutcome",
            name="return_price",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=Decimal("0.000000"),
                help_text="Merged return price of returned bags and cones (Rs)",
                max_digits=18,
            ),
        ),
        migrations.AddField(
            model_name="sizingoutcome",
            name="returned_cones_yarn_weight_kg",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=Decimal("0.000000"),
                help_text="Net yarn weight on returned cones (kg)",
                max_digits=15,
            ),
        ),
        migrations.AddField(
            model_name="sizingoutcome",
            name="returned_cones_yarn_weight_lb",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=Decimal("0.000000"),
                help_text="Net yarn weight on returned cones (lb)",
                max_digits=15,
            ),
        ),
    ]
