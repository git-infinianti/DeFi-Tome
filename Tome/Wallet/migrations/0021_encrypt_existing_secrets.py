from django.db import migrations

from Wallet.encryption import decrypt_secret, encrypt_secret, is_encrypted


SECRET_COLUMNS = (
    ('UserWallet', ('entropy', 'passphrase')),
    ('WalletAddress', ('wif',)),
    ('SafeTradeCredentials', ('api_key', 'api_secret')),
)


def _rewrite(apps, schema_editor, convert):
    # Raw SQL is deliberate: the encrypted field would convert values on its own.
    connection = schema_editor.connection
    quote = connection.ops.quote_name
    with connection.cursor() as cursor:
        if connection.vendor == 'sqlite':
            cursor.execute('PRAGMA secure_delete = ON')
        for model_name, field_names in SECRET_COLUMNS:
            meta = apps.get_model('Wallet', model_name)._meta
            table = quote(meta.db_table)
            primary_key = quote(meta.pk.column)
            columns = [quote(meta.get_field(name).column) for name in field_names]
            cursor.execute(f'SELECT {primary_key}, {", ".join(columns)} FROM {table}')
            assignments = ', '.join(f'{column} = %s' for column in columns)
            for row in cursor.fetchall():
                cursor.execute(
                    f'UPDATE {table} SET {assignments} WHERE {primary_key} = %s',
                    [*(convert(value) for value in row[1:]), row[0]],
                )


def encrypt_rows(apps, schema_editor):
    _rewrite(apps, schema_editor, lambda value: value if is_encrypted(value) else encrypt_secret(value))


def decrypt_rows(apps, schema_editor):
    _rewrite(apps, schema_editor, decrypt_secret)


class Migration(migrations.Migration):
    dependencies = [
        ('Wallet', '0020_encrypted_secret_fields'),
    ]

    operations = [
        migrations.RunPython(encrypt_rows, decrypt_rows),
    ]
