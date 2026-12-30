from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('Quibloom', '0004_own_network')]

    operations = [migrations.AddField('quib', 'won_level', models.PositiveSmallIntegerField(blank=True, null=True))]
