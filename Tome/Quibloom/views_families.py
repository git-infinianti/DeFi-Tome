"""Pages for quib families (a step-by-step wizard: parents, then price and chances, then the word) and for retirement."""
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache

from Chain.chain import EVR, ChainError
from Chain.page import announce, chain_view
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import draw, families, retirement, rules
from .models import Quib
from .network import evr_name
from .views import _game, _levels, _open_actions, _shown, _try

STEPS = (('parents', 'Choose the parents'), ('price', 'See the price and the chances'), ('word', 'Add your word and pay'))


def _chosen(request):
    source = request.POST if request.method == 'POST' else request.GET
    return source.get('first', ''), source.get('second', '')


def _is_paying(request):
    return request.POST.get('step') == 'word' and bool(request.POST.get('agree'))


def _egg_summary(request):
    """One line for the password prompt: which two quibs have an egg, and what it costs."""
    garden, (first, second) = _game(request.resolver_match.kwargs['garden_id']), _chosen(request)
    parents = Quib.objects.filter(pk__in=[value for value in (first, second) if value.isdecimal()], status=Quib.STATUS_OUT)
    if len(parents) != 2:
        return ''
    asked = families.price(garden, tuple(parents))
    in_coin = '' if garden.coin == EVR else f' and {shown_amount(asked["coin"])} {garden.coin_name}'
    return (
        f'An egg of {parents[0].asset} and {parents[1].asset} in {garden.title}: {shown_amount(asked["evr"])} {evr_name()}'
        f'{in_coin}, 5 {evr_name()} that the network destroys, and a small network fee.'
    )


@login_required
@never_cache
@password_required('pay for an egg of two quibs', recent_ok=True, when=_is_paying, summarize=_egg_summary)
@chain_view
def family(request, garden_id):
    """The wizard for an egg of two quibs. Nothing is paid before the last step."""
    garden = _game(garden_id)
    if not families.is_open(garden):
        return render(request, 'quibloom/family.html', {'garden': garden, 'closed': True, 'steps': STEPS})
    first, second = _chosen(request)
    step = (request.POST if request.method == 'POST' else request.GET).get('step', 'parents')
    word = request.POST.get('word', '')
    has_forgotten = request.method == 'POST' and step == 'word' and not request.POST.get('agree')
    if _is_paying(request):
        egg = _try(request, families.have_egg, garden, request.user, first, second, word)
        if egg:
            announce(request, egg.moves.filter(kind='make').last().action, 'Your egg is on its way. Hatch it to see who is inside.')
            return redirect('quibloom', garden.pk)
        step = 'price'
    context = {'garden': garden, 'steps': STEPS, 'step': step, 'first': first, 'second': second, 'word': word,
               'has_forgotten': has_forgotten, 'rules': garden.rules, 'open_actions': _open_actions(request.user)}
    if step in ('price', 'word'):
        offered = _try(request, families.offer, garden, request.user, first, second)
        if offered is None:
            step = context['step'] = 'parents'
        else:
            parents, egg = offered
            problem, asked = '', None
            try:
                asked = families.cost(garden, request.user, parents)
            except ChainError as exc:
                problem = str(exc)
            chances = draw.family_chances(draw.chances(garden.rules), [parent.rarity for parent in parents])
            context.update(
                parents=[_shown(parent) for parent in parents], egg=egg, cost=asked, problem=problem,
                levels=[{**level, 'chance': chances[level['level']], 'before': level['chance']} for level in _levels(garden)],
                word=egg.word or word,
            )
    if step == 'parents':
        try:
            listed = families.wallet_parents(garden, request.user)
        except ChainError as exc:
            listed, context['problem'] = [], str(exc)
        context['candidates'] = [{
            **_shown(quib), 'why': why, 'eggs': len(families.eggs_of(quib)),
        } for quib, why in listed]
        context['ready'] = sum(not row['why'] for row in context['candidates'])
    context['step_number'] = [key for key, _label in STEPS].index(context['step'])
    return render(request, 'quibloom/family.html', context)


def _retire_summary(request):
    quib = Quib.objects.filter(pk=request.resolver_match.kwargs['quib_id']).first()
    if quib is None:
        return ''
    if request.POST.get('how') == retirement.KEEPSAKE:
        return f'{quib.asset} retires as a keepsake. It stays in your wallet and earns nothing from now on.'
    return f'{quib.asset} is burned for good, for a small reward in {quib.garden.coin_name}.'


@login_required
@never_cache
@password_required('retire your quib', recent_ok=True, when=lambda request: bool(request.POST.get('agree')), summarize=_retire_summary)
@chain_view
def retire(request, quib_id):
    """What retiring a quib means, and then doing it."""
    quib = get_object_or_404(Quib.objects.select_related('garden'), pk=quib_id)
    garden = quib.garden
    how = request.POST.get('how', '')
    has_forgotten = request.method == 'POST' and not request.POST.get('agree')
    if request.method == 'POST' and not has_forgotten:
        action = _try(request, retirement.retire, request.user, quib, how)
        if action:
            announce(request, action, 'Your quib retired as a keepsake.' if how == retirement.KEEPSAKE else 'Your quib retired and is being burned.')
            return redirect('quibloom_quib', quib.pk)
    try:
        said = retirement.quote(garden, request.user, quib)
    except ChainError as exc:
        said = {'problem': str(exc), 'reward': 0, 'from': retirement.can_retire_from(quib), 'age_days': None, 'fee': None}
    return render(request, 'quibloom/retire.html', {
        **_shown(quib), 'garden': garden, 'said': said, 'how': how, 'has_forgotten': has_forgotten,
        'keepsake': retirement.KEEPSAKE, 'burn': retirement.BURN, 'rarity_names': rules.RARITIES,
        'children': list(quib.children()), 'open_actions': _open_actions(request.user),
    })


def family_tree(quib):
    """For the page of a quib: its parents, its eggs, and how it retired. Also what the passport can show."""
    return {
        'parents': [_shown(parent) for parent in quib.parents],
        'children': [_shown(child) for child in quib.children()],
        'retired_how': retirement.HOW.get((quib.retired or {}).get('how'), ''),
        'can_retire_from': retirement.can_retire_from(quib) if quib.status == Quib.STATUS_OUT else None,
    }

