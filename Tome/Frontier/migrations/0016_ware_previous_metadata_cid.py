from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("Frontier", "0015_town_quibs")]
    operations = [
        migrations.AddField(
            model_name="ware", name="previous_metadata_cid",
            field=models.CharField(blank=True, max_length=100),
        ),
    ]
