"""A casino only opens as the night district of a town. Every open casino that is in no town is paused.

Paused, nobody can bet, buy chips or open a table there, but open rounds and tables finish and pay, and everybody can cash out.
Nothing that anybody has changes. It opens again once an admin joins it to a town (district.py).
"""
from django.db import migrations


def pause_those_without_a_town(apps, schema_editor):
    House = apps.get_model('Lucky', 'House')
    District = apps.get_model('Lucky', 'District')
    in_towns = District.objects.filter(is_open=True).values('house_id')
    House.objects.filter(status='open').exclude(pk__in=in_towns).update(status='paused')


class Migration(migrations.Migration):

    dependencies = [
        ('Lucky', '0006_night_district'),
    ]

    # Going back leaves them paused: an admin opens each one again, knowing why.
    operations = [migrations.RunPython(pause_those_without_a_town, migrations.RunPython.noop)]
