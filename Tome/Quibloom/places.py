"""Where a quib is. A quib is in one place at a time, or in none, in a wallet:

    quibloom   it plays in a game of Quibloom (being made, or playing)
    town       it lives in a town of Quib Frontier
    daycare    it is an egg or a baby that a town's daycare raises
    rental     it lives in a town, rented out to another player there
    quibery    it sits at a desk of a Quibery vault
    company    it works for a company on the Quib Exchange, or looks into one

The last two keep the quib in the wallet of its owner, so any other place has to ask them first: Quibloom through KEPT_BY_OTHERS
here, a town through Frontier.wharf.KEPT_BY_OTHERS. in_two_places() is the check that none of it ever went wrong.
"""

QUIBLOOM, TOWN, DAYCARE, RENTAL, QUIBERY, COMPANY = 'quibloom', 'town', 'daycare', 'rental', 'quibery', 'company'
PLACES = (QUIBLOOM, TOWN, DAYCARE, RENTAL, QUIBERY, COMPANY)

# Other parts of the site where a quib works while it stays in a wallet add a function here in AppConfig.ready(): it gets the Quib and
# returns why it can't come into a game of Quibloom now, or ''.
KEPT_BY_OTHERS = []


def why_kept(quib):
    """Why a quib in a wallet can't come into Quibloom now, or ''."""
    return next((why for ask in KEPT_BY_OTHERS if (why := ask(quib))), '')


def _found(quibs=None):
    """place -> the ids of the quibs there, of quibs (a queryset of Quib or ids), or of all."""
    from Exchange.models import Job
    from Frontier.models import Lease, Resident
    from Quibery.models import Clerk
    from .models import Quib

    def only(query, field='quib'):
        return query if quibs is None else query.filter(**{f'{field}__in': quibs})

    staying = only(Resident.objects.filter(quib__isnull=False, status__in=(Resident.ARRIVING, Resident.HERE, Resident.LEAVING)))
    rented = set(Lease.objects.filter(resident__in=staying, status=Lease.RUNNING).values_list('resident__quib', flat=True))
    found = {
        QUIBLOOM: list(only(Quib.objects.filter(status__in=(Quib.STATUS_MAKING, Quib.STATUS_PLAYING)), 'pk').values_list('pk', flat=True)),
        DAYCARE: list(staying.filter(young=True).values_list('quib', flat=True)),
        QUIBERY: list(only(Clerk.objects.all()).values_list('quib', flat=True)),
        COMPANY: list(only(Job.objects.filter(ended_at=None)).values_list('quib', flat=True)),
    }
    grown = list(staying.filter(young=False).values_list('quib', flat=True))
    found[RENTAL] = [one for one in grown if one in rented]
    found[TOWN] = [one for one in grown if one not in rented]
    return found


def places_of(quib):
    """The places where this quib is, in the order of PLACES: [] in a wallet, one place otherwise. More than one is a mistake."""
    found = _found([quib.pk])
    return [place for place in PLACES for one in found[place] if one == quib.pk]


def in_two_places(quibs=None):
    """{quib id: [places]} of every quib that is in more than one place, or is counted twice in one (two towns, two desks). {} as it
    should be. quibs: only these (a queryset of Quib or ids)."""
    seen = {}
    for place, ids in _found(quibs).items():
        for one in ids:
            seen.setdefault(one, []).append(place)
    return {one: sorted(where, key=PLACES.index) for one, where in seen.items() if len(where) > 1}
