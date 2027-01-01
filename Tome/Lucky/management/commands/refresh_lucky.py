"""Settle what is still open in the casinos, and keep their slot machines filled."""
import logging

from django.core.management.base import BaseCommand

from Lucky import bank, district, machines, play, refill, trophies
from Lucky.manage import note_problem
from Lucky.models import House, Machine
from Practice.actions import refresh_actions
from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, using_network_mode

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        'Settle unfinished payments of the casinos on both networks, open casinos and slot machines that are ready, finish rounds '
        'that players left, refill slot machines, and send back what is left in closed ones.'
    )

    def handle(self, *args, **options):
        self.problems = 0
        for network in (NETWORK_TESTNET, NETWORK_MAINNET):
            with using_network_mode(network):
                self.safely(f'The payments on {network}', lambda: refresh_actions(limit=500))
                for house in House.objects.here().exclude(status=House.STATUS_FAILED).select_related('pot', 'till'):
                    self.safely(f'{house} on {network}', lambda: self.settle(house))
        finished = self.safely('Rounds that players left', play.finish_abandoned) or 0
        self.safely('The trophies', trophies.settle)
        for network in (NETWORK_TESTNET, NETWORK_MAINNET):
            with using_network_mode(network):
                for house in House.objects.here().filter(status__in=(House.STATUS_OPEN, House.STATUS_PAUSED)).select_related('pot', 'till'):
                    self.safely(f'The slot machines of {house} on {network}', lambda: self.look_after(house))
                self.safely(f'The daily wheel on {network}', self.daily)
        empty = Machine.objects.filter(status=Machine.STATUS_CLOSED, ran_empty=True, house__status=House.STATUS_OPEN).count()
        self.stdout.write(
            f'{finished} rounds that players left were finished. {empty} slot machines ran empty and wait to be filled. '
            f'{self.problems} problems, which are in the log.'
        )

    def safely(self, what, do):
        """One casino that has a problem must not keep the others waiting."""
        try:
            return do()
        except Exception:
            self.problems += 1
            logger.exception('%s could not be kept up to date.', what)

    def settle(self, house):
        bank.refresh_house(house)
        bank.settle(house)

    def look_after(self, house):
        self.safely(f'The rent of {house}', lambda: district.pay_rent(house))
        for one in (refill.run, machines.return_all):
            for machine, problem in one(house):
                note_problem(machine, problem)
                if problem:
                    self.problems += 1
                    logger.warning('The slot machine %s (%s) of %s: %s', machine, machine.pk, house, problem)

    def daily(self):
        """What is not on a daily wheel any more goes back."""
        # Imported here, so that a problem with the wheel never stops the rest.
        from Lucky import daily
        for pool, problem in daily.run():
            if problem:
                self.problems += 1
                logger.warning('The prizes %s of the daily wheel: %s', pool, problem)
