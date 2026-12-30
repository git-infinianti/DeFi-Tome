from django.db import migrations, models


def set_network(apps, schema_editor):
    """Main network addresses start with E (or e for scripts)."""
    apps.get_model('Media', 'AddressMetadataTag').objects.filter(
        target_address__istartswith='e',
    ).update(network_mode='mainnet')


class Migration(migrations.Migration):
    dependencies = [('Media', '0003_ipfsupload_original_filename')]

    operations = [
        migrations.AddField(
            model_name='addressmetadatatag',
            name='network_mode',
            field=models.CharField(default='testnet', max_length=10),
        ),
        migrations.RunPython(set_network, migrations.RunPython.noop),
    ]
