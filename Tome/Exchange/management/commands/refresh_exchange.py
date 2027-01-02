"""Look who has the coins, hold the earnings days that are due, pay, and send notices by email."""
import logging

from django.core.management.base import BaseCommand
from django.db.models import Q

from Exchange import earnings, notices
from Exchange.models import Company
from Chain.actions import refresh_actions
from Settings.networks import site_network
from Tome.rpc_client import using_network_mode

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Bring the companies of Quib Exchange up to date, on the network that the site is on. The others go on when it comes back to them.'

    def handle(self, *args, **options):
        problems = count = 0
        with using_network_mode(site_network()):
            refresh_actions(limit=100)
            running = Company.objects.here().filter(~Q(status=Company.CLOSED) | Q(company_terms__payouts__action=None, company_terms__payouts__isnull=False) | Q(payroll_vault__isnull=False, payroll_closed=False)).distinct()
            for company in running.select_related('vault', 'founder', 'manager'):
                try:
                    earnings.refresh(company)
                    count += 1
                except Exception:
                    # One company that has a problem must not keep the others waiting.
                    problems += 1
                    logger.exception('Company %s could not be brought up to date.', company.pk)
        mails = notices.send_mails()
        self.stdout.write(f'{count} companies are up to date, {mails} emails sent, {problems} problems, which are in the log.')
