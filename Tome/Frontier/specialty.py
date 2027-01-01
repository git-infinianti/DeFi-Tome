"""Towns that are better at some goods than at others.

A town can be rich in one good and short of another: the wild there gives that much more, or less, of it a day. It is one factor in
what a quib finds (work.a_day and work.Outlook), so food, lunch and repairs, which follow what an average quib finds, follow it too.

'auto' picks the goods when the town is opened, from the SHA-256 of its name and its four assets (settle), before the options are
stored. So the rules, their fingerprint and the public record hold the goods themselves, and a replay needs nothing else. Towns from
before this option have neither (missing='none'), and find what they always found.
"""
from fractions import Fraction
from hashlib import sha256

from .models import GOODS
from .options import CHOICE, PERCENT, Option, OptionError

SPECIALTY = 'Specialty'
AUTO, NONE = 'auto', 'none'
NAMES = {AUTO: 'Chosen when the town opens', NONE: 'None', 'berry': 'The first good', 'timber': 'The second good', 'crystal': 'The third good'}
CHOICES = tuple((value, NAMES[value]) for value in (AUTO, NONE, *GOODS))

OPTIONS = (
    Option('rich_good', SPECIALTY, 'The good that this town is rich in', CHOICE, AUTO, choices=CHOICES, missing=NONE,
           help='The wild gives more of it every day. With "Chosen when the town opens" the site picks one from the name of the town, '
                'and the rules say which.'),
    Option('rich_percent', SPECIALTY, 'How much more of it the wild gives a day', PERCENT, 25, 0, 100, missing=0),
    Option('poor_good', SPECIALTY, 'The good that this town is short of', CHOICE, AUTO, choices=CHOICES, missing=NONE,
           help='The wild gives less of it every day, so it is dearer to find here. It can\'t be the same good as the one above.'),
    Option('poor_percent', SPECIALTY, 'How much less of it the wild gives a day', PERCENT, 25, 0, 90, missing=0),
)


def check_options(chosen):
    rich, poor = chosen['rich_good'], chosen['poor_good']
    if rich == poor and rich in GOODS:
        raise OptionError('Specialty: a town can\'t be rich in the same good that it is short of. Choose two different goods.')


def settle(values, seed):
    """values with 'auto' replaced by goods, the same every time for the same seed. values: options as read or as JSON."""
    rich, poor = values.get('rich_good', NONE), values.get('poor_good', NONE)
    if AUTO not in (rich, poor):
        return values
    roll = int(sha256(f'specialty:{seed}'.encode()).hexdigest(), 16)
    if rich == AUTO:
        left = [good for good in GOODS if good != poor]
        rich, roll = left[roll % len(left)], roll // len(left)
    if poor == AUTO:
        left = [good for good in GOODS if good != rich]
        poor = left[roll % len(left)]
    return {**values, 'rich_good': rich, 'poor_good': poor}


def seed_of(title, assets):
    """What is fixed about a town before it opens: its name and its four assets, in the order of the units."""
    return ' '.join((title, *assets))


def factor(rules, good):
    """What the wild gives of a good a day, against a town without a specialty, as a Fraction."""
    if rules.get('rich_good') == good:
        return Fraction(100 + rules['rich_percent'], 100)
    if rules.get('poor_good') == good:
        return Fraction(100 - rules['poor_percent'], 100)
    return Fraction(1)


def of(rules):
    """{rich, rich_percent, poor, poor_percent}: goods or None, and percents. None where the town has neither, or they change nothing."""
    rich = rules.get('rich_good') if rules.get('rich_good') in GOODS and rules.get('rich_percent') else None
    poor = rules.get('poor_good') if rules.get('poor_good') in GOODS and rules.get('poor_percent') else None
    if rich is None and poor is None:
        return None
    return {'rich': rich, 'rich_percent': rules['rich_percent'] if rich else 0, 'poor': poor, 'poor_percent': rules['poor_percent'] if poor else 0}


def words(rules, names):
    """'Rich in Timber, short of Crystal', or ''. names: good -> what it is called in this town."""
    found = of(rules)
    return line(found and found['rich'] and names[found['rich']], found and found['poor'] and names[found['poor']])


def sentences(rules, names):
    """What the page of a town says about it, or ''."""
    found = of(rules)
    if found is None:
        return ''
    parts = [
        found['rich'] and f'{names[found["rich"]]} is plentiful here: the wild gives {found["rich_percent"]}% more of it a day.',
        found['poor'] and f'{names[found["poor"]]} is scarce here: the wild gives {found["poor_percent"]}% less of it a day.',
    ]
    return ' '.join(part for part in parts if part)


def line(rich_name, poor_name):
    """The same from the names of the two goods, either of them empty."""
    text = ', '.join(part for part in (rich_name and f'rich in {rich_name}', poor_name and f'short of {poor_name}') if part)
    return text[:1].upper() + text[1:]
