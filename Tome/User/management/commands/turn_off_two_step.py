from django.core.management.base import BaseCommand, CommandError

from User.models import TwoStepSignIn


class Command(BaseCommand):
    help = 'Turn off two-step sign-in for someone who lost both their phone and their backup codes.'

    def add_arguments(self, parser):
        parser.add_argument('username')

    def handle(self, *args, username, **options):
        deleted, _details = TwoStepSignIn.objects.filter(user__username=username).delete()
        if not deleted:
            raise CommandError(f'Two-step sign-in is not on for "{username}".')
        self.stdout.write(self.style.SUCCESS(f'Two-step sign-in is off for "{username}".'))
