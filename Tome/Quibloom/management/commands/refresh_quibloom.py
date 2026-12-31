"""Settle what is still open in the Quibloom games."""
from django.core.management.base import BaseCommand

from Practice.actions import refresh_actions
from Practice.chain import PracticeError
from Quibloom import interest, uptime
from Quibloom.coin import deliver_paid, refresh_garden
from Quibloom.dividends import pay_due
from Quibloom.models import Garden, Order, Quib
from Quibloom.quibs import burn_departed, leave_unpaid_quibs, settle, visit_absent
from Settings.networks import site_network
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, using_network_mode


class Command(BaseCommand):
    help = (
        'Settle unfinished transactions, open games that are ready, deliver what was paid for, '
        'burn the quibs that left for good, and pay the last dividends of games from before there was interest.'
    )

    def handle(self, *args, **options):
        # What was sent is settled on both networks. Time only passes on the one that the site is on.
        for network in (NETWORK_TESTNET, NETWORK_MAINNET):
            with using_network_mode(network):
                refresh_actions(limit=500)
        for garden in Garden.objects.filter(status=Garden.STATUS_SETTING_UP):
            refresh_garden(garden)
        deliver_paid()
        settle()
        uptime.ensure()
        pay_due()
        for garden in Garden.objects.filter(network_mode=site_network(), status=Garden.STATUS_OPEN):
            visit_absent(garden)
            try:
                interest.look_at_funds(garden)
            except PracticeError as exc:
                self.stderr.write(f'The fund of {garden.title} could not be read: {exc}')
        leave_unpaid_quibs(limit=500)
        burned = burn_departed(limit=500)
        waiting = Order.objects.filter(delivered_at=None).exclude(action__status='failed').count()
        setting_up = Garden.objects.filter(status=Garden.STATUS_SETTING_UP).count()
        left = Quib.objects.filter(status=Quib.STATUS_LEFT).count()
        self.stdout.write(
            f'{setting_up} games are being set up, and {waiting} purchases are not delivered yet. '
            f'{burned} quibs that left were sent to be burned, and {left} are not burned for certain yet.'
        )
