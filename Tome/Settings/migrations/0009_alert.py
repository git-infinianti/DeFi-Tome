from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("Settings", "0008_one_site_network"),
    ]

    operations = [
        migrations.CreateModel(
            name="Alert",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("key", models.CharField(max_length=120, unique=True)),
                ("message", models.TextField()),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("first_seen_at", models.DateTimeField()),
                ("last_seen_at", models.DateTimeField()),
                ("last_emailed_at", models.DateTimeField(blank=True, null=True)),
                ("emails_sent", models.PositiveIntegerField(default=0)),
                ("cleared_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "ordering": ["-active", "-last_seen_at"],
            },
        ),
    ]
