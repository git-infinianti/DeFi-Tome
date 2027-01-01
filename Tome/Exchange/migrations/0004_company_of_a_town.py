"""A company can be the company of a town of Quib Frontier, around the town's own coin."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("Exchange", "0003_bet_loan_in_the_counting_house"),
        ("Frontier", "0010_quib_daycare"),
    ]

    operations = [
        migrations.AddField(
            model_name="company",
            name="town",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="exchange_companies",
                to="Frontier.land",
            ),
        ),
    ]
