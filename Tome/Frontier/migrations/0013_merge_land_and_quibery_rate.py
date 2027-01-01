# Joins the two migrations that came after 0011_taxes_and_budget at the same time (land in PR 158, the Quibery rate in PR 160), so that
# the site can migrate again. It changes nothing in the database.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("Frontier", "0012_granary_quibery_rate"),
        ("Frontier", "0012_land"),
    ]

    operations = []
