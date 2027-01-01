from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("Frontier", "0011_taxes_and_budget"),
    ]

    operations = [
        migrations.AddField(
            model_name="settler",
            name="is_town",
            field=models.BooleanField(default=False),
        ),
    ]
