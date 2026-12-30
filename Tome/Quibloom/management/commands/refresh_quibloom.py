"""Settle what is still open in the Quibloom games."""
from django.core.management.base import BaseCommand

from Practice.actions import refresh_actions
from Quibloom import uptime
from Quibloom.coin import deliver_paid, refresh_garden
from Quibloom.dividends import pay_due
from Quibloom.models import Garden, Order, Quib
from Quibloom.quibs import burn_departed, leave_unpaid_quibs, settle, visit_absent


class Command(BaseCommand):
    help = (
        'Settle unfinished transactions, open games that are ready, deliver what was paid for, '
        'burn the quibs that left for good, and pay the dividends that are due.'
    )

    def handle(self, *args, **options):
        refresh_actions(limit=500)
        for garden in Garden.objects.filter(status=Garden.STATUS_SETTING_UP):
            refresh_garden(garden)
        deliver_paid()
        settle()
        uptime.ensure()
        for garden in Garden.objects.filter(status=Garden.STATUS_OPEN):
            visit_absent(garden)
        leave_unpaid_quibs(limit=500)
        burned = burn_departed(limit=500)
        pay_due()
        waiting = Order.objects.filter(delivered_at=None).exclude(action__status='failed').count()
        setting_up = Garden.objects.filter(status=Garden.STATUS_SETTING_UP).count()
        left = Quib.objects.filter(status=Quib.STATUS_LEFT).count()
        self.stdout.write(
            f'{setting_up} games are being set up, and {waiting} purchases are not delivered yet. '
            f'{burned} quibs that left were sent to be burned, and {left} are not burned for certain yet.'
        )
