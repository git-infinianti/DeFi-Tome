"""The rules of the Quibery, as plain functions of its record. Nothing here reads the network, the clock or the database.

Another site that has a vault's record, and can look up its transactions, gets the same rank, the same skills and the same
finished orders by calling replay(). That is the proof of game: each piece of work in the record is a confirmed transaction,
and everything a player has in the Quibery follows from the record by these rules alone.

Changing a number here changes the rank of everybody who already played. So a new rule gets a new RULES version, and
replay() keeps the old numbers for records made under the old version.
"""
from dataclasses import dataclass, field

RULES = 1

TELLER, KEEPER, LENDER, SAVER, APPRAISER = DESKS = ('teller', 'keeper', 'lender', 'saver', 'appraiser')
DESK_NAMES = {
    TELLER: 'Teller', KEEPER: 'Pool keeper', LENDER: 'Lender', SAVER: 'Saver', APPRAISER: 'Appraiser',
}
DESK_JOBS = {
    TELLER: 'Swaps one coin for another in a pool.',
    KEEPER: 'Puts coins into pools, so that others can swap, and collects the fees they pay.',
    LENDER: 'Lends coins out, borrows against locked coins, and settles loans that are in trouble.',
    SAVER: 'Buys savings certificates that pay a fixed rate, and cashes them in when they are due.',
    APPRAISER: 'Reports the prices of coins, which lending goes by.',
}

# Which transactions of the Counting House count as work at which desk. Taking coins out of a pool counts against the pool keeper
# on that day, so that putting the same coins in and out again gets nowhere.
DESK_OF = {
    'pool_swap': TELLER,
    'pool_open': KEEPER, 'pool_deposit': KEEPER, 'pool_claim': KEEPER,
    'lending_open': LENDER, 'lend': LENDER, 'borrow': LENDER, 'repay': LENDER, 'liquidate': LENDER,
    'savings_fund': SAVER, 'savings_buy': SAVER, 'savings_redeem': SAVER,
    'price_source': APPRAISER, 'price_report': APPRAISER,
}
TAKES_BACK = {'pool_remove': KEEPER}
WATCHED_KINDS = (*DESK_OF, *TAKES_BACK)

# At most this much work counts at one desk on one day. Fees make every transaction cost something, and this makes many small
# ones no faster than a few real ones.
DAILY_PER_DESK = 3

# A clerk's skill comes from the work done at its desk while it sat there.
SKILL_STEPS = (0, 5, 15, 40, 100)
SKILL_NAMES = ('New', 'Able', 'Skilled', 'Expert', 'Master')


@dataclass(frozen=True)
class Rank:
    number: int
    name: str
    works: int
    days: int
    desks: int
    orders: int
    # Kinds of transaction that have to be in the record at least once.
    needs: tuple
    # Desks where a clerk can sit, and how many orders can be taken in a day.
    open_desks: tuple
    orders_a_day: int
    room: str


RANKS = (
    Rank(0, 'Counter hand', 0, 0, 0, 0, (), (TELLER, KEEPER), 3, 'The front counter'),
    Rank(1, 'Teller', 8, 3, 2, 2, (), (TELLER, KEEPER, SAVER), 5, 'The counting room'),
    Rank(2, 'Treasurer', 30, 10, 4, 10, (), (TELLER, KEEPER, SAVER, LENDER), 8, 'The strongroom'),
    Rank(3, 'Master of Coin', 90, 30, 5, 30, ('savings_redeem', ('repay', 'liquidate')), DESKS, 12, 'The great vault'),
)
NEEDS_WORDS = {
    'savings_redeem': 'a savings certificate cashed in when it was due',
    ('repay', 'liquidate'): 'a loan paid back or settled',
}


def skill_of(works):
    """The skill level, 0 to 4, of a clerk that has done this much counted work."""
    return max(level for level, least in enumerate(SKILL_STEPS) if works >= least)


def next_skill(works):
    level = skill_of(works)
    return SKILL_STEPS[level + 1] if level + 1 < len(SKILL_STEPS) else None


@dataclass
class Clerk:
    desk: str
    quib: str
    since: int
    works: int = 0

    @property
    def skill(self):
        return skill_of(self.works)


@dataclass
class Taken:
    order: str
    desk: str
    kind: str
    # Transaction kinds that finish it, and what details must match (such as the pool).
    finish: tuple
    match: dict
    day: str
    at: int
    done_by: str = ''


@dataclass
class Vault:
    """A vault as its record says. See replay()."""

    rules: int = RULES
    # (day, desk) -> counted work
    by_day: dict = field(default_factory=dict)
    kinds_done: set = field(default_factory=set)
    clerks: dict = field(default_factory=dict)
    taken: dict = field(default_factory=dict)
    seals: dict = field(default_factory=dict)
    txids: list = field(default_factory=list)
    entries: int = 0
    head: str = ''

    @property
    def works(self):
        return sum(max(0, count) for count in self.by_day.values())

    @property
    def days(self):
        return len({day for (day, _desk), count in self.by_day.items() if count > 0})

    @property
    def desks(self):
        return len({desk for (_day, desk), count in self.by_day.items() if count > 0})

    @property
    def orders_done(self):
        return sum(1 for one in self.taken.values() if one.done_by)

    def has(self, need):
        return bool(self.kinds_done & set(need if isinstance(need, tuple) else (need,)))

    def missing(self, rank):
        """What is still needed for a rank, as short phrases. Empty when it is reached."""
        left = []
        for have, want, words in ((self.works, rank.works, 'pieces of work'), (self.days, rank.days, 'days of work'),
                                  (self.desks, rank.desks, 'desks worked at'), (self.orders_done, rank.orders, 'orders done')):
            if have < want:
                left.append(f'{want - have} more {words}')
        left += [NEEDS_WORDS[need] for need in rank.needs if not self.has(need)]
        return left

    @property
    def rank(self):
        reached = RANKS[0]
        for rank in RANKS[1:]:
            if self.missing(rank):
                break
            reached = rank
        return reached

    def taken_on(self, day):
        return [one for one in self.taken.values() if one.day == day]


def _count(vault, day, desk, amount):
    key = (day, desk)
    before = vault.by_day.get(key, 0)
    after = min(DAILY_PER_DESK, before + amount)
    vault.by_day[key] = after
    return after - before


def replay(entries):
    """A Vault from its record: an iterable of (kind, data) in order. Unknown kinds are skipped, so that older code can read on."""
    vault = Vault()
    for kind, data in entries:
        vault.entries += 1
        if kind == 'open':
            vault.rules = int(data.get('rules', RULES))
        elif kind == 'seat':
            vault.clerks[data['desk']] = Clerk(data['desk'], data['quib'], int(data['at']))
        elif kind == 'unseat':
            clerk = vault.clerks.get(data['desk'])
            if clerk and clerk.quib == data['quib']:
                del vault.clerks[data['desk']]
        elif kind == 'work':
            vault.txids.append(data['txid'])
            work_kind, day = data['kind'], data['day']
            if work_kind in TAKES_BACK:
                _count(vault, day, TAKES_BACK[work_kind], -1)
                continue
            desk = DESK_OF.get(work_kind)
            if desk is None:
                continue
            vault.kinds_done.add(work_kind)
            counted = _count(vault, day, desk, 1)
            clerk = vault.clerks.get(desk)
            if counted and clerk:
                clerk.works += 1
        elif kind == 'take':
            vault.taken[data['order']] = Taken(
                data['order'], data['desk'], data['kind'], tuple(data['finish']), dict(data.get('match') or {}), data['day'], int(data['at']),
            )
        elif kind == 'drop':
            one = vault.taken.get(data['order'])
            if one and not one.done_by:
                del vault.taken[data['order']]
        elif kind == 'done':
            one = vault.taken.get(data['order'])
            if one and not one.done_by:
                one.done_by = data['txid']
        elif kind == 'seal':
            vault.seals[int(data['rank'])] = data['asset']
    return vault


def finishes(taken, work):
    """Whether a piece of work (a dict like the data of a work entry) finishes an order that was taken before it."""
    if taken.done_by or work['kind'] not in taken.finish or int(work['at']) < taken.at:
        return False
    # Two days to do it: an order is for the day it was posted, and a block can come after midnight.
    if int(work['at']) - taken.at > 2 * 24 * 3600:
        return False
    details = work.get('details') or {}
    return all(str(details.get(name)) == str(value) for name, value in taken.match.items())


def orders_per_desk(clerk):
    """How many orders of its desk a clerk finds on the board in a day."""
    return 1 + clerk.skill if clerk else 0


def loan_warning(clerk):
    """Below which health the lender warns about a loan in your wallet. 1 is where anyone can settle it."""
    return 1.10 + 0.05 * (clerk.skill if clerk else 0)
