"""The last names from the practice area go. Nothing changes in the database: the table of the main asset keeps its name."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("Practice", "0006_counting_house_in_frontier"),
        ("Wallet", "0022_retired_wallets"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # First the table gets its own name as a setting, so that the new name of the model leaves it as it is.
        migrations.AlterModelTable(
            name="practiceissuer",
            table="Practice_practiceissuer",
        ),
        migrations.RenameModel(
            old_name="PracticeIssuer",
            new_name="MainAsset",
        ),
        migrations.AlterField(
            model_name="chainaction",
            name="user",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="chain_actions",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="outsideperson",
            name="user",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="outside_person",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="outsiderequest",
            name="user",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="outside_requests",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
