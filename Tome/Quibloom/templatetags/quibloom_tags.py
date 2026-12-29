from django import template

from Quibloom.models import Garden


register = template.Library()


@register.inclusion_tag('quibloom/_lobby.html')
def quibloom_lobby(can_manage=False):
    """The open pet games, for the casino lobby."""
    return {'games': Garden.objects.filter(status=Garden.STATUS_OPEN), 'can_manage': can_manage}


@register.filter
def widget_error(field):
    """A form field as HTML that points to its error, for people who can't see that it is red."""
    if not field.errors:
        return field
    described = ' '.join(filter(None, (field.field.widget.attrs.get('aria-describedby'), f'{field.id_for_label}_error')))
    return field.as_widget(attrs={'aria-invalid': 'true', 'aria-describedby': described})
