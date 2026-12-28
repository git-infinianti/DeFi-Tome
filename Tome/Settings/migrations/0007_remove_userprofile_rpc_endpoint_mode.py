from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('Settings', '0006_rpc_endpoint_default'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='userprofile',
            name='rpc_endpoint_mode',
        ),
    ]
