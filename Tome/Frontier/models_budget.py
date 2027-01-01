"""The tables of taxes, the town budget and public works. models.py imports them all. See taxes.py."""
from django.db import models

from .models import Land, Settler

__all__ = ('Budget', 'BudgetVote', 'TaxPaid', 'Works')


class Budget(models.Model):
    """One round of the town budget: the tax rates that count during it, and how the treasury is shared out when it ends."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='budgets')
    number = models.PositiveIntegerField()
    began = models.BigIntegerField()
    ends = models.BigIntegerField()
    is_over = models.BooleanField(default=False)
    # Of 10000, during this round.
    sales_tax = models.PositiveIntegerField()
    income_tax = models.PositiveIntegerField()
    # line -> parts of 10000 that the treasury gives it when this round ends, unless the vote changes it.
    split = models.JSONField(default=dict)
    # Once it is over: what the vote decided, and where the treasury went. line -> satoshis as text.
    spent = models.JSONField(default=dict)
    voters = models.PositiveIntegerField(default=0)
    # Town time up to which its funds were spent on guards and stores.
    spent_until = models.BigIntegerField(default=0)

    class Meta:
        ordering = ('number',)
        constraints = [
            models.UniqueConstraint(fields=('land',), condition=models.Q(is_over=False), name='frontier_one_budget'),
            models.UniqueConstraint(fields=('land', 'number'), name='frontier_budget_number'),
        ]


class BudgetVote(models.Model):
    budget = models.ForeignKey(Budget, on_delete=models.PROTECT, related_name='votes')
    settler = models.ForeignKey(Settler, on_delete=models.CASCADE, related_name='budget_votes')
    sales_tax = models.PositiveIntegerField()
    income_tax = models.PositiveIntegerField()
    split = models.JSONField(default=dict)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('budget', 'settler'), name='frontier_one_budget_vote')]


class TaxPaid(models.Model):
    """What a player paid in taxes during one round. Their vote weighs that much."""

    budget = models.ForeignKey(Budget, on_delete=models.PROTECT, related_name='paid')
    settler = models.ForeignKey(Settler, on_delete=models.CASCADE, related_name='taxes_paid')
    sats = models.BigIntegerField(default=0)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('budget', 'settler'), name='frontier_one_tax_row')]


class Works(models.Model):
    """A public work of the town, such as its roads: the level that it has, and the coins that it has saved towards the next one."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='works')
    what = models.CharField(max_length=10)
    level = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('land', 'what'), name='frontier_one_work')]
