"""Each look at who has the coin counts the same from now on. What was added up so far is turned into that."""
from django.db import migrations, models

LOOK = 10 ** 12


def turn(apps, _schema_editor):
    for term in apps.get_model('Exchange', 'Term').objects.filter(ended_at=None, looks__gt=0):
        hands = sum(int(sats) for sats in term.held.values())
        if hands:
            term.held = {address: str(int(sats) * LOOK * term.looks // hands) for address, sats in term.held.items()}
            # How many there were in all was not written down. Until the next earnings day it counts as all of them.
            term.seen = {'hands': str(hands), 'part': str(LOOK * term.looks)}
            term.save(update_fields=['held', 'seen'])


class Migration(migrations.Migration):
    dependencies = [('Exchange', '0001_companies')]

    operations = [
        migrations.AddField('term', 'seen', models.JSONField(default=dict)),
        migrations.RunPython(turn, migrations.RunPython.noop),
    ]
