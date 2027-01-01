"""What an admin fills in to open a game. The options come from options.py, each with its own field."""
from decimal import Decimal

from django import forms

from Chain.chain import EVR, ChainError, coin_units, held_coins, normalize_coin, parse_amount
from Settings import coin_supply
from User.templatetags.site_tags import amount as shown_amount
from Wallet.asset_details import AssetDetailsForm
from Wallet.asset_display import short_name

from . import coin as money, options, proof, rewards, rules, upkeep
from .models import Garden
from .network import evr_name

NEW, EXISTING = 'new', 'existing'
NEW_COIN_COST = 100
GROUP_TEXTS = {
    options.REWARDS: 'What players earn, and the limits. Everything is paid from the reward fund.',
    options.POWER: 'Each quib gets its own earning power when it is made and keeps it for life. It is somewhere in the range of its level, and the rarer the quib, the more likely near the top. 100% earns the rewards above as they are.',
    options.DAMPING: 'Two ways to keep the fund healthy: rewards go down for a player the more they earned that day, and for everyone when the fund runs low.',
    options.SHOP: 'What items cost. Players pay from their own wallet.',
    options.PET: 'How much looking after the pets need.',
    options.QUIBS: 'Every pet is an asset of its own, a quib, with a look that no other has. Players pay 5 {evr} for one, which the network destroys. Here you choose how rare the special looks are.',
    options.UPKEEP: 'What players pay to keep their quib, for as long as they choose: {evr} and the coin of the game together. The {evr} goes to the interest fund, and the coin to the reward fund. Set 0 {evr} for a time that you don\'t want to offer. If the coin is EVR, only the {evr} price counts.',
    options.FAMILIES: 'Two grown quibs can have an egg, and after a long life a quib can retire. An egg is meant to be expensive, like new money from a central bank: the {evr} goes to the interest fund, and of the coin part is destroyed and the rest goes to the reward fund. A retired quib is kept as a keepsake that earns nothing, or destroyed for a small reward from the fund.',
    options.INTEREST: 'A quib works like a savings deposit. While it is looked after well, its player earns interest on what was paid into it. The interest in {evr} comes from upkeep, and the interest in the coin from the reward fund, once that covers the rewards. Nothing is promised that isn\'t there.',
}

CHANCES = [option.key for option in options.OPTIONS if option.group == options.QUIBS]
UPKEEP_PRICES = [option.key for option in options.OPTIONS if option.group == options.UPKEEP and option.kind == options.EVR]


class HeldCoins(forms.Select):
    """Coins with how much of each someone has, which site.js shows on the cards."""

    def __init__(self, held):
        super().__init__(choices=[(name, f'{short_name(name)}, you have {shown_amount(amount)}') for name, amount in held], attrs={'data-picks': ''})
        self.held, self.reissuable = dict(held), {}

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        option['attrs']['data-balance'] = f'{self.held[value]:f}'
        if value in self.reissuable:
            option['attrs']['data-reissuable'] = 'yes' if self.reissuable[value] else 'no'
        return option


def _text(label, initial='', **options):
    return forms.CharField(label=label, initial=initial, required=False, max_length=60, **options)


def _option_field(option):
    if option.kind == options.YES_NO:
        return forms.BooleanField(label=option.label, help_text=option.help, initial=option.default, required=False)
    if option.kind == options.CHOICE:
        return forms.ChoiceField(
            label=option.label, help_text=option.help, initial=option.default, choices=option.choices,
            error_messages={'required': 'Choose one of these.', 'invalid_choice': 'Choose one of these.'},
        )
    widget = forms.TextInput(attrs={'inputmode': 'decimal' if option.is_decimal else 'numeric', 'autocomplete': 'off'})
    if option.places:
        step = Decimal(1).scaleb(-option.places)
        widget = forms.NumberInput(attrs={'min': option.low, 'max': option.high, 'step': f'{step:f}'})
    return _text(
        option.label, f'{option.default:f}' if option.is_decimal else option.default, help_text=option.help, widget=widget,
    )


class GameForm(forms.Form):
    """user pays for the game. held: what held_coins() found."""

    title = _text('Title', 'Quibloom', help_text='What players see in the arcade.')
    coin_choice = forms.ChoiceField(
        choices=((NEW, 'A new coin'), (EXISTING, 'A coin you have')), initial=NEW, widget=forms.RadioSelect,
        error_messages={'required': 'Choose a new coin or one you have.'},
    )
    new_name = _text('Name of the coin', 'SPARK', help_text='2 to 13 letters or numbers. It can\'t be changed later.',
                     widget=forms.TextInput(attrs={'autocapitalize': 'characters', 'autocomplete': 'off'}))
    new_supply = _text('How many to make', rules.SUPPLY, help_text='All of them go in the reward fund.',
                       widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'off'}))
    new_units = forms.TypedChoiceField(
        label='Decimal places', coerce=int, initial=0, required=False, empty_value=0,
        choices=[(0, '0, whole coins only')] + [(count, f'{count}, such as {Decimal(1).scaleb(-count):f}') for count in range(1, 9)],
    )
    reissuable = forms.BooleanField(
        label='Let me make more later (reissuable)', required=False,
        help_text='If you tick this, you can add to the supply or change the details later, and players are told so. '
                  'If you leave it off, there can never be more than this. It starts as the site\'s setting for new coins says.',
    )
    coin = forms.CharField(label='Coin', required=False)
    deposit = _text('How much to put in the reward fund', help_text='It moves from your wallet to the game. You can add more later, but not take it out again.',
                    widget=forms.TextInput(attrs={'inputmode': 'decimal', 'autocomplete': 'off'}))

    def __init__(self, *args, user, held, **kwargs):
        super().__init__(*args, **kwargs)
        self.user, self.held = user, dict(held)
        if Garden.objects.here().filter(title__iexact=self.fields['title'].initial).exists():
            self.fields['title'].initial = ''
        for option in options.OPTIONS:
            self.fields[option.key] = _option_field(option)
        self.fields['coin'].widget = HeldCoins(held)
        # The site's setting for new coins decides where the box starts. What the admin ticks wins.
        self.fields['reissuable'].initial = coin_supply.new_coins_reissuable()
        # What was typed is kept in initial when the node can't be reached. See views.create.
        typed = self.initial
        self.details = AssetDetailsForm(self.data if self.is_bound else None, initial={
            **self.default_details(typed.get('title'), typed.get('new_name')),
            **{key: typed[f'details-{key}'] for key in AssetDetailsForm.base_fields if f'details-{key}' in typed},
        })
        for name, field in self.fields.items():
            if field.help_text:
                field.widget.attrs['aria-describedby'] = f'id_{name}_help'

    @classmethod
    def names(cls):
        return [*cls.base_fields, *options.BY_KEY, *(f'details-{key}' for key in AssetDetailsForm.base_fields)]

    @staticmethod
    def default_details(title, name):
        """What people read about a new coin when the admin changes nothing. name: of the coin, as typed."""
        name = _title_of(name or 'SPARK')
        return {**money.default_details(str(title or '').strip() or 'Quibloom', name), 'name': name}

    # ---------- Checking ----------

    def is_valid(self):
        return super().is_valid() and not self.details_errors()

    def details_errors(self):
        """Only the details of a new coin matter."""
        return self.details.errors if self.is_bound and self['coin_choice'].value() == NEW else {}

    def show_reissuable(self, reissuable):
        """coin -> whether more of it can be made, for the coins to choose from."""
        self.fields['coin'].widget.reissuable = reissuable

    def coin_details(self):
        """The details for the network. Untouched ones follow the title and the coin, also without JavaScript."""
        found, data = self.details.metadata(), self.cleaned_data
        before = self.default_details('', '')
        now = self.default_details(data['title'], data['new_name'])
        return {key: now[key] if value == before.get(key) else value for key, value in found.items()}

    def clean_title(self):
        return self._checked(money._read_title, self.cleaned_data['title'])

    def _checked(self, function, *args):
        try:
            return function(*args)
        except ChainError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean(self):
        data = super().clean()
        units = None
        if data.get('coin_choice') == NEW:
            units = self._clean_new_coin(data)
        elif data.get('coin_choice') == EXISTING:
            units = self._clean_existing_coin(data)
        self.values = {options.UPKEEP_IN: 'EVR'}
        # The chances are only too much together, which is checked after each of them.
        fitting = {
            **options.defaults(), **dict.fromkeys(CHANCES, 0),
            **{f'power_low_{level}': 1 for level in options.POWERS}, **{f'power_high_{level}': 1000 for level in options.POWERS},
        }
        for option in options.OPTIONS:
            try:
                # Without a usable coin nobody knows its decimal places, so only the numbers are checked.
                read = options.read({**fitting, option.key: data.get(option.key)}, 8 if units is None else units)
                self.values[option.key] = read[option.key]
            except options.OptionError as exc:
                self.add_error(option.key, _sentence(str(exc).removeprefix(f'{option.label}: ')))
        if all(self.values.get(key) == 0 for key in UPKEEP_PRICES):
            self.add_error(UPKEEP_PRICES[0], 'Set a price for at least one of these four.')
        for level in options.POWERS:
            low, high = (self.values.get(f'power_{side}_{level}') for side in ('low', 'high'))
            if low and high and low > high:
                self.add_error(f'power_high_{level}', f'This can\'t be less than the least, which is {low}%.')
        together = sum(self.values.get(key, 0) for key in CHANCES)
        if together > 100:
            self.add_error(CHANCES[0], f'The four chances can\'t be more than 100 together. Yours make {together}.')
        return data

    def _clean_new_coin(self, data):
        if self.held.get(EVR, 0) < NEW_COIN_COST:
            self.add_error('coin_choice', f'A new coin costs {NEW_COIN_COST} {evr_name()}, and you have '
                                          f'{shown_amount(self.held.get(EVR, 0))} in your wallet.')
        try:
            data['new_supply'] = money._whole(data.get('new_supply'), 'This', 1, money.MAX_SUPPLY)
        except ChainError as exc:
            self.add_error('new_supply', str(exc))
        try:
            self.coin, units, self.fund = money._read_new_coin(
                money.require_issuer(), data.get('new_name'), data.get('new_supply') or 1, data.get('new_units') or 0,
            )
            return units
        except ChainError as exc:
            self.add_error('new_name', str(exc))

    def _clean_existing_coin(self, data):
        if data.get('coin') not in self.held:
            self.add_error('coin', 'Choose a coin from your wallet.')
            return None
        try:
            self.coin = normalize_coin(data['coin'])
            units = coin_units(self.coin)
        except ChainError as exc:
            self.add_error('coin', str(exc))
            return None
        try:
            self.fund = parse_amount(data.get('deposit'), self.coin, 'This')
            if self.fund > self.held[self.coin]:
                raise ChainError(f'You have {shown_amount(self.held[self.coin])} {self.coin} in your wallet.')
        except ChainError as exc:
            self.add_error('deposit', str(exc))
        return units

    # ---------- For the page ----------

    def coin_label(self):
        """The coin's name as players will read it, as far as it is chosen."""
        if self['coin_choice'].value() == EXISTING:
            return money.coin_title(self['coin'].value() or next(iter(self.held), ''))
        return _title_of(self['new_name'].value())

    def groups(self):
        return [
            {
                'name': name, 'text': text.format(evr=evr_name()),
                'fields': [(option, self[option.key]) for option in options.OPTIONS if option.group == name],
            }
            for name, text in GROUP_TEXTS.items()
        ]

    def carried(self):
        """What was typed, for the hidden fields of the next step."""
        return [(name, self.data[name]) for name in self.names() if self.data.get(name)]

    def create(self):
        """Open the game. Call when the form is valid."""
        data = self.cleaned_data
        is_new = data['coin_choice'] == NEW
        return money.create_garden(
            self.user, title=data['title'], coin_choice=data['coin_choice'], coin=data['coin'],
            new_name=data['new_name'], new_supply=data['new_supply'], new_units=data['new_units'],
            deposit=data['deposit'], options={option.key: data[option.key] for option in options.OPTIONS},
            reissuable=is_new and data['reissuable'], details=self.coin_details() if is_new else None,
        )


def _title_of(name):
    return str(name or '').strip().replace('_', ' ').capitalize()


def _sentence(text):
    return text[:1].upper() + text[1:]


def most_per_day(values):
    """The most a player with one happy pet can earn in a day, without the bonus for growing up: with an average quib,
    and with the best there can be."""
    day = proof.coins(rewards.full_day(values))
    return tuple((day * Decimal(float(power)) / 100).quantize(Decimal('0.01')) for power in (
        rewards.average_quib(values), rewards.best_quib(values),
    ))


def described(values, coin_name, has_interest=True):
    """The options as (group, [(label, value)]), for reading."""
    def shown(option):
        value = values[option.key]
        if option.kind == options.YES_NO:
            return 'Yes' if value else 'No'
        if option.key == 'care_hours' and not value:
            return 'No limit'
        if option.key in ('fund_days', 'retire_days') and not value:
            return 'Never'
        if option.kind == options.EVR and option.key not in UPKEEP_PRICES:
            return f'{shown_amount(value)} {evr_name()}'
        if option.kind == options.CHOICE:
            return dict(option.choices)[value]
        if option.key in UPKEEP_PRICES and not value:
            return 'Not offered'
        if option.key in UPKEEP_PRICES:
            return f'{shown_amount(value)} {evr_name() if upkeep.is_in_evr(values) else coin_name}'
        return f'{shown_amount(value)} {coin_name}' if option.kind == options.COIN else (
            f'{value}%' if option.kind == options.PERCENT else f'{value:,}')
    def is_shown(option):
        if option.group == options.INTEREST:
            return has_interest and (not option.key.startswith('interest_coin_') or has_coin_part)
        return not option.key.startswith('upkeep_coin_') or has_coin_part and values[option.key] > 0
    has_coin_part = coin_name != money.EVR and any(offer['coin_price'] for offer in upkeep.offered(values))
    groups = [
        (group, [(option.label, shown(option)) for option in options.OPTIONS if option.group == group and is_shown(option)])
        for group in GROUP_TEXTS if group != options.INTEREST or has_interest
    ]
    dict(groups)[options.QUIBS].insert(0, ('Chance of a common quib', f'{100 - sum(values[key] for key in CHANCES)}%'))
    if not values['damp_percent']:
        # Then it says nothing after how much.
        groups = [(group, [row for row in rows if row[0] != options.BY_KEY['damp_after'].label]) for group, rows in groups]
    if not upkeep.applies(values):
        # A game from before there was upkeep.
        groups = [(group, rows) for group, rows in groups if group != options.UPKEEP]
    return groups
