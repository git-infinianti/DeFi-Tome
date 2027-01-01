"""The tables of the practice area become the tables of the Counting House. They keep their names in the database."""
import Practice.models
import Tome.rpc_client
import django.db.models.deletion
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("Practice", "0005_loan_shortfall"),
        ("Wallet", "0022_retired_wallets"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # The tables are there already, with these names. Only what Django knows about them changes.
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.CreateModel(
                name="LendingMarket",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    (
                        "network_mode",
                        models.CharField(
                            default=Tome.rpc_client.get_current_network_mode,
                            editable=False,
                            max_length=10,
                        ),
                    ),
                    ("coin", models.CharField(max_length=32)),
                    ("receipt_asset", models.CharField(max_length=32, unique=True)),
                    (
                        "base_rate",
                        models.DecimalField(
                            decimal_places=2, default=Decimal("2"), max_digits=5
                        ),
                    ),
                    (
                        "optimal_use",
                        models.DecimalField(
                            decimal_places=2, default=Decimal("80"), max_digits=5
                        ),
                    ),
                    (
                        "slope_low",
                        models.DecimalField(
                            decimal_places=2, default=Decimal("4"), max_digits=5
                        ),
                    ),
                    (
                        "slope_high",
                        models.DecimalField(
                            decimal_places=2, default=Decimal("75"), max_digits=5
                        ),
                    ),
                    (
                        "borrow_limit",
                        models.DecimalField(
                            decimal_places=2, default=Decimal("60"), max_digits=5
                        ),
                    ),
                    (
                        "liquidation_limit",
                        models.DecimalField(
                            decimal_places=2, default=Decimal("75"), max_digits=5
                        ),
                    ),
                    (
                        "liquidation_bonus",
                        models.DecimalField(
                            decimal_places=2, default=Decimal("10"), max_digits=5
                        ),
                    ),
                    ("metadata_cid", models.CharField(blank=True, max_length=100)),
                    ("is_open", models.BooleanField(default=True)),
                    ("created_at", models.DateTimeField(auto_now_add=True)),
                    (
                        "open_action",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                    (
                        "opened_by",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to=settings.AUTH_USER_MODEL,
                        ),
                    ),
                    (
                        "vault",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Wallet.walletaddress",
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_lendingmarket",
                    "ordering": ("coin",),
                },
                bases=(Practice.models.Placed, models.Model),
            ),
            migrations.CreateModel(
                name="Loan",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("ticket_asset", models.CharField(max_length=32, unique=True)),
                    ("collateral_coin", models.CharField(max_length=32)),
                    (
                        "collateral_amount",
                        models.DecimalField(decimal_places=8, max_digits=20),
                    ),
                    ("principal", models.DecimalField(decimal_places=8, max_digits=20)),
                    (
                        "unpaid_interest",
                        models.DecimalField(decimal_places=8, default=0, max_digits=20),
                    ),
                    ("interest_from", models.DateTimeField()),
                    ("rate", models.DecimalField(decimal_places=2, max_digits=6)),
                    (
                        "status",
                        models.CharField(
                            choices=[
                                ("active", "Open"),
                                ("repaid", "Repaid"),
                                ("liquidated", "Collateral sold"),
                                ("failed", "Did not go through"),
                            ],
                            db_index=True,
                            default="active",
                            max_length=10,
                        ),
                    ),
                    (
                        "shortfall",
                        models.DecimalField(decimal_places=8, default=0, max_digits=20),
                    ),
                    ("metadata_cid", models.CharField(blank=True, max_length=100)),
                    ("created_at", models.DateTimeField(auto_now_add=True)),
                    (
                        "borrower",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="practice_loans",
                            to=settings.AUTH_USER_MODEL,
                        ),
                    ),
                    (
                        "close_action",
                        models.ForeignKey(
                            blank=True,
                            null=True,
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                    (
                        "escrow",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Wallet.walletaddress",
                        ),
                    ),
                    (
                        "market",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="loans",
                            to="CountingHouse.lendingmarket",
                        ),
                    ),
                    (
                        "open_action",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_loan",
                    "ordering": ("-id",),
                },
                bases=(Practice.models.Placed, models.Model),
            ),
            migrations.CreateModel(
                name="LoanPayment",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("interest_paid", models.DecimalField(decimal_places=8, max_digits=20)),
                    (
                        "principal_paid",
                        models.DecimalField(decimal_places=8, max_digits=20),
                    ),
                    (
                        "previous_unpaid_interest",
                        models.DecimalField(decimal_places=8, max_digits=20),
                    ),
                    ("previous_interest_from", models.DateTimeField()),
                    (
                        "action",
                        models.OneToOneField(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                    (
                        "loan",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="payments",
                            to="CountingHouse.loan",
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_loanpayment",
                    "ordering": ("-id",),
                },
            ),
            migrations.CreateModel(
                name="PriceSource",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    (
                        "network_mode",
                        models.CharField(
                            default=Tome.rpc_client.get_current_network_mode,
                            editable=False,
                            max_length=10,
                        ),
                    ),
                    ("name", models.CharField(max_length=60)),
                    ("channel_asset", models.CharField(max_length=32, unique=True)),
                    ("metadata_cid", models.CharField(blank=True, max_length=100)),
                    ("is_active", models.BooleanField(default=True)),
                    ("created_at", models.DateTimeField(auto_now_add=True)),
                    (
                        "open_action",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                    (
                        "reporter",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="practice_price_sources",
                            to=settings.AUTH_USER_MODEL,
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_pricesource",
                    "ordering": ("name", "id"),
                },
            ),
            migrations.CreateModel(
                name="PriceReport",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("coin", models.CharField(db_index=True, max_length=32)),
                    ("price_evr", models.DecimalField(decimal_places=8, max_digits=20)),
                    ("metadata_cid", models.CharField(max_length=100)),
                    ("expires_at", models.DateTimeField()),
                    ("created_at", models.DateTimeField(auto_now_add=True)),
                    (
                        "action",
                        models.OneToOneField(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                    (
                        "source",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="reports",
                            to="CountingHouse.pricesource",
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_pricereport",
                    "ordering": ("-id",),
                },
            ),
            migrations.CreateModel(
                name="SavingsDesk",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    (
                        "network_mode",
                        models.CharField(
                            default=Tome.rpc_client.get_current_network_mode,
                            editable=False,
                            max_length=10,
                        ),
                    ),
                    ("coin", models.CharField(max_length=32)),
                    ("rates", models.JSONField(default=dict)),
                    ("is_open", models.BooleanField(default=True)),
                    ("created_at", models.DateTimeField(auto_now_add=True)),
                    (
                        "opened_by",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to=settings.AUTH_USER_MODEL,
                        ),
                    ),
                    (
                        "vault",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Wallet.walletaddress",
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_savingsdesk",
                    "ordering": ("coin",),
                },
                bases=(Practice.models.Placed, models.Model),
            ),
            migrations.CreateModel(
                name="SavingsBond",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("certificate_asset", models.CharField(max_length=32, unique=True)),
                    ("principal", models.DecimalField(decimal_places=8, max_digits=20)),
                    ("interest", models.DecimalField(decimal_places=8, max_digits=20)),
                    ("rate", models.DecimalField(decimal_places=2, max_digits=6)),
                    ("term_days", models.PositiveIntegerField()),
                    ("matures_at", models.DateTimeField()),
                    (
                        "status",
                        models.CharField(
                            choices=[
                                ("active", "Saving"),
                                ("redeemed", "Paid out"),
                                ("failed", "Did not go through"),
                            ],
                            db_index=True,
                            default="active",
                            max_length=10,
                        ),
                    ),
                    ("metadata_cid", models.CharField(blank=True, max_length=100)),
                    ("created_at", models.DateTimeField(auto_now_add=True)),
                    (
                        "buyer",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="practice_bonds",
                            to=settings.AUTH_USER_MODEL,
                        ),
                    ),
                    (
                        "close_action",
                        models.ForeignKey(
                            blank=True,
                            null=True,
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                    (
                        "open_action",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                    (
                        "desk",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="bonds",
                            to="CountingHouse.savingsdesk",
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_savingsbond",
                    "ordering": ("-id",),
                },
                bases=(Practice.models.Placed, models.Model),
            ),
            migrations.CreateModel(
                name="TokenPool",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    (
                        "network_mode",
                        models.CharField(
                            default=Tome.rpc_client.get_current_network_mode,
                            editable=False,
                            max_length=10,
                        ),
                    ),
                    ("coin_a", models.CharField(max_length=32)),
                    ("coin_b", models.CharField(max_length=32)),
                    (
                        "fee_percent",
                        models.DecimalField(
                            decimal_places=2, default=Decimal("0.30"), max_digits=4
                        ),
                    ),
                    ("share_asset", models.CharField(max_length=32, unique=True)),
                    ("metadata_cid", models.CharField(blank=True, max_length=100)),
                    ("created_at", models.DateTimeField(auto_now_add=True)),
                    (
                        "open_action",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Practice.chainaction",
                        ),
                    ),
                    (
                        "opened_by",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="practice_pools",
                            to=settings.AUTH_USER_MODEL,
                        ),
                    ),
                    (
                        "vault",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name="+",
                            to="Wallet.walletaddress",
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_tokenpool",
                    "ordering": ("id",),
                },
                bases=(Practice.models.Placed, models.Model),
            ),
            migrations.CreateModel(
                name="PoolEntry",
                fields=[
                    (
                        "id",
                        models.AutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name="ID",
                        ),
                    ),
                    ("share_value", models.DecimalField(decimal_places=18, max_digits=40)),
                    (
                        "user",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.CASCADE,
                            related_name="practice_pool_entries",
                            to=settings.AUTH_USER_MODEL,
                        ),
                    ),
                    (
                        "pool",
                        models.ForeignKey(
                            on_delete=django.db.models.deletion.CASCADE,
                            related_name="entries",
                            to="CountingHouse.tokenpool",
                        ),
                    ),
                ],
                options={
                    "db_table": "Practice_poolentry",
                },
            ),
            migrations.AddConstraint(
                model_name="lendingmarket",
                constraint=models.UniqueConstraint(
                    fields=("network_mode", "coin"), name="practice_one_market_per_coin"
                ),
            ),
            migrations.AddConstraint(
                model_name="savingsdesk",
                constraint=models.UniqueConstraint(
                    fields=("network_mode", "coin"), name="practice_one_desk_per_coin"
                ),
            ),
            migrations.AddConstraint(
                model_name="tokenpool",
                constraint=models.UniqueConstraint(
                    fields=("network_mode", "coin_a", "coin_b"),
                    name="practice_one_pool_per_pair",
                ),
            ),
            migrations.AddConstraint(
                model_name="poolentry",
                constraint=models.UniqueConstraint(
                    fields=("pool", "user"), name="practice_one_entry_per_pool"
                ),
            ),
        ]),
    ]
