from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('Quibloom', '0011_catalogue_version')]
    operations = [
        migrations.AddField(
            model_name='quib', name='draw_block',
            field=models.JSONField(default=dict, blank=True),
        ),
    ]
