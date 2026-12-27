from django.db import migrations

import Wallet.encryption


def scrub_replaced_sqlite_pages(apps, schema_editor):
    """Zero the pages SQLite frees while tables holding plaintext secrets are rebuilt."""
    if schema_editor.connection.vendor == 'sqlite':
        schema_editor.execute('PRAGMA secure_delete = ON')


class Migration(migrations.Migration):
    dependencies = [
        ('Wallet', '0019_assetcreationrequest'),
    ]

    operations = [
        migrations.RunPython(scrub_replaced_sqlite_pages, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='userwallet',
            name='entropy',
            field=Wallet.encryption.EncryptedTextField(),
        ),
        migrations.AlterField(
            model_name='userwallet',
            name='passphrase',
            field=Wallet.encryption.EncryptedTextField(blank=True),
        ),
        migrations.AlterField(
            model_name='walletaddress',
            name='wif',
            field=Wallet.encryption.EncryptedTextField(),
        ),
        migrations.AlterField(
            model_name='safetradecredentials',
            name='api_key',
            field=Wallet.encryption.EncryptedTextField(),
        ),
        migrations.AlterField(
            model_name='safetradecredentials',
            name='api_secret',
            field=Wallet.encryption.EncryptedTextField(),
        ),
    ]
