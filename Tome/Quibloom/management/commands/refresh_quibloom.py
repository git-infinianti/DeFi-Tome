"""Settle what is still open in the Quibloom games."""
from django.core.management.base import BaseCommand

from Practice.actions import refresh_actions
from Quibloom.coin import deliver_paid, refresh_garden
from Quibloom.models import Garden, Order


class Command(BaseCommand):
    help = 'Settle unfinished transactions, open games that are ready, and deliver items that were paid for.'

    def handle(self, *args, **options):
        refresh_actions(limit=500)
        for garden in Garden.objects.filter(status=Garden.STATUS_SETTING_UP):
            refresh_garden(garden)
        deliver_paid()
        waiting = Order.objects.filter(delivered_at=None).exclude(action__status='failed').count()
        setting_up = Garden.objects.filter(status=Garden.STATUS_SETTING_UP).count()
        self.stdout.write(f'{setting_up} games are being set up, and {waiting} purchases are not delivered yet.')
