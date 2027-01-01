"""What an admin fills in to open a casino or a slot machine. The options of a casino come from options.py."""
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from django import forms

from Chain.chain import EVR, ChainError, coin_units, normalize_coin, parse_amount, to_sats
from Quibloom.coin import MAX_SUPPLY, _read_new_coin, _whole, coin_title
from Quibloom.forms import NEW_COIN_COST, HeldCoins, _option_field, _sentence, _text, _title_of, held_coins
from Quibloom.models import Garden
from Quibloom.network import evr_name
from Settings import coin_supply
from User.templatetags.site_tags import amount as shown_amount
from Wallet.asset_details import AssetDetailsForm

from . import bank, machines, options, play
from .models import House, Machine
from .proof import coins, plain

SHARED, NEW, EXISTING = 'shared', 'new', 'existing'
FUND, WALLET = 'fund', 'wallet'
CHIPS, OTHER = 'chips', 'coin'
# Enough for a win of the biggest prize at the highest bet, with the options that a casino starts with.
MACHINE_SUPPLY = 1_000_000
GROUP_TEXTS = {
    options.CHIPS: 'What players pay for chips. 20% goes to the admins of this site in equal parts, 80% into a jackpot that players can win.',
    options.BETS: 'The limits for the small games and cards, which play against the bank.',
    options.MACHINES: 'What the casino opens with. You can open more machines later, also ones that pay another coin.',
    options.QUIBS: 'For players who bring a quib from the Quibloom game that you share the coin with.',
    options.GAMES_GROUP: 'Which games people can play, besides the slot machines.',
}
# Two digits of a tenth of the fund: enough for a bank, and most stays for the pets.
SUGGESTED_PART = Decimal('0.1')


def _amount_field(label, help_text='', initial=''):
    return _text(label, initial, help_text=help_text, widget=forms.TextInput(attrs={'inputmode': 'decimal', 'autocomplete': 'off'}))


def _point_to_help(form):
    for name, field in form.fields.items():
        if field.help_text:
            field.widget.attrs['aria-describedby'] = f'id_{name}_help'


def _units_field():
    return forms.TypedChoiceField(
        label='Decimal places', coerce=int, initial=0, required=False, empty_value=0,
        choices=[(0, '0, whole coins only')] + [(count, f'{count}, such as {Decimal(1).scaleb(-count):f}') for count in range(1, 9)],
    )


def _read_supply(form, data):
    """Put the number of new coins in data, or what is wrong with it on the page."""
    try:
        data['new_supply'] = _whole(data.get('new_supply'), 'This', 1, MAX_SUPPLY)
        return True
    except ChainError as exc:
        form.add_error('new_supply', str(exc))
        return False


def _cannot_pay(evr):
    """Why somebody with so much EVR can't make a coin, or ''."""
    if evr >= NEW_COIN_COST:
        return ''
    return f'A new coin costs {NEW_COIN_COST} {evr_name()}, and you have {shown_amount(evr)} in your wallet.'


# ---------- A casino ----------

def shared_gardens(held):
    """The open Quibloom games whose coin a casino can use, with how much could come from where. held: coin -> amount in the wallet."""
    found = []
    for garden in Garden.objects.here().filter(status=Garden.STATUS_OPEN).exclude(coin=EVR).select_related('pot'):
        most = bank.most_from_garden(garden)
        wanted = most * SUGGESTED_PART / bank.MOST_OF_FUND
        if wanted:
            wanted = wanted.quantize(Decimal(1).scaleb(max(wanted.adjusted() - 1, -garden.units)), ROUND_DOWN)
        found.append({'garden': garden, 'most': most, 'held': held.get(garden.coin, Decimal(0)), 'start': f'{wanted:f}' if wanted else ''})
    return found


class GardenSelect(forms.Select):
    """Quibloom games, with the numbers that the page tells about the chosen one."""

    def __init__(self, gardens):
        super().__init__(choices=[(str(one['garden'].pk), one['garden'].title) for one in gardens])
        self.gardens = {str(one['garden'].pk): one for one in gardens}

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        one = self.gardens[str(value)]
        option['attrs'].update({
            'data-coin': one['garden'].coin_name, 'data-most': plain(one['most']), 'data-held': plain(one['held']), 'data-start': one['start'],
        })
        return option


class CasinoForm(forms.Form):
    """user pays for the casino. held: what held_coins() found. gardens: from shared_gardens()."""

    title = _text('Name', 'Lucky Tome', help_text='What players see in the arcade.')
    coin_choice = forms.ChoiceField(
        choices=((SHARED, 'The coin of a Quibloom game'), (NEW, 'A new coin'), (EXISTING, 'A coin you have')), widget=forms.RadioSelect,
        error_messages={'required': 'Choose which coin the chips are.', 'invalid_choice': 'Choose which coin the chips are.'},
    )
    garden = forms.CharField(label='Which game', required=False)
    start_from = forms.ChoiceField(
        label='Where the first chips come from', choices=((FUND, 'The reward fund of the game'), (WALLET, 'My wallet')), required=False,
        initial=FUND, widget=forms.RadioSelect,
    )
    start = _amount_field('How much the bank starts with', 'The bank pays what players win. You can add more later.')
    new_name = _text('Name of the coin', 'CHIP', help_text='2 to 13 letters or numbers. It can\'t be changed later.',
                     widget=forms.TextInput(attrs={'autocapitalize': 'characters', 'autocomplete': 'off'}))
    new_supply = _text('How many to make', bank.SUPPLY, help_text='All of them go in the bank. No more can ever be made.',
                       widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'off'}))
    new_units = _units_field()
    coin = forms.CharField(label='Coin', required=False)
    deposit = _amount_field('How much to put in the bank', 'It moves from your wallet to the casino, and pays what players win. '
                                                           'You can take out what is left while the casino is paused.')

    def __init__(self, *args, user, held, gardens, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['new_supply'].help_text = coin_supply.supply_help('All of them go in the bank.')
        self.user, self.held, self.gardens = user, dict(held), {str(one['garden'].pk): one for one in gardens}
        if House.objects.here().filter(title__iexact=self.fields['title'].initial).exists():
            self.fields['title'].initial = ''
        for option in options.OPTIONS:
            self.fields[option.key] = _option_field(option)
        self.fields['coin'].widget = HeldCoins([one for one in held if one[0] != EVR])
        self.fields['garden'].widget = GardenSelect(gardens)
        self.fields['coin_choice'].initial = SHARED if gardens else NEW
        if gardens:
            first = gardens[0]
            self.fields['garden'].initial = str(first['garden'].pk)
            self.fields['start'].initial = first['start']
            self.fields['start_from'].initial = FUND if first['most'] else WALLET
        # What was typed is kept in initial when the node can't be reached. See manage.create.
        typed = self.initial
        self.details = AssetDetailsForm(self.data if self.is_bound else None, initial={
            **self.default_details(typed.get('title'), typed.get('new_name')),
            **{key: typed[f'details-{key}'] for key in AssetDetailsForm.base_fields if f'details-{key}' in typed},
        })
        _point_to_help(self)

    @classmethod
    def names(cls):
        return [*cls.base_fields, *options.BY_KEY, *(f'details-{key}' for key in AssetDetailsForm.base_fields)]

    @staticmethod
    def default_details(title, name):
        """What people read about a new coin when the admin changes nothing. name: of the coin, as typed."""
        name = _title_of(name or 'CHIP')
        return {**bank.default_details(str(title or '').strip() or 'Lucky Tome', name), 'name': name}

    # ---------- Checking ----------

    def is_valid(self):
        return super().is_valid() and not self.details_errors()

    def details_errors(self):
        """Only the details of a new coin matter."""
        return self.details.errors if self.is_bound and self['coin_choice'].value() == NEW else {}

    def coin_details(self):
        """The details for the network. Untouched ones follow the name of the casino and the coin, also without JavaScript."""
        found, data = self.details.metadata(), self.cleaned_data
        before = self.default_details('', '')
        now = self.default_details(data['title'], data['new_name'])
        return {key: now[key] if value == before.get(key) else value for key, value in found.items()}

    def clean_title(self):
        try:
            return bank._read_title(self.cleaned_data['title'])
        except ChainError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean(self):
        data = super().clean()
        self.linked, self.source, self.fund = None, '', Decimal(0)
        read = {SHARED: self._clean_shared, NEW: self._clean_new, EXISTING: self._clean_existing}.get(data.get('coin_choice'))
        units = read(data) if read else None
        self.values = {}
        # Without a usable coin nobody knows its decimal places, so only the numbers are checked.
        for option in options.OPTIONS:
            try:
                self.values[option.key] = options._read_one(option, data.get(option.key), 8 if units is None else units)
            except options.OptionError as exc:
                self.add_error(option.key, _sentence(str(exc).removeprefix(f'{option.label}: ')))
        if len(self.values) == len(options.OPTIONS) and self.values['max_bet'] < self.values['min_bet']:
            self.add_error('max_bet', 'It can\'t be lower than the smallest bet.')
        self.units = units
        if not self.errors:
            self._check_machines()
        return data

    def _clean_shared(self, data):
        one = self.gardens.get(data.get('garden') or '')
        if one is None:
            self.add_error('coin_choice', 'Choose a Quibloom game that is open.')
            return None
        self.linked, self.coin = one['garden'], one['garden'].coin
        self.source = House.FROM_WALLET if data.get('start_from') == WALLET else House.FROM_GARDEN
        most, where = (one['held'], 'your wallet has') if self.source == House.FROM_WALLET else (one['most'], 'can come from the reward fund, which has to pay the pets too')
        try:
            self.fund = parse_amount(data.get('start'), self.coin, 'This')
            if self.fund > most:
                raise ChainError(f'That is too much: {shown_amount(most)} {self.linked.coin_name} {where}.')
        except ChainError as exc:
            self.add_error('start', str(exc))
        return self.linked.units

    def _clean_new(self, data):
        self.source = House.FROM_NEW
        if problem := _cannot_pay(self.held.get(EVR, 0)):
            self.add_error('coin_choice', problem)
        _read_supply(self, data)
        try:
            self.coin, units, self.fund = _read_new_coin(
                bank.require_issuer(), data.get('new_name'), data.get('new_supply') or 1, data.get('new_units') or 0,
            )
            return units
        except ChainError as exc:
            self.add_error('new_name', str(exc).replace('open the game with that coin', 'open the casino with that coin'))

    def _clean_existing(self, data):
        self.source = House.FROM_WALLET
        if data.get('coin') not in self.held or data['coin'] == EVR:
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

    def preview(self):
        """The casino and its first machines as they will be, not saved. Call when the form is valid."""
        house = House(title=self.cleaned_data.get('title', ''), coin=self.coin, coin_name=coin_title(self.coin), units=self.units,
                      options=options.to_json(self.values), bank_sats=to_sats(self.fund), garden=self.linked)
        share = house.bank_sats * int(self.values['machine_share'] * 100) // 10_000
        share -= share % 10 ** (8 - house.units)
        terms = {'min_bet': house.options['min_bet'], 'max_bet': house.options['max_bet'], 'rate': '1'}
        first = [Machine(house=house, title=game.name, game=game.slug, coin=house.coin, coin_name=house.coin_name, units=house.units,
                         pool_sats=share, terms=terms) for game in machines.SLOT_GAMES] if share else []
        house.bank_sats -= share * len(first)
        return house, first

    def _check_machines(self):
        """A machine that can't pay its biggest win would only stand there."""
        part = self.values['machine_share']
        if not part:
            return
        needed = max(self.values['min_bet'] * game.exposure for game in machines.SLOT_GAMES) * 100 / part
        if self.fund < needed:
            place = {SHARED: 'start', NEW: 'new_supply', EXISTING: 'deposit'}[self.cleaned_data['coin_choice']]
            self.add_error(place, (
                f'The slot machines need at least {shown_amount(needed.quantize(Decimal(1).scaleb(-self.units), ROUND_UP))} here, to pay the biggest win of the '
                'smallest bet. Put in more, choose a lower smallest bet, or set the part of the bank for slot machines to 0.'
            ))

    # ---------- For the page ----------

    def coin_label(self):
        """The coin's name as players will read it, as far as it is chosen."""
        chosen = self['coin_choice'].value()
        if chosen == SHARED and self.gardens:
            return self.gardens.get(self['garden'].value() or '', next(iter(self.gardens.values())))['garden'].coin_name
        if chosen == EXISTING:
            return coin_title(self['coin'].value() or next((name for name in self.held if name != EVR), ''))
        return _title_of(self['new_name'].value())

    def groups(self):
        """The options behind a fold each, open where something is wrong."""
        return [
            {'name': name, 'text': text, 'fields': fields, 'is_open': any(field.errors for _option, field in fields)}
            for name, text in GROUP_TEXTS.items()
            for fields in [[(option, self[option.key]) for option in options.OPTIONS if option.group == name]]
        ]

    def carried(self):
        """What was typed, for the hidden fields of the next step."""
        return [(name, self.data[name]) for name in self.names() if self.data.get(name)]

    def create(self):
        """Open the casino. Call when the form is valid."""
        data, is_new = self.cleaned_data, self.source == House.FROM_NEW
        return bank.create_house(
            self.user, title=data['title'], source=self.source, coin='' if is_new else self.coin, garden=self.linked, new_name=data['new_name'],
            new_supply=data['new_supply'], new_units=data['new_units'], deposit=None if is_new else self.fund,
            options={option.key: data[option.key] for option in options.OPTIONS}, details=self.coin_details() if is_new else None,
        )


def described(values, coin_name, is_linked=True):
    """The options as (group, [(label, value)]), for reading."""
    def shown(option):
        value = values[option.key]
        if option.kind == options.YES_NO:
            return 'Yes' if value else 'No'
        if option.key == 'chip_price':
            return f'{shown_amount(value)} {evr_name()}' if value else 'Not sold here'
        if option.kind == options.COIN:
            return f'{shown_amount(value)} {coin_name}'
        return f'{shown_amount(value)}%' if option.kind == options.PERCENT else f'1 in {value:,}'
    return [
        (group, [(option.label, shown(option)) for option in options.OPTIONS if option.group == group])
        for group in GROUP_TEXTS if is_linked or group != options.QUIBS
    ]


# ---------- A slot machine ----------

class PrizeCoins(HeldCoins):
    """Coins to pay with. rates: coin -> what a win of one chip can pay at today's price, where the coin is traded for chips here."""

    def __init__(self, held, rates):
        super().__init__(held)
        self.rates = rates

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        if value in self.rates:
            option['attrs']['data-rate'] = plain(self.rates[value])
        option['attrs']['data-name'] = coin_title(value)
        return option


class MachineForm(forms.Form):
    """held: what held_coins() found, without the chips. rates: as for PrizeCoins."""

    game = forms.ChoiceField(widget=forms.RadioSelect, error_messages={'required': 'Choose a machine.', 'invalid_choice': 'Choose a machine.'})
    title = _text('Name', help_text='What players read on the machine. At most 40 characters.')
    pays = forms.ChoiceField(choices=((CHIPS, 'Chips'), (NEW, 'A new coin'), (OTHER, 'Another coin')), initial=CHIPS, widget=forms.RadioSelect)
    coin = forms.CharField(label='Coin', required=False)
    new_name = _text('Name of the coin', help_text='2 to 13 letters or numbers. It can\'t be changed later.',
                     widget=forms.TextInput(attrs={'autocapitalize': 'characters', 'autocomplete': 'off'}))
    new_supply = _text('How many to make', MACHINE_SUPPLY, help_text='All of them go in the pool of this machine. No more can ever be made.',
                       widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'off'}))
    new_units = _units_field()
    amount = _amount_field('How much goes in the pool', 'All prizes of this machine come out of it.')
    rate = _amount_field('What a win of 1 chip pays')
    follows_price = forms.BooleanField(
        label='Follow the price', required=False, initial=True,
        help_text='The prizes then move with what a chip is worth in the swap pool of this site, a small step a day.',
    )
    min_bet = _amount_field('Smallest bet')
    max_bet = _amount_field('Highest bet', 'It is lower by itself while the pool can\'t pay the biggest win.')

    def __init__(self, *args, house, held, rates, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['new_supply'].help_text = coin_supply.supply_help('All of them go in the pool of this machine.')
        self.evr = dict(held).get(EVR, Decimal(0))
        held = [one for one in held if one[0] != EVR]
        self.house, self.held, self.rates = house, dict(held), rates
        self.fields['game'].choices = [(game.slug, game.name) for game in machines.SLOT_GAMES]
        self.fields['game'].initial = machines.SLOT_GAMES[0].slug
        self.fields['title'].initial = machines.SLOT_GAMES[0].name
        self.fields['title'].widget.attrs['maxlength'] = 40
        self.fields['coin'].widget = PrizeCoins(held, rates)
        self.fields['min_bet'].initial, self.fields['max_bet'].initial = house.options['min_bet'], house.options['max_bet']
        typed = self.initial
        self.details = AssetDetailsForm(self.data if self.is_bound else None, initial={
            **self.default_details(typed.get('title') or machines.SLOT_GAMES[0].name, typed.get('new_name')),
            **{key: typed[f'details-{key}'] for key in AssetDetailsForm.base_fields if f'details-{key}' in typed},
        })
        _point_to_help(self)

    def default_details(self, title, name):
        """What people read about a new coin when the admin changes nothing. name: of the coin, as typed."""
        name = _title_of(name)
        return {**machines.default_details(str(title or '').strip(), self.house.title, name), 'name': name}

    def is_valid(self):
        return super().is_valid() and not self.details_errors()

    def details_errors(self):
        """Only the details of a new coin matter."""
        return self.details.errors if self.is_bound and self['pays'].value() == NEW else {}

    def coin_details(self):
        """The details for the network. Untouched ones follow the names of the machine and the coin, also without JavaScript."""
        data, now = self.cleaned_data, self.default_details(self.cleaned_data['title'], self.cleaned_data['new_name'])
        before = self.default_details(machines.SLOT_GAMES[0].name, '')
        found = {key: now[key] if value == before.get(key) else value for key, value in self.details.metadata().items()}
        # The page suggests no name, so an empty one was not taken out on purpose.
        return {'name': now['name'], **found} if data['new_name'] else found

    def clean(self):
        data = super().clean()
        self.is_new, is_chips = data.get('pays') == NEW, data.get('pays') not in (OTHER, NEW)
        if self.is_new:
            made = self._clean_new(data)
            if made is None:
                return data
            self.coin, units, amount = made
            data['rate'] = data.get('rate') or '1'
        else:
            self.coin = self.house.coin if is_chips else data.get('coin') or ''
            if not is_chips and self.coin not in self.held:
                self.add_error('coin', 'Choose a coin from your wallet.')
                return data
            units = self.house.units if is_chips else coin_units(self.coin)
        self.name = self.house.coin_name if is_chips else coin_title(self.coin)
        self.follows = not is_chips and bool(data.get('follows_price')) and self.coin in self.rates
        if not is_chips and not data.get('rate') and self.coin in self.rates:
            data['rate'] = plain(self.rates[self.coin])
        if not data.get('title'):
            self.add_error('title', 'Give the machine a name.')
        elif len(data['title']) > 40:
            self.add_error('title', 'Use at most 40 characters.')
        if not self.is_new:
            amount = self._amount(data, 'amount', self.coin)
        self._amount(data, 'min_bet', self.house.coin)
        self._amount(data, 'max_bet', self.house.coin)
        if {'min_bet', 'max_bet'} & set(self.errors):
            return data
        try:
            terms = machines.read_terms(self.house, self.coin, data['min_bet'], data['max_bet'], data.get('rate') or '')
        except ChainError as exc:
            self.add_error('max_bet' if 'highest bet' in str(exc) else 'rate', str(exc))
            return data
        if amount is None:
            return data
        self.machine = Machine(
            house=self.house, title=data.get('title', ''), game=data.get('game') or machines.SLOT_GAMES[0].slug, coin=self.coin, coin_name=self.name,
            units=units, pool_sats=to_sats(amount), target_sats=to_sats(amount), terms=terms,
            follows_price=self.follows,
        )
        if not self.is_new:
            free = coins(max(self.house.bank_sats - play.at_risk(self.house), 0)) if is_chips else self.held[self.coin]
            if amount > free:
                self.add_error('amount', f'{"The bank" if is_chips else "Your wallet"} has {shown_amount(free)} {self.name} for this.')
                return data
        try:
            machines._check_enough(self.machine)
        except ChainError as exc:
            self.add_error('new_supply' if self.is_new else 'amount', str(exc))
        return data

    def _clean_new(self, data):
        """The full name, decimal places and supply of the new coin, or None when something is wrong."""
        if problem := _cannot_pay(self.evr):
            self.add_error('pays', problem)
        if not _read_supply(self, data):
            return None
        try:
            return machines.read_new_coin(bank.require_issuer(), data.get('new_name'), data['new_supply'], data.get('new_units') or 0)
        except ChainError as exc:
            self.add_error('new_name', str(exc))
            return None

    def _amount(self, data, name, coin):
        try:
            return parse_amount(data.get(name), coin, 'This')
        except ChainError as exc:
            self.add_error(name, str(exc))
            return None

    def games(self):
        """The kinds of machine, for the page."""
        chosen = self['game'].value()
        return [(game, game.slug == chosen) for game in machines.SLOT_GAMES]

    def carried(self):
        names = [*self.fields, *(f'details-{key}' for key in AssetDetailsForm.base_fields)]
        return [(name, self.data[name]) for name in names if self.data.get(name)]

    def create(self, user):
        data = self.cleaned_data
        if self.is_new:
            pool = {'new_coin': {'name': data['new_name'], 'supply': data['new_supply'], 'units': data['new_units'], 'details': self.coin_details()}}
        else:
            pool = {'coin': self.coin, 'amount': coins(self.machine.pool_sats)}
        return machines.open_machine(
            user, self.house, title=data['title'], game=data['game'], **pool,
            min_bet=data['min_bet'], max_bet=data['max_bet'], rate=self.machine.terms['rate'], follows_price=self.follows,
        )
