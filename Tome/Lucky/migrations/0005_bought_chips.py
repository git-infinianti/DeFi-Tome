"""Only chips bought with EVR can win the jackpot from now on (bought.py).

Seats start with as many bought chips as they bought in all, at most as many as they have. Spins from before counted every
chip, so they keep their bet as their chances. A seat's next proof may still hold such spins, so the bought chips that it
starts from include them. After the next payment it starts from what the seat really has.
"""
from django.db import migrations, models
from django.db.models import F, Sum


def count_bought(apps, schema_editor):
    Seat, Round, Entry = apps.get_model('Lucky', 'Seat'), apps.get_model('Lucky', 'Round'), apps.get_model('Lucky', 'Entry')
    Round.objects.filter(machine__isnull=False).update(bought_sats=F('bet_sats'))
    for seat in Seat.objects.all():
        ever = Entry.objects.filter(seat=seat, kind='buy').aggregate(sum=Sum('amount_sats'))['sum'] or 0
        unproven = Round.objects.filter(
            seat=seat, machine__isnull=False, book__transfer=None, book__is_closed=False,
        ).aggregate(sum=Sum('bet_sats'))['sum'] or 0
        seat.bought_sats = max(0, min(ever, seat.balance_sats))
        seat.carried_bought_sats = seat.bought_sats + unproven
        seat.save(update_fields=['bought_sats', 'carried_bought_sats'])


class Migration(migrations.Migration):

    dependencies = [
        ("Lucky", "0004_fewer_wheel_quibs"),
    ]

    operations = [
        migrations.AddField(
            model_name="seat",
            name="bought_sats",
            field=models.BigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="seat",
            name="carried_bought_sats",
            field=models.BigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="round",
            name="bought_sats",
            field=models.BigIntegerField(default=0),
        ),
        migrations.RunPython(count_bought, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="seat",
            constraint=models.CheckConstraint(
                condition=models.Q(("bought_sats__gte", 0), ("bought_sats__lte", models.F("balance_sats"))),
                name="lucky_bought_within_balance",
            ),
        ),
    ]
