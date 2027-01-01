from django.db import models
from django.contrib.auth.models import User


class SiteNetwork(models.Model):
    """The one network the whole site is on. An admin changes it in Settings. No row means Testnet."""

    NETWORK_CHOICES = [('testnet', 'Testnet'), ('mainnet', 'Mainnet')]

    network = models.CharField(max_length=10, choices=NETWORK_CHOICES, default='testnet')
    changed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    changed_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.get_network_display()


class SendingPause(models.Model):
    """Whether an admin has paused everything the site sends to the network. One row, changed in Settings.

    Tome/rpc_client.py checks it before every transaction is sent, beside CHAIN_BROADCAST_PAUSED in .env.
    Unlike that, it works at once in every process, without a restart.
    """

    is_paused = models.BooleanField(default=False)
    reason = models.CharField(max_length=200, blank=True)
    changed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    changed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return 'Paused' if self.is_paused else 'Sending'


class NewCoinSupply(models.Model):
    """Whether coins the site makes from now on can be added to later. One row, changed by an admin in Settings.

    No row means reissuable: more can be made, and the metadata can still change. An admin who wants the supply of
    new coins fixed for good turns that on here. Coins that already exist keep what they were made with.
    Settings/coin_supply.py reads it.
    """

    fixed = models.BooleanField(default=False)
    changed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    changed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return 'Fixed' if self.fixed else 'Reissuable'


class UserProfile(models.Model):
    THEME_CHOICES = [
        ('default', 'Default (Dark)'),
        ('light', 'Light'),
        ('dark', 'Dark'),
    ]
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    theme = models.CharField(max_length=20, choices=THEME_CHOICES, default='default')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name_plural = "User Profiles"
    
    def __str__(self):
        return (
            f"UserProfile(user={self.user.username}, "
            f"theme={self.theme})"
        )


class MembershipPlan(models.Model):
    """Membership plan scaffold with feature codes for gated functionality."""
    code = models.SlugField(max_length=50, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    feature_codes = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f"MembershipPlan(code={self.code}, active={self.is_active})"


class UserMembership(models.Model):
    """Maps a user to a membership plan used for feature access checks."""
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
        ('cancelled', 'Cancelled'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='membership')
    plan = models.ForeignKey(MembershipPlan, on_delete=models.PROTECT, related_name='memberships')
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='active')
    starts_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"UserMembership(user={self.user.username}, plan={self.plan.code}, status={self.status})"


class Alert(models.Model):
    """One kind of trouble that staff have been told about, so that they are told once and not every few minutes.

    Settings/alerts.py keeps these. A row stays for good and is switched on again when the same trouble comes back.
    """

    key = models.CharField(max_length=120, unique=True)
    message = models.TextField()
    active = models.BooleanField(default=True, db_index=True)
    first_seen_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    # Empty while nobody has been told yet, for instance because no email could be sent.
    last_emailed_at = models.DateTimeField(null=True, blank=True)
    emails_sent = models.PositiveIntegerField(default=0)
    cleared_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-active', '-last_seen_at']

    def __str__(self):
        return f"Alert({self.key}, {'active' if self.active else 'cleared'})"
