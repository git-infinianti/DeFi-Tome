from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('Quibloom', '0005_power_and_moves')]

    operations = [migrations.AddField('quib', 'won_level', models.PositiveSmallIntegerField(blank=True, null=True))]
