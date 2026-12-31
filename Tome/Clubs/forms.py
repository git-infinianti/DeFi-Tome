from decimal import Decimal

from django import forms

from .models import Club


class ClubForm(forms.ModelForm):
    """What a club's page says, and how people join."""

    price = forms.DecimalField(
        label='Price to join, in EVR', min_value=0, max_value=1_000_000, max_digits=16, decimal_places=8, required=False,
        help_text='0 means free. It only counts when anyone can join right away.',
    )

    class Meta:
        model = Club
        fields = ('title', 'about', 'joining', 'price')
        labels = {'title': 'Name of the club', 'about': 'What is it about?', 'joining': 'How do people join?'}
        widgets = {'about': forms.Textarea(attrs={'rows': 4})}

    def clean_price(self):
        return self.cleaned_data['price'] or Decimal(0)
