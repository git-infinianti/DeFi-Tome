"""What an admin fills in to open a town. The options come from the parts of the game, each with its own field."""
from decimal import ROUND_DOWN, Decimal
from functools import cached_property

from django import forms

from Lucky.models import House
from Chain.chain import EVR, ChainError
from Quibloom import options as option_kinds
from Quibloom.forms import HeldCoins, _option_field, _text
from Quibloom.models import Garden
from Settings import coin_supply

from . import open as opening, options as town_options
from .models import COIN, UNITS

LABELS = {
    'coin': ('The coin', 'Wages, prices, loans and fees are all in this coin.'),
    'berry': ('First good', 'Gathered every day. Players trade it and give it as security for a loan.'),
    'timber': ('Second good', 'Gathered every day, less than the first. Players build with it.'),
    'crystal': ('Third good', 'The rarest of the three. Players build with it.'),
}


def shared_coins():
    """The coins of the Quibloom games and casinos that are open here: coin -> where it is used."""
    found = {}
    for title, coin in (
        *Garden.objects.here().filter(status=Garden.STATUS_OPEN).values_list('title', 'coin'),
        *House.objects.here().filter(status=House.STATUS_OPEN).values_list('title', 'coin'),
    ):
        if coin != EVR:
            found.setdefault(coin, title)
    return found


class TownForm(forms.Form):
    """user pays for the town. held: what held_coins() found."""

    title = _text('Name of the town', 'Quib Frontier', help_text='What players see in the arcade.')

    def __init__(self, *args, user, held=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.user, self.plan = user, None
        games = shared_coins()
        # A coin that players know from another game comes first.
        self.held = sorted(((name, amount) for name, amount in held if name != EVR), key=lambda one: one[0] not in games)
        self.shared = [(name, games[name], amount) for name, amount in self.held if name in games]
        for unit in UNITS:
            self._add_ware(unit)
        for option in town_options.offered():
            self.fields[option.key] = _option_field(option)

    def _add_ware(self, unit):
        shared = self.shared[0] if unit == COIN and self.shared else None
        picks = HeldCoins(self.held)
        typing = {'autocapitalize': 'characters', 'autocomplete': 'off'}
        self.fields.update({
            f'{unit}-from': forms.CharField(initial=opening.EXISTING if shared else opening.NEW, required=False),
            f'{unit}-name': _text('Short name', self._free_name(unit), help_text='Letters and numbers. It can\'t be changed later.', widget=forms.TextInput(attrs=typing)),
            f'{unit}-supply': _text(
                'How many to make', opening.SUPPLY[unit], help_text=coin_supply.supply_help('All of them start in the town.'),
                widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'off'}),
            ),
            f'{unit}-units': forms.ChoiceField(
                label='Decimal places', required=False, initial=opening.DECIMALS, help_text='With 2, the smallest amount in a wallet is 0.01.',
                choices=[(str(number), str(number)) for number in range(9)], error_messages={'invalid_choice': 'Choose one of these.'},
            ),
            f'{unit}-about': forms.CharField(
                label='Description', required=False, max_length=1000, widget=forms.Textarea(attrs={'rows': 2, 'placeholder': opening.about(unit, '')}),
                help_text='Everybody can read it on the network. Leave it empty for the one above.',
            ),
            f'{unit}-coin': forms.CharField(label='Which one', required=False, widget=picks, initial=shared[0] if shared else ''),
            f'{unit}-deposit': _text(
                'How many to put in', self._part(shared[2]) if shared else '', help_text='They go to the town for good. You can\'t take them out again.',
                widget=forms.TextInput(attrs={'inputmode': 'decimal', 'autocomplete': 'off'}),
            ),
        })

    @staticmethod
    def _part(amount):
        """Half of what somebody has, in round numbers."""
        half = amount / 2
        return f'{half.quantize(Decimal(1), ROUND_DOWN) if half >= 1 else half.normalize():f}'

    @staticmethod
    def _free_name(unit):
        """The usual name, or the first with a number behind it that no town has yet."""
        name, taken = opening.NAMES[unit], {asset.rpartition('/')[2] for asset in opening.taken_names()}
        return next(one for one in (name, *(f'{name}{number}' for number in range(2, 1000))) if one not in taken)

    def ware_values(self, unit):
        found = {key: self.cleaned_data.get(f'{unit}-{key}', '') for key in ('from', 'name', 'supply', 'units', 'about', 'coin', 'deposit')}
        return {**found, 'supply': found['supply'].replace(',', ''), 'deposit': found['deposit'].replace(',', '')}

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        wares = []
        for unit in UNITS:
            try:
                wares.append(opening.read_ware(self.user, unit, self.ware_values(unit), data['title']))
            except opening.PlanError as exc:
                self.add_error(f'{unit}-{exc.field or "from"}', str(exc))
        values, wrong = {}, False
        for option in town_options.offered():
            try:
                values[option.key] = town_options._read_one(option, data.get(option.key), 8)
            except town_options.OptionError as exc:
                self.add_error(option.key, str(exc))
                wrong = True
        try:
            title = opening.read_title(data['title'])
            opening.check_apart(wares)
            if not wrong:
                values = opening.settled(town_options.to_json(town_options.read(values)), title, wares)
        except opening.PlanError as exc:
            self.add_error('title' if exc.field == 'title' else f'{exc.field}-from', str(exc))
        except town_options.OptionError as exc:
            self.add_error(None, str(exc))
        if not self.errors:
            self.plan = opening.Plan(title, wares, values)
        return data

    @cached_property
    def wares(self):
        """The fields of each of the four, for the template."""
        return [{
            'unit': unit, 'title': LABELS[unit][0], 'text': LABELS[unit][1], 'chosen': self[f'{unit}-from'].value() or opening.NEW,
            'error': self.errors.get(f'{unit}-from', [''])[0],
            **{key: self[f'{unit}-{key}'] for key in ('from', 'name', 'supply', 'units', 'about', 'coin', 'deposit')},
        } for unit in UNITS]

    @cached_property
    def groups(self):
        """[{name, fields: [(option, field)], is_open}], as the parts of the game order them."""
        found = {}
        for option in town_options.offered():
            found.setdefault(option.group, []).append((option, self[option.key]))
        return [
            {'name': name, 'fields': fields, 'is_open': any(field.errors for _option, field in fields)} for name, fields in found.items()
        ]

    def carried(self):
        """Every field as it was typed, for the page that asks to confirm."""
        return [(name, self.data[name]) for name in self.fields if name in self.data]

    def create(self):
        """Open the town. Everything is checked once more on the way."""
        if self.plan is None:
            raise ChainError('Something in the form needs another look. Nothing was sent.')
        data = self.cleaned_data
        return opening.create_land(self.user, data['title'], {unit: self.ware_values(unit) for unit in UNITS}, self.plan.options)


def _same(value, fixed):
    if isinstance(fixed, bool) or not isinstance(fixed, (int, Decimal)):
        return value == fixed
    try:
        return Decimal(str(value)) == fixed
    except (ArithmeticError, ValueError):
        return False


def described(values, names=None):
    """The options in words, in the groups of the form: [(group, [(label, text)])]. values: Land.rules or a plan's options.
    names: unit -> what the coin and goods are called in this town."""
    found, left_out = {}, town_options.fixed()
    for option in town_options.all_options():
        value = values.get(option.key, option.default)
        if option.key in left_out and _same(value, left_out[option.key]):
            continue  # no longer a choice, and this town has it as every new one
        if option.kind == option_kinds.YES_NO:
            text = 'Yes' if value else 'No'
        elif option.kind == option_kinds.CHOICE:
            text = (names or {}).get(value) or dict(option.choices).get(value, str(value))
        else:
            number = Decimal(str(value)).normalize()
            text = f'{number:,f}' + ('%' if option.kind == option_kinds.PERCENT else '')
        found.setdefault(option.group, []).append((option.label, text))
    return list(found.items())
