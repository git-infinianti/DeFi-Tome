"""The form for the details (metadata) attached to a new asset."""

from django import forms

from Media.asset_metadata import PLAIN_TEXT_MIME, SPEC_FIELDS, read_asset_metadata


class AssetDetailsForm(forms.Form):
    """Every field of the Evrmore metadata specification except ``symbol``, which is the asset name.

    See ``.github/docs/ASSET_METADATA_SPEC.md``. All fields are optional.
    """

    name = forms.CharField(max_length=200, help_text='The name people will see, such as Lemonade Gift.')
    type = forms.CharField(max_length=100, help_text='What one unit is: Tokens, Points, Shares, Tickets.')
    description = forms.CharField(
        max_length=20_000,
        widget=forms.Textarea(attrs={'rows': 4}),
        help_text='What this item is, or what its owner gets.',
    )
    image_url = forms.CharField(
        max_length=2_000,
        help_text='Filled in when you upload an image. You can also paste a web address.',
    )
    issuer = forms.CharField(max_length=200, help_text='The person or company behind it.')
    website_url = forms.CharField(max_length=2_000, widget=forms.TextInput(attrs={'placeholder': 'https://'}))
    keywords = forms.CharField(max_length=1_000, help_text='Search words, separated by commas.')
    icon = forms.CharField(
        max_length=100_000,
        help_text='A 32x32 PNG in base64. Made for you when you upload an image.',
    )
    description_mime = forms.ChoiceField(
        choices=((PLAIN_TEXT_MIME, 'Plain text'), ('text/x-markdown; charset=UTF-8', 'Markdown')),
    )
    domain = forms.CharField(max_length=253, help_text='The project\'s own domain, such as example.com.')
    restricted = forms.CharField(
        max_length=200,
        help_text='A note about sale restrictions, such as rule144. It does not enforce anything.',
    )

    contact_name = forms.CharField(max_length=200)
    contact_email = forms.CharField(max_length=254)
    contact_phone = forms.CharField(max_length=100)
    contact_address = forms.CharField(max_length=1_000, widget=forms.Textarea(attrs={'rows': 3}))

    contract_url = forms.CharField(max_length=2_000, help_text='Web address of an agreement or terms.')
    contract_hash = forms.CharField(
        max_length=64,
        help_text='SHA256 of that document, 64 characters. It shows if the document was changed later.',
    )
    contract_address = forms.CharField(max_length=36, help_text='The Evrmore address that signed the hash.')
    contract_signature = forms.CharField(max_length=500)

    forsale = forms.BooleanField(help_text='Offers control of the whole asset, not single units.')
    forsale_price = forms.CharField(max_length=100, help_text='A number and a currency, such as 5000 EVR.')

    SECTIONS = (
        ('', ('image_url', 'name', 'description')),
        ('Maker, website and search words', ('type', 'issuer', 'website_url', 'keywords')),
        ('Icon, text format and domain', ('icon', 'description_mime', 'domain', 'restricted')),
        ('Contact details', ('contact_name', 'contact_email', 'contact_phone', 'contact_address')),
        ('Contract document', ('contract_url', 'contract_hash', 'contract_address', 'contract_signature')),
        ('Selling ownership of the asset', ('forsale', 'forsale_price')),
    )

    def __init__(self, *args, **kwargs):
        # The prefix keeps "name" and "type" apart from the fields of the asset itself.
        super().__init__(*args, prefix='details', label_suffix='', **kwargs)
        for key, field in self.fields.items():
            field.required = False
            field.label = SPEC_FIELDS[key]

    def clean_contact_address(self):
        # The spec separates address lines with a pipe.
        lines = self.cleaned_data['contact_address'].splitlines()
        return '|'.join(line.strip() for line in lines if line.strip())

    def clean(self):
        for key, value in list(self.cleaned_data.items()):
            for problem in read_asset_metadata({key: value}).problems:
                self.add_error(key, f'This {problem.removeprefix(key).strip()}')
        return self.cleaned_data

    def sections(self):
        """Group the fields for the template. A section holding a mistake or a value starts open."""
        return [
            {
                'title': title,
                'fields': fields,
                'open': any(
                    field.errors or (field.name != 'description_mime' and field.value()) for field in fields
                ),
            }
            for title, keys in self.SECTIONS
            for fields in [[self[key] for key in keys]]
        ]

    def metadata(self):
        """Return the fields that were filled in, or ``{}``. Call it after ``is_valid()``."""
        values = {key: value for key, value in self.cleaned_data.items() if value}
        if 'description' not in values:
            values.pop('description_mime', None)
        return values
