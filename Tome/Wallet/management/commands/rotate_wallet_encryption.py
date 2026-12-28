from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from Lightning.models import LightningListing, LightningNode, LightningPurchase, LightningSale
from User.models import TwoStepSignIn
from Wallet.encryption import SecretDecryptionError
from Wallet.models import (
    RetiredWallet,
    RetiredWalletAddress,
    SafeTradeCredentials,
    UserWallet,
    WalletAddress,
)


ENCRYPTED_FIELDS = (
    (UserWallet, ('entropy', 'passphrase')),
    (WalletAddress, ('wif',)),
    (RetiredWallet, ('entropy', 'passphrase')),
    (RetiredWalletAddress, ('wif',)),
    (SafeTradeCredentials, ('api_key', 'api_secret')),
    (TwoStepSignIn, ('secret',)),
    (LightningNode, ('macaroon',)),
    (LightningListing, ('refund_key', 'nostr_key')),
    (LightningSale, ('preimage', 'refund_key', 'node_macaroon')),
    (LightningPurchase, ('preimage', 'nostr_key', 'lock_key')),
)


class Command(BaseCommand):
    help = 'Re-encrypt every stored wallet secret with the first key in WALLET_ENCRYPTION_KEYS.'

    def handle(self, *args, **options):
        rotated = 0
        try:
            with transaction.atomic():
                for model, fields in ENCRYPTED_FIELDS:
                    primary_keys = list(model.objects.values_list('pk', flat=True))
                    for primary_key in primary_keys:
                        record = model.objects.select_for_update().only('pk', *fields).filter(pk=primary_key).first()
                        if record is None:
                            continue
                        model.objects.filter(pk=primary_key).update(
                            **{field: getattr(record, field) for field in fields}
                        )
                        rotated += 1
        except SecretDecryptionError as exc:
            raise CommandError(f'Nothing was changed. {exc}') from exc

        if connection.vendor == 'sqlite' and not connection.in_atomic_block:
            # Rewrite the file so old values do not remain in unused pages.
            with connection.cursor() as cursor:
                cursor.execute('VACUUM')

        self.stdout.write(self.style.SUCCESS(f'Re-encrypted {rotated} record(s) with the first key.'))
