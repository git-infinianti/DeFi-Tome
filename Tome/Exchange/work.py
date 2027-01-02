"""Quibs at work. They stay in the wallet of their owner, and a job lasts as long as they do.

A quib that goes into Quibloom, into a town or to somebody else leaves that wallet, so it never works in two places. The site looks
at moments that nobody knows before (earnings.look). Time since the look before only counts if the quib is still there.
"""
from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from Frontier.residents import is_grown, power_of, talent_of
from Chain.actions import perform, undo_for
from Chain.chain import AtomicTransaction, ChainError, call, user_addresses, user_party
from Chain.models import ChainAction
from Quibloom import art, quibs
from Quibloom.rules import RARITIES

from . import rules
from .models import Company, Effort, Job

# Other parts of the site where a quib works while it stays in a wallet add a function here in AppConfig.ready(): it gets the Quib and
# returns why it can't take a job here now, or ''.
KEPT_BY_OTHERS = []


def why_busy(quib):
    """Why a quib can't go into a town or a game of Quibloom now, or ''. Frontier and Quibloom ask this (Quibloom/places.py)."""
    job = Job.objects.filter(quib=quib, ended_at=None).select_related('company').first()
    if job is None:
        return ''
    return f'This quib works for {job.company.title} on the Quib Exchange. Let it rest there first.'


def asset_names(user):
    """The names of the quibs in somebody's wallet, as the network has them now."""
    return {
        name for address in user_addresses(user)
        for name, amount in (call('listassetbalancesbyaddress', address) or {}).items() if '#QUIB-' in name and amount
    }


def quibs_of(user, company_network):
    """The grown quibs in somebody's wallet."""
    found = quibs.in_wallets().filter(garden__network_mode=company_network, asset__in=asset_names(user))
    return [quib for quib in found if is_grown(quib)]


def name_of(quib):
    return art.title(quib.traits)


def describe(quib):
    return {
        'quib': quib, 'name': name_of(quib), 'rarity': RARITIES[quib.rarity], 'talent': talent_of(quib),
        'trade': dict(Company.TRADES)[talent_of(quib)], 'power': round(power_of(quib) / 100),
    }


def open_jobs(user):
    return Job.objects.filter(user=user, ended_at=None).select_related('company', 'quib')


def start(user, company, quib_id, kind):
    """Send a quib to work or to research. It leaves the job that it has now."""
    if company.status != Company.OPEN:
        raise ChainError('This company is closing and takes nobody new.')
    if kind not in dict(Job.KINDS):
        raise ChainError('Choose whether it should work or do research.')
    quib = next((one for one in quibs_of(user, company.network_mode) if str(one.pk) == str(quib_id)), None)
    if quib is None:
        raise ChainError('Only a grown quib that is in your wallet can do this.')
    busy = next((why for ask in KEPT_BY_OTHERS if (why := ask(quib))), '')
    if busy:
        raise ChainError(busy)
    current = Job.objects.filter(quib=quib, ended_at=None).first()
    if current and (current.company_id, current.kind, current.user_id) == (company.pk, kind, user.pk):
        raise ChainError('It is already doing that.')
    if current:
        end(current, is_there=current.user_id == user.pk)
    now = timezone.now()
    try:
        return Job.objects.create(
            company=company, user=user, quib=quib, kind=kind, power=power_of(quib), talent=talent_of(quib), started_at=now, counted_at=now,
        )
    except IntegrityError as exc:
        raise ChainError('This quib was just given another job. Look again.') from exc


def end(job, is_there):
    """Let a quib rest. is_there: whether it is still in the wallet of its owner, so that the time up to now counts."""
    if is_there:
        count(job)
    Job.objects.filter(pk=job.pk, ended_at=None).update(ended_at=timezone.now())


def stop(user, job_id):
    job = open_jobs(user).filter(pk=job_id if str(job_id).isdecimal() else None).first()
    if job is None:
        raise ChainError('That quib has no job right now.')
    end(job, is_there=job.quib.asset in asset_names(user))
    return job


def count(job, now=None):
    """Add the time since the last count to the term that runs."""
    now = now or timezone.now()
    company = job.company
    term = company.term
    if term is None:
        return
    with transaction.atomic():
        effort, _is_new = Effort.objects.get_or_create(term=term, job=job)
        since = Job.objects.values_list('counted_at', flat=True).get(pk=job.pk)
        # Whoever changes counted_at counts. A second one at the same moment does nothing.
        if since >= now or not Job.objects.filter(pk=job.pk, ended_at=None, counted_at=since).update(counted_at=now):
            return
        seconds = (now - max(since, term.started_at)).total_seconds()
        points = rules.points(job, company, term, seconds, has_lunch(effort))
        Effort.objects.filter(pk=effort.pk).update(points=F('points') + points)


def count_all(company, now=None):
    """Count every job of a company, and end those whose quib is not there any more."""
    people = {}
    for job in company.jobs.filter(ended_at=None).select_related('company', 'quib', 'user'):
        people.setdefault(job.user, []).append(job)
    for user, jobs in people.items():
        there = asset_names(user)
        for job in jobs:
            if job.quib.asset in there:
                count(job, now)
            else:
                end(job, is_there=False)


# ---------- Lunch ----------

def has_lunch(effort):
    return bool(effort and effort.lunch_id and effort.lunch.status != ChainAction.STATUS_FAILED)


def buy_lunch(user, job_id, most):
    """Pay the company in its coin, so that a quib gets more done until the earnings day. most: the price that the player saw."""
    job = open_jobs(user).filter(pk=job_id if str(job_id).isdecimal() else None, kind=Job.WORK).first()
    if job is None:
        raise ChainError('That quib is not at work right now.')
    company, term = job.company, job.company.term
    if job.quib.asset not in asset_names(user):
        raise ChainError('This quib is not in your wallet any more.')
    if has_lunch(Effort.objects.filter(term=term, job=job).select_related('lunch').first()):
        raise ChainError('It already had lunch. That lasts until the earnings day.')
    price = rules.lunch_price(company, term)
    if f'{price.normalize():f}' != str(most):
        raise ChainError('The price of lunch just changed. Look at it again.')
    # Everything until now was done without lunch.
    count(job)
    payer = user_party(user)
    build = AtomicTransaction(payer)
    build.move(payer, company.vault.address, company.coin, price)

    def record(action):
        changed = Effort.objects.filter(term=term, job=job, lunch=None, term__ended_at=None).update(lunch=action)
        if not changed:
            raise ChainError('It already had lunch, or it was just earnings day. Look again.')
    return perform(user, 'exchange_lunch', f'Lunch for {job.quib.asset} at {company.title}', build, record=record)


@undo_for('exchange_lunch')
def _undo_lunch(action):
    Effort.objects.filter(lunch=action).update(lunch=None)


# ---------- Research ----------

def researched(user, term):
    """Seconds of an average quib that somebody has put into looking at a company since its last earnings day."""
    done = Effort.objects.filter(term=term, job__user=user, job__kind=Job.RESEARCH).aggregate(sum=Sum('points'))['sum'] or 0
    now = timezone.now()
    for job in term.company.jobs.filter(user=user, kind=Job.RESEARCH, ended_at=None):
        done += job.power * max(0, int((now - max(job.counted_at, term.started_at)).total_seconds()))
    return done // 10_000
