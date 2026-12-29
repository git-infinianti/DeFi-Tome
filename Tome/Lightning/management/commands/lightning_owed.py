from django.core.management.base import BaseCommand

from Lightning import earnings


class Command(BaseCommand):
    help = "Print how many sats on the site's Lightning node belong to sellers."

    def handle(self, *args, **options):
        self.stdout.write(str(earnings.owed()))
