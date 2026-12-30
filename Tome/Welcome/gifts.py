"""A little EVR for every new account, out of a pool that admins fill.

An account made while the gift is on gets in line, on the network that the site is on at that moment. It is paid once
its email address is confirmed and it has a wallet, in the order in which people signed up. When the pool is empty they
keep their place. The pool pays the network fee, because a new account has nothing to pay it with.

One person with many accounts is what costs money here, above all on Mainnet. So there is one gift for a mailbox, however
it is spelled, only a few for one email domain unless it is a large public one, and an end to the gifts of a day.
"""
import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from django.utils.crypto import salted_hmac

from Listings.dec_service import _ensure_system_user
from Practice.actions import perform, undo_for
from Practice.chain import (
    EVR,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    PracticeError,
    balance,
    new_vault,
    parse_amount,
    spendable_outputs,
    to_amount,
    user_party,
    vault_party,
)
from Practice.models import ChainAction
from Settings.networks import site_network
from Tome.rpc_client import NETWORK_MAINNET, get_current_network_mode, using_network_mode

from .models import USUAL_AMOUNT, WelcomeGift, WelcomePool

logger = logging.getLogger(__name__)

# How many accounts one transaction pays.
BATCH = 25
# Stays in the pool for the network fee of a payment.
FEE_ROOM = to_amount(20_000_000)
SMALLEST = to_amount(100_000)
USUAL_A_DAY = {NETWORK_MAINNET: 10}
MOST_A_DAY = 10_000
DAY = timedelta(days=1)
# Anyone with a domain of their own can have as many addresses there as they like.
PER_DOMAIN, DOMAIN_TIME = 3, timedelta(days=30)
PUBLIC_DOMAINS = frozenset('''
    gmail.com outlook.com hotmail.com live.com msn.com yahoo.com ymail.com icloud.com me.com mac.com aol.com proton.me
    protonmail.com pm.me gmx.com gmx.net gmx.de web.de t-online.de mail.com zoho.com fastmail.com yandex.com yandex.ru mail.ru
    qq.com 163.com 126.com naver.com hotmail.co.uk outlook.de outlook.fr hotmail.fr live.co.uk yahoo.co.uk yahoo.fr yahoo.de
    yahoo.co.in yahoo.co.jp orange.fr free.fr libero.it comcast.net att.net verizon.net btinternet.com
'''.split())
SHARED_ENDINGS = ('co', 'com', 'net', 'org', 'ac', 'edu', 'gov')


# ---------- The pool ----------

def pool_here():
    """The pool of the network in use. Not saved yet while nobody changed anything."""
    network = get_current_network_mode()
    return WelcomePool.objects.here().select_related('vault').first() or WelcomePool(
        network_mode=network, is_on=network != NETWORK_MAINNET, amount=USUAL_AMOUNT, a_day=USUAL_A_DAY.get(network, 100),
    )


def ready_pool():
    """The saved pool of the network in use, with an address to fill."""
    usual = pool_here()
    pool, _created = WelcomePool.objects.get_or_create(
        network_mode=usual.network_mode, defaults={'is_on': usual.is_on, 'amount': usual.amount, 'a_day': usual.a_day},
    )
    if pool.vault_id is None:
        vault = new_vault()
        # Two admins at once must not end up with two addresses.
        WelcomePool.objects.filter(pk=pool.pk, vault=None).update(vault=vault)
        pool.refresh_from_db()
    return pool


def affordable(pool, held):
    """How many gifts a pool can pay with what it holds."""
    return max(int((held - FEE_ROOM) // pool.amount), 0)


def set_terms(is_on, amount, a_day):
    """For gifts from now on, also for those who are in line already."""
    amount = parse_amount(amount, EVR, 'The gift')
    if amount < SMALLEST:
        raise PracticeError(f'The gift must be at least {SMALLEST.normalize():f} EVR.')
    text = str(a_day or '').strip()
    if not text.isdecimal() or not 1 <= int(text[:12]) <= MOST_A_DAY:
        raise PracticeError(f'Gifts a day: use a whole number from 1 to {MOST_A_DAY:,}.')
    pool = ready_pool()
    WelcomePool.objects.filter(pk=pool.pk).update(is_on=is_on, amount=amount, a_day=int(text))


def fill(user, amount):
    """Put EVR from the wallet of an admin in the pool. Returns the ChainAction."""
    amount, pool = parse_amount(amount, EVR), ready_pool()
    build = AtomicTransaction(user_party(user))
    build.move(build.payer, pool.vault.address, EVR, amount)
    return perform(user, 'welcome_fill', f'Put {amount.normalize():f} EVR in the pool for new accounts', build)


def take_back(user):
    """Move what is in the pool to the wallet of an admin, who pays the network fee. Returns the ChainAction."""
    pool = ready_pool()
    amount = to_amount(sum(output.sats for output in spendable_outputs([pool.vault.address], EVR)[:MAX_INPUTS_PER_COIN]))
    if not amount:
        raise PracticeError('The pool is empty.')
    build = AtomicTransaction(user_party(user))
    build.move(vault_party(pool.vault), build.payer.change, EVR, amount)
    return perform(user, 'welcome_take_back', f'Took {amount.normalize():f} EVR out of the pool for new accounts', build)


# ---------- Who gets it ----------

@receiver(post_save, sender=get_user_model(), dispatch_uid='welcome_gift')
def get_in_line(sender, instance, created, raw=False, **_kwargs):
    if not created or raw or instance.username == 'system':
        return
    with using_network_mode(site_network()):
        if pool_here().is_on:
            WelcomeGift.objects.create(user=instance)


def in_line():
    """New accounts that have done their part, the first to sign up first."""
    return WelcomeGift.objects.here().filter(
        action=None, user__is_active=True, user__email_verification__is_verified=True, user__user_wallet__isnull=False,
    ).select_related('user__user_wallet').order_by('id')


def _hash(kind, value):
    return salted_hmac(f'Welcome.{kind}', value, algorithm='sha256').hexdigest()


def _read_email(email):
    """The mailbox behind an email address, and the domain that someone had to register for it."""
    name, _at, domain = email.strip().lower().rpartition('@')
    name = name.partition('+')[0]
    if domain in ('gmail.com', 'googlemail.com'):
        name, domain = name.replace('.', ''), 'gmail.com'
    parts = domain.split('.')
    if domain not in PUBLIC_DOMAINS:
        keep = 3 if len(parts) > 2 and parts[-2] in SHARED_ENDINGS else 2
        registered = '.'.join(parts[-keep:])
    else:
        registered = domain
    return f'{name}@{domain}', registered


def mailbox_of(user):
    return _hash('mailbox', _read_email(user.email)[0])


def _domain_of(user):
    """'' for the large public ones, which have no limit."""
    domain = _read_email(user.email)[1]
    return '' if domain in PUBLIC_DOMAINS else _hash('domain', domain)


def _paid():
    return WelcomeGift.objects.here().exclude(action=None)


def left_today(pool):
    return max(pool.a_day - _paid().filter(action__created_at__gt=timezone.now() - DAY).count(), 0)


def _next(most):
    """The next gifts to pay, at most so many, without those over a limit. Sets their mailbox and domain."""
    chosen, mailboxes, domains = [], set(), {}
    for gift in in_line().iterator():
        if len(chosen) >= most:
            break
        gift.mailbox, gift.domain = mailbox_of(gift.user), _domain_of(gift.user)
        if gift.mailbox in mailboxes or _paid().filter(mailbox=gift.mailbox).exists():
            continue
        if gift.domain:
            if gift.domain not in domains:
                domains[gift.domain] = _paid().filter(
                    domain=gift.domain, action__created_at__gt=timezone.now() - DOMAIN_TIME,
                ).count()
            if domains[gift.domain] >= PER_DOMAIN:
                continue
            domains[gift.domain] += 1
        mailboxes.add(gift.mailbox)
        chosen.append(gift)
    return chosen


# ---------- Paying ----------

def pay():
    """Pay the next accounts in line on the network in use, in one transaction. Returns how many.

    Does nothing while the site is on the other network. Raises PracticeError when nothing was sent.
    """
    pool = pool_here()
    if not pool.is_on or pool.vault is None or pool.network_mode != site_network():
        return 0
    chosen = _next(min(BATCH, left_today(pool)))
    if not chosen:
        _note_low(pool, False)
        return 0
    enough_for = affordable(pool, balance(pool.vault.address, EVR))
    _note_low(pool, enough_for < len(chosen))
    chosen = chosen[:enough_for]
    if not chosen:
        return 0

    build = AtomicTransaction(vault_party(pool.vault))
    for gift in chosen:
        build.move(build.payer, user_party(gift.user).change, EVR, pool.amount)

    def record(action):
        for gift in chosen:
            if not WelcomeGift.objects.filter(pk=gift.pk, action=None).update(
                action=action, amount=pool.amount, mailbox=gift.mailbox, domain=gift.domain,
            ):
                raise PracticeError('These gifts are being paid already.')
        # Read again under the lock, because another payment may have been recorded since.
        current = WelcomePool.objects.get(pk=pool.pk)
        if not current.is_on or current.amount != pool.amount:
            raise PracticeError('An admin has just changed the gift.')
        if _paid().filter(action__created_at__gt=timezone.now() - DAY).count() > current.a_day:
            raise PracticeError('All gifts of today are given.')
    perform(
        _ensure_system_user(), 'welcome_gift',
        f'{pool.amount.normalize():f} EVR for {len(chosen)} new account{"" if len(chosen) == 1 else "s"}', build, record=record,
    )
    return len(chosen)


def _note_low(pool, is_low):
    if pool.is_low != is_low:
        WelcomePool.objects.filter(pk=pool.pk).update(is_low=is_low)


@undo_for('welcome_gift')
def _undo_gift(action):
    """They get their place in line back."""
    WelcomeGift.objects.filter(action=action).update(action=None, amount=None, mailbox='', domain='')


def pay_soon(user=None):
    """Pay after a request that may have made it possible, and never fail it. The scheduled job does what is left.

    user: only when this person is in line.
    """
    def run():
        try:
            if user is None or in_line().filter(user=user).exists():
                pay()
        except PracticeError as exc:
            logger.info('Welcome gifts wait: %s', exc)
        except Exception:
            logger.exception('Welcome gifts could not be paid.')
    transaction.on_commit(run)


# ---------- For the person ----------

def status_of(user):
    """What a new account should know about its gift, or None when there is nothing to say."""
    gift = WelcomeGift.objects.here().filter(user=user).select_related('action').first()
    pool = pool_here()
    if gift is None or getattr(user, 'casino_guest', None):
        return None
    if gift.action:
        return {'state': 'sent', 'amount': gift.amount, 'coin': pool.coin} if gift.action.is_open else None
    if not pool.is_on:
        return None
    verification = getattr(user, 'email_verification', None)
    if not (verification and verification.is_verified):
        state = 'email'
    elif getattr(user, 'user_wallet', None) is None:
        state = 'wallet'
    elif _paid().filter(mailbox=mailbox_of(user)).exists():
        state = 'had'
    else:
        state = 'line'
    return {'state': state, 'amount': pool.amount, 'coin': pool.coin}


def needs_filling():
    """Whether people wait because the pool of the network in use has too little."""
    pool = pool_here()
    if not pool.is_on:
        return False
    return pool.is_low or (pool.vault is None and in_line().exists())


def recent(limit=20):
    return _paid().select_related('user', 'action').order_by('-action_id', '-id')[:limit]


def counts():
    waiting = WelcomeGift.objects.here().filter(action=None, user__is_active=True, user__casino_guest=None).count()
    ready = in_line().count()
    return {'ready': ready, 'not_ready': waiting - ready, 'paid': _paid().exclude(action__status=ChainAction.STATUS_FAILED).count()}
