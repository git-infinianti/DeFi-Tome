"""An admin changes the rules of a game that is open, the way a central bank changes its rates.

A change takes effect for everything earned after it. What was earned before keeps the rules it was earned under: those
rewards are marked with the fingerprint of their rules, the rules themselves are kept in Garden.past_rules, and a proof
carries every set of rules that its rewards need (proof.py). Before anything changes, each changed option is a line of the
money record (Chain/ledger.py), with its value before and after and why, and the statement of it is on IPFS.
"""
from django.db import transaction

from Chain import ledger
from Chain.chain import EVR, ChainError

from . import options, proof
from .models import Garden, ProofEntry

# Keys that aren't options but are kept next to them.
NOT_OPTIONS = {options.UPKEEP_IN}


def changeable(garden):
    """The options that an admin can change in this game, in the order of the form."""
    return [
        option for option in options.OPTIONS
        if not option.fixed and not (garden.coin == EVR and option.key.startswith(('upkeep_coin_', 'interest_coin_')))
    ]


def change_rules(garden, typed, reason=''):
    """Change the options named in typed (key -> what was typed). Returns {key: (before, after)} of what changed.

    Raises ChainError, and changes nothing, when a value is wrong, when the new rules don't fit together, or when the
    change could not be made public.
    """
    if garden.status not in (Garden.STATUS_OPEN, Garden.STATUS_PAUSED):
        raise ChainError('Only the rules of a game that is open or paused can change.')
    allowed = {option.key: option for option in changeable(garden)}
    current = options.from_json(garden.options)
    changed = {}
    for key, text in typed.items():
        option = allowed.get(key)
        if option is None:
            raise ChainError('That rule can\'t be changed.')
        try:
            value = options._read_one(option, text, garden.units)
        except options.OptionError as exc:
            raise ChainError(str(exc)) from exc
        if value != current[key]:
            changed[key] = value
    if not changed:
        raise ChainError('Nothing changed: each rule already has that value.')
    values = _checked({**current, **changed}, garden)
    stored = options.to_json(values)
    new_hash = proof.rules_hash(stored, garden.coin)
    before = options.to_json(current)
    statements = [
        ledger.prepare(
            ledger.RULE, coin=garden.coin, place=f'quibloom:{garden.pk}', by=ledger.ADMIN, reason=reason, required=True,
            what=f'{options.BY_KEY[key].label} in {garden.title}', rule=key, before=before[key], after=stored[key],
            facts={'game': garden.title, 'rules_before': garden.rules_hash, 'rules_after': new_hash},
        )
        for key in changed
    ]
    with transaction.atomic():
        locked = Garden.objects.select_for_update().get(pk=garden.pk)
        if locked.rules_hash != garden.rules_hash:
            raise ChainError('Someone changed the rules of this game just now. Look at them again.')
        _mark_open_rewards(locked)
        locked.past_rules = {**locked.past_rules, locked.rules_hash: locked.options}
        locked.options, locked.rules_hash = stored, new_hash
        locked.save(update_fields=['options', 'rules_hash', 'past_rules'])
        for statement in statements:
            statement.write()
    garden.refresh_from_db()
    garden.__dict__.pop('rules', None)
    return {key: (before[key], stored[key]) for key in changed}


def _checked(values, garden):
    """The same checks as when a game is opened. Returns the values to store."""
    typed = options.to_json({key: value for key, value in values.items() if key not in NOT_OPTIONS})
    try:
        checked = options.read(typed, garden.units)
    except options.OptionError as exc:
        raise ChainError(str(exc)) from exc
    checked[options.UPKEEP_IN] = values[options.UPKEEP_IN]
    return options.for_evr(checked) if garden.coin == EVR else checked


def _mark_open_rewards(garden):
    """Rewards that are not collected yet keep the rules they were earned under. A marked one keeps its mark."""
    for entry in ProofEntry.objects.filter(keeper__garden=garden, payout=None).order_by('id'):
        if proof.RULES not in entry.data:
            entry.data = {**entry.data, proof.RULES: garden.rules_hash}
            entry.save(update_fields=['data'])


def history(garden):
    """The money record's lines about the rules of this game, newest first."""
    from Chain.models import LedgerEntry
    return LedgerEntry.objects.filter(
        network_mode=garden.network_mode, kind=ledger.RULE, place=f'quibloom:{garden.pk}',
    ).order_by('-number')
