"""A bet borrows from the lending of the Counting House in Quib Frontier, whose loans are CountingHouse.Loan now."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("CountingHouse", "0001_from_the_practice_area"),
        ("Exchange", "0002_looks_as_parts"),
    ]

    operations = [
        # The tables are there already, with these names. Only what Django knows about them changes.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.AlterField(
                model_name="bet",
                name="loan",
                field=models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="exchange_bet",
                    to="CountingHouse.loan",
                ),
            ),
        ]),
    ]
