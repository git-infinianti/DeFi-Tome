from django import forms
from django.core.validators import MaxValueValidator, MinValueValidator

from Wallet.asset_display import short_name

# The most one purchase can cost, a tenth of a bitcoin. Other EvrLight apps refuse more as well.
MAX_SATS = 10_000_000
MAX_FILE_BYTES = 20_000


class QuantityForm(forms.Form):
    """How many to buy, within what the seller allows."""

    quantity = forms.IntegerField(label='How many')

    def __init__(self, *args, smallest, largest, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields['quantity']
        field.initial = smallest
        field.validators += [
            MinValueValidator(smallest, f'Choose at least {smallest:,}.'),
            MaxValueValidator(largest, f'Choose at most {largest:,}.'),
        ]
        field.widget.attrs.update({'min': smallest, 'max': largest, 'step': 1, 'inputmode': 'numeric'})


class SendBitcoinForm(forms.Form):
    """How much bitcoin to send, and where to. form_id makes one form good for one payment.

    fee_rate is the one that the page showed.
    """

    address = forms.CharField(
        label='To which bitcoin address?', max_length=100,
        widget=forms.TextInput(attrs={'autocomplete': 'off', 'spellcheck': 'false'}),
    )
    sats = forms.IntegerField(
        label='How many sats?', required=False, min_value=1, max_value=21_000_000 * 100_000_000,
        widget=forms.NumberInput(attrs={'inputmode': 'numeric', 'placeholder': '10000'}),
    )
    everything = forms.BooleanField(label='Send everything', required=False)
    form_id = forms.CharField(max_length=40, widget=forms.HiddenInput)
    fee_rate = forms.IntegerField(min_value=1, max_value=10_000, widget=forms.HiddenInput)

    def __init__(self, *args, to_node=False, **kwargs):
        super().__init__(*args, **kwargs)
        if to_node:
            del self.fields['address']

    def clean(self):
        data = super().clean()
        if data.get('everything'):
            data['sats'] = None
        elif not data.get('sats') and 'sats' not in self.errors:
            self.add_error('sats', 'Enter how many sats to send, or choose to send everything.')
        return data


class SellForm(forms.Form):
    asset = forms.ChoiceField(label='What do you want to sell?')
    price_sats = forms.IntegerField(
        label='Price for each one, in sats', min_value=1, max_value=MAX_SATS,
        help_text='A sat is a tiny part of a bitcoin. 100,000,000 sats make one bitcoin.',
        widget=forms.NumberInput(attrs={'inputmode': 'numeric', 'placeholder': '1000'}),
    )
    total = forms.IntegerField(
        label='How many do you put up for sale?', min_value=1, initial=1,
        help_text='They move from your wallet to the site until they are sold or you take the offer down.',
        widget=forms.NumberInput(attrs={'inputmode': 'numeric'}),
    )
    min_quantity = forms.IntegerField(
        label='Smallest number per sale', min_value=1, initial=1,
        widget=forms.NumberInput(attrs={'inputmode': 'numeric'}),
    )
    max_quantity = forms.IntegerField(
        label='Largest number per sale', min_value=1, initial=1,
        widget=forms.NumberInput(attrs={'inputmode': 'numeric'}),
    )
    note = forms.CharField(
        label='A short note for buyers (optional)', required=False, max_length=280,
        help_text='Everyone can read this, so leave out private details.',
        widget=forms.Textarea(attrs={'rows': 2}),
    )
    is_shared = forms.BooleanField(label='Also offer it outside this site', required=False, initial=True)

    def __init__(self, *args, held, can_share, **kwargs):
        super().__init__(*args, **kwargs)
        self.held = held
        self.fields['asset'].choices = [(name, f'{short_name(name)}, you have {count:,}') for name, count in held.items()]
        if not can_share:
            del self.fields['is_shared']

    def clean(self):
        data = super().clean()
        asset, price = data.get('asset'), data.get('price_sats')
        total, smallest, largest = data.get('total'), data.get('min_quantity'), data.get('max_quantity')
        if smallest and largest and smallest > largest:
            self.add_error('max_quantity', 'This must be at least the smallest number.')
        elif total and largest and largest > total:
            self.add_error('max_quantity', 'This can be at most the number you put up for sale.')
        if asset and total and total > self.held[asset]:
            self.add_error('total', f'You have {self.held[asset]:,} of these.')
        if price and smallest and price * smallest > MAX_SATS:
            self.add_error('price_sats', f'One sale can cost at most {MAX_SATS:,} sats.')
        if asset and '/' in asset:
            data['is_shared'] = False  # other apps can't show such a name
        return data


class NodeForm(forms.Form):
    url = forms.CharField(
        label='Web address of your node', max_length=255,
        help_text="The address of LND's REST service. It must be reachable from the internet.",
        widget=forms.URLInput(attrs={'placeholder': 'https://node.example.com:8080', 'autocomplete': 'off'}),
    )
    macaroon = forms.CharField(
        label='Invoice macaroon, in hex', required=False, max_length=8000,
        help_text='The access key that lets this site make payment requests on your node.',
        widget=forms.Textarea(attrs={'rows': 3, 'autocomplete': 'off', 'spellcheck': 'false'}),
    )
    macaroon_file = forms.FileField(label='Or choose the macaroon file', required=False)
    certificate = forms.CharField(
        label='Certificate (optional)', required=False, max_length=MAX_FILE_BYTES,
        help_text='The text of tls.cert. Leave this out if your node has a certificate browsers trust.',
        widget=forms.Textarea(attrs={'rows': 3, 'autocomplete': 'off', 'spellcheck': 'false',
                                     'placeholder': '-----BEGIN CERTIFICATE-----'}),
    )
    certificate_file = forms.FileField(label='Or choose the tls.cert file', required=False)

    def clean_url(self):
        url = self.cleaned_data['url'].strip().rstrip('/')
        if not url.lower().startswith('https://'):
            raise forms.ValidationError('The address must start with https://')
        return url

    def _file(self, name):
        upload = self.cleaned_data.get(name)
        if not upload:
            return b''
        if upload.size > MAX_FILE_BYTES:
            self.add_error(name, 'This file is too large to be the right one.')
            return b''
        return upload.read()

    def clean(self):
        data = super().clean()
        raw = self._file('macaroon_file')
        # lncli saves a macaroon as bytes, or as hex when asked to print it.
        macaroon = raw.hex() if raw else ''.join((data.get('macaroon') or '').split())
        try:
            as_text = raw.decode('ascii').strip()
            bytes.fromhex(as_text)
            macaroon = as_text or macaroon
        except ValueError:
            pass
        try:
            if not bytes.fromhex(macaroon) and not self.errors:
                self.add_error('macaroon', 'Paste the macaroon, or choose its file.')
        except ValueError:
            self.add_error('macaroon', 'A macaroon in hex only has the digits 0 to 9 and the letters a to f.')
        data['macaroon'] = macaroon

        certificate = data.get('certificate') or ''
        raw = self._file('certificate_file')
        if raw:
            certificate = raw.decode('utf-8', 'replace')
        certificate = certificate.strip()
        if certificate and 'BEGIN CERTIFICATE' not in certificate:
            self.add_error('certificate', 'This is not a certificate. It starts with -----BEGIN CERTIFICATE-----')
        data['certificate'] = certificate
        return data
