import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("Poker", "0002_seat_payments"),
        ("Lucky", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="pokertable",
            name="house",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="poker_tables", to="Lucky.house",
            ),
        ),
        migrations.AddField(
            model_name="pokertable",
            name="buy_in_sats",
            field=models.BigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="pokerseat",
            name="paid_sats",
            field=models.BigIntegerField(default=0),
        ),
        migrations.AlterField(
            model_name="pokerseat",
            name="entry_status",
            field=models.CharField(
                choices=[
                    ("free", "Free game"),
                    ("chips", "Chips are on the table"),
                    ("sending", "Paying"),
                    ("sent", "Waiting for the network"),
                    ("confirmed", "Paid"),
                    ("failed", "Not paid"),
                    ("refund_due", "Refund waiting"),
                    ("refunding", "Being refunded"),
                    ("refunded", "Refunded"),
                    ("check", "Needs a person to check"),
                ],
                default="free",
                max_length=12,
            ),
        ),
    ]
