import uuid

from django import forms

from Wallet.asset_display import short_name

from .models import Announcement
from .services import announcing_asset


class AnnouncementForm(forms.Form):
    post_id = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)
    asset = forms.ChoiceField(label='Who is speaking?', widget=forms.Select(attrs={'data-picks': True}))
    title = forms.CharField(label='Title', max_length=Announcement.TITLE_LENGTH)
    message = forms.CharField(
        label='Message',
        max_length=Announcement.BODY_LENGTH,
        widget=forms.Textarea(attrs={'rows': 7}),
    )
    link = forms.URLField(
        label='Link (optional)',
        max_length=500,
        required=False,
        assume_scheme='https',
        help_text='A page with more details. It must start with https://.',
    )
    understood = forms.BooleanField(
        label='I understand that anyone can read this, and that it can never be edited or deleted.',
    )

    def __init__(self, *args, assets, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['asset'].choices = [
            (name, f'{short_name(announcing_asset(name))}, with the news channel {name.partition("~")[2]}' if '~' in name else short_name(name))
            for name in assets
        ]

    def clean_link(self):
        link = self.cleaned_data['link']
        if link and not link.lower().startswith('https://'):
            raise forms.ValidationError('The link must start with https://.')
        return link
