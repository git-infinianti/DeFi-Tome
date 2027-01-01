from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("Frontier", "0008_start_grown_and_rented_helper"),
    ]

    operations = [
        migrations.AddField(
            model_name="ware",
            name="reissuable",
            field=models.BooleanField(default=True),
        ),
    ]
