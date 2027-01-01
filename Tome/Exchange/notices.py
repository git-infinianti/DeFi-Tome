"""Telling people what happens to their companies: on every page of the site, and by email when it is urgent."""
import logging
from decimal import Decimal

from django.core.mail import send_mail
from django.utils import timezone

from User.models import EmailVerification

from .models import Company, Notice
from .rules import LEAST_OF_ALL

logger = logging.getLogger(__name__)

# Percent of the coins in people's hands from which somebody is close to taking a company over.
CLOSE = 40


def tell(company, users, key, text, urgent=False):
    Notice.objects.bulk_create(
        [Notice(user_id=user, company=company, key=key, text=text[:400], is_urgent=urgent) for user in set(users) if user], ignore_conflicts=True,
    )


def tell_about_control(company, term):
    """Warn whoever runs a company, and its founder, as soon as somebody else comes close to half of the coins or has more."""
    top = company.largest
    if not top or company.status == Company.CLOSED:
        return
    percent, who = Decimal(top['percent']), top['user']
    if who == company.manager_id or percent < CLOSE:
        return
    to = {company.manager_id, company.founder_id} - {who}
    owner = f'Somebody ({top["address"][:8]}…) has'
    if not top['has_most']:
        tell(company, to, f'close-{term.number}', (
            f'{owner} {percent.normalize():f}% of the coins of {company.title} that are in people\'s hands. With more than half, and at least {LEAST_OF_ALL}% of all there are, they would run the company.'
        ), urgent=True)
    elif who and who != company.stepped_down_id:
        tell(company, to, f'most-{term.number}', (
            f'{owner} {percent.normalize():f}% of the coins of {company.title} that are in people\'s hands. If they still have more than half on average on the '
            f'next earnings day, they run the company from then on. The coin itself stays with its creator.'
        ), urgent=True)
        tell(company, [who], f'most-{term.number}', (
            f'You have {percent.normalize():f}% of the coins of {company.title} that are in people\'s hands. If that is still more than half on average on the '
            'next earnings day, you run the company from then on.'
        ))


def send_mails(limit=20):
    """By email to those who confirmed their address. A mail that can't be sent is tried again."""
    sent = 0
    for notice in Notice.objects.filter(is_urgent=True, mailed_at=None, seen_at=None).select_related('user', 'company').order_by('id')[:limit]:
        address = notice.user.email
        if address and EmailVerification.objects.filter(user=notice.user, is_verified=True).exists():
            try:
                send_mail(f'{notice.company.title} on Quib Exchange', f'{notice.text}\n\nYou can read this on the site too, under Arcade, Quib Exchange.', None, [address])
            except Exception as exc:
                logger.warning('A notice of Quib Exchange could not be sent by email: %s', exc)
                break
            sent += 1
        Notice.objects.filter(pk=notice.pk).update(mailed_at=timezone.now())
    return sent
