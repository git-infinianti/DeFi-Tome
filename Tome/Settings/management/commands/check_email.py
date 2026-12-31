from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError

from Lucky.daily import sends_email
from Settings.mail import what_to_check


class Command(BaseCommand):
    help = 'Send a test email and say what is wrong if that fails. Never shows the password.'

    def add_arguments(self, parser):
        parser.add_argument('address', nargs='?', help='Who gets the test. Without one, the account that sends it.')

    def handle(self, *args, **options):
        if not sends_email():
            raise CommandError(
                'This site only prints its emails. Set EMAIL_HOST_USER and EMAIL_HOST_PASSWORD, and empty EMAIL_BACKEND.'
            )
        address = options['address'] or settings.EMAIL_HOST_USER
        if '@' not in address:
            raise CommandError('Say who gets the test: check_email you@example.com')
        password = settings.EMAIL_HOST_PASSWORD
        self.stdout.write(f'Server:   {settings.EMAIL_HOST}:{settings.EMAIL_PORT}')
        self.stdout.write(f'Account:  {settings.EMAIL_HOST_USER or "none"}')
        self.stdout.write(f'Password: {f"{len(password)} characters" if password else "none"}')
        if password and settings.EMAIL_HOST.endswith('gmail.com') and not (len(password) == 16 and password.isalpha()):
            self.stdout.write('          This is not a Google app password: those have 16 letters.')
        self.stdout.write(f'Sender:   {settings.DEFAULT_FROM_EMAIL}')
        try:
            send_mail('Test email from DeFi Tome', 'Emails from your site work.', None, [address])
        except Exception as error:
            raise CommandError(f'Not sent. {what_to_check(error)}\nThe answer was: {error}') from None
        self.stdout.write(f'Sent to {address}. If it does not arrive, look in the spam folder.')
