from django import template

from Quibloom.models import Garden
from Quibloom.network import evr_name


register = template.Library()


@register.inclusion_tag('quibloom/_lobby.html')
def quibloom_lobby(can_manage=False):
    """The open pet games, for the arcade lobby."""
    return {'games': Garden.objects.here().filter(status=Garden.STATUS_OPEN), 'can_manage': can_manage}


@register.simple_tag
def open_pet_games():
    """Whether there is a pet game to play."""
    return Garden.objects.here().filter(status=Garden.STATUS_OPEN).exists()


@register.simple_tag
def evr():
    """What EVR is called on the network in use: test EVR has no value."""
    return evr_name()


@register.filter
def widget_error(field):
    """A form field as HTML that points to its error, for people who can't see that it is red."""
    if not field.errors:
        return field
    described = ' '.join(filter(None, (field.field.widget.attrs.get('aria-describedby'), f'{field.id_for_label}_error')))
    return field.as_widget(attrs={'aria-invalid': 'true', 'aria-describedby': described})
