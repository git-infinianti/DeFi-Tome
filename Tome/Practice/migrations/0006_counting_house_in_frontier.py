"""The pools, lending, savings and prices of the practice area are the Counting House of Quib Frontier now.

Their tables stay as they are. What moves is where Django finds them, and with that the permissions people have, such as
reporting prices."""
from django.db import migrations

MOVED = ('tokenpool', 'poolentry', 'lendingmarket', 'loan', 'loanpayment', 'savingsdesk', 'savingsbond', 'pricesource', 'pricereport')


def _move(apps, start, end):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')
    for model in MOVED:
        found = ContentType.objects.filter(app_label=start, model=model).first()
        if found is None:
            continue
        # One that Django made in the meantime has no permissions that anybody was given. The old one keeps those.
        for made in ContentType.objects.filter(app_label=end, model=model):
            Permission.objects.filter(content_type=made).delete()
            made.delete()
        found.app_label = end
        found.save()


def move_content_types(apps, schema_editor):
    _move(apps, 'Practice', 'CountingHouse')


def move_content_types_back(apps, schema_editor):
    _move(apps, 'CountingHouse', 'Practice')


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("Exchange", "0003_bet_loan_in_the_counting_house"),
        ("Practice", "0005_loan_shortfall"),
    ]

    operations = [
        # The tables are there already, with these names. Only what Django knows about them changes.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.RemoveConstraint(
                model_name="lendingmarket",
                name="practice_one_market_per_coin",
            ),
            migrations.RemoveField(
                model_name="loan",
                name="market",
            ),
            migrations.RemoveField(
                model_name="loan",
                name="borrower",
            ),
            migrations.RemoveField(
                model_name="loan",
                name="close_action",
            ),
            migrations.RemoveField(
                model_name="loan",
                name="escrow",
            ),
            migrations.RemoveField(
                model_name="loan",
                name="open_action",
            ),
            migrations.RemoveField(
                model_name="loanpayment",
                name="loan",
            ),
            migrations.RemoveField(
                model_name="loanpayment",
                name="action",
            ),
            migrations.RemoveConstraint(
                model_name="poolentry",
                name="practice_one_entry_per_pool",
            ),
            migrations.RemoveField(
                model_name="pricereport",
                name="action",
            ),
            migrations.RemoveField(
                model_name="pricereport",
                name="source",
            ),
            migrations.RemoveField(
                model_name="pricesource",
                name="open_action",
            ),
            migrations.RemoveField(
                model_name="pricesource",
                name="reporter",
            ),
            migrations.RemoveField(
                model_name="savingsbond",
                name="buyer",
            ),
            migrations.RemoveField(
                model_name="savingsbond",
                name="close_action",
            ),
            migrations.RemoveField(
                model_name="savingsbond",
                name="desk",
            ),
            migrations.RemoveField(
                model_name="savingsbond",
                name="open_action",
            ),
            migrations.RemoveConstraint(
                model_name="savingsdesk",
                name="practice_one_desk_per_coin",
            ),
            migrations.RemoveConstraint(
                model_name="tokenpool",
                name="practice_one_pool_per_pair",
            ),
            migrations.RemoveField(
                model_name="lendingmarket",
                name="open_action",
            ),
            migrations.RemoveField(
                model_name="lendingmarket",
                name="opened_by",
            ),
            migrations.RemoveField(
                model_name="lendingmarket",
                name="vault",
            ),
            migrations.DeleteModel(
                name="Loan",
            ),
            migrations.DeleteModel(
                name="LoanPayment",
            ),
            migrations.RemoveField(
                model_name="poolentry",
                name="pool",
            ),
            migrations.RemoveField(
                model_name="poolentry",
                name="user",
            ),
            migrations.DeleteModel(
                name="PriceReport",
            ),
            migrations.DeleteModel(
                name="PriceSource",
            ),
            migrations.DeleteModel(
                name="SavingsBond",
            ),
            migrations.RemoveField(
                model_name="savingsdesk",
                name="opened_by",
            ),
            migrations.RemoveField(
                model_name="savingsdesk",
                name="vault",
            ),
            migrations.RemoveField(
                model_name="tokenpool",
                name="open_action",
            ),
            migrations.RemoveField(
                model_name="tokenpool",
                name="opened_by",
            ),
            migrations.RemoveField(
                model_name="tokenpool",
                name="vault",
            ),
            migrations.DeleteModel(
                name="LendingMarket",
            ),
            migrations.DeleteModel(
                name="PoolEntry",
            ),
            migrations.DeleteModel(
                name="SavingsDesk",
            ),
            migrations.DeleteModel(
                name="TokenPool",
            ),
        ]),
        migrations.RunPython(move_content_types, move_content_types_back),
    ]
