from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('Quibloom', '0010_families_and_retirement'),
    ]

    operations = [
        # All existing quibs, including unpaid offers/next eggs and failed draws,
        # were committed against the original catalogue.
        migrations.AddField(
            model_name='quib',
            name='catalogue_version',
            field=models.PositiveSmallIntegerField(default=1),
            preserve_default=False,
        ),
        # Only rows created after this migration start under the new catalogue.
        migrations.AlterField(
            model_name='quib',
            name='catalogue_version',
            field=models.PositiveSmallIntegerField(default=2),
        ),
    ]
