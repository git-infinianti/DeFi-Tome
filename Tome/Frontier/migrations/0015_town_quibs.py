from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("Frontier", "0014_town_bonds"),
    ]

    operations = [
        migrations.AddField(
            model_name="settler",
            name="is_town",
            field=models.BooleanField(default=False),
        ),
    ]
