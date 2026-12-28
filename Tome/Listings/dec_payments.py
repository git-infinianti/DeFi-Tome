"""EVR payments for the dealer game."""

from Wallet.rpc import (
    DUST_THRESHOLD_SATS,
    InsufficientSpendableBalance,
    _build_input_entry,
    _estimate_signed_tx_size_bytes,
    _evr_output_value,
    _get_address_utxos,
    _is_evr_utxo,
    _mempool_spent_outpoints,
    _own_unconfirmed_utxos,
    _resolve_fee_satoshis,
    _satoshis_to_evr,
    _to_satoshis,
    create_raw_evr_transaction,
    create_raw_transaction,
)


def build_evr_payment(from_address, outputs):
    """Build an unsigned payment. outputs maps each address to an EVR amount.

    A player who holds one coin has only unconfirmed change left right after a bet,
    so a second bet in the same hand may spend that change. Only the player's own
    change is used, never someone else's unconfirmed payment.
    """
    (to_address, amount), *rest = outputs.items()
    try:
        return create_raw_evr_transaction(
            from_address=from_address,
            to_address=to_address,
            amount_evr=amount,
            extra_coin_outputs={address: format(value, 'f') for address, value in rest},
        )
    except InsufficientSpendableBalance:
        change = [utxo for utxo in _own_unconfirmed_utxos(from_address) if _is_evr_utxo(utxo)]
        if not change:
            raise
        return _build_from_own_change(from_address, outputs, change)


def _outpoint(utxo):
    entry = _build_input_entry(utxo)
    return str(entry['txid']), entry['vout']


def _build_from_own_change(from_address, outputs, change):
    spent = _mempool_spent_outpoints()
    coins = {
        _outpoint(utxo): utxo
        for utxo in [*_get_address_utxos(from_address), *change]
        if _is_evr_utxo(utxo) and int(utxo.get('satoshis', 0)) > 0 and _outpoint(utxo) not in spent
    }
    waiting = sorted(coins.values(), key=lambda utxo: int(utxo['satoshis']))
    needed = sum(_to_satoshis(amount) for amount in outputs.values())
    selected, total = [], 0
    fee = _resolve_fee_satoshis(None, 1, len(outputs) + 1)
    while True:
        while total < needed + fee:
            if not waiting:
                raise InsufficientSpendableBalance(
                    f'Insufficient spendable EVR balance. Needed: {_satoshis_to_evr(needed + fee)}, '
                    f'available: {_satoshis_to_evr(total)}.'
                )
            selected.append(waiting.pop())
            total += int(selected[-1]['satoshis'])

        tx_outputs = {address: _evr_output_value(amount) for address, amount in outputs.items()}
        left_over = total - needed - fee
        if left_over >= DUST_THRESHOLD_SATS:
            tx_outputs[from_address] = _evr_output_value(_satoshis_to_evr(left_over))
        raw_tx = create_raw_transaction([_build_input_entry(utxo) for utxo in selected], tx_outputs)
        required_fee = _resolve_fee_satoshis(
            None, len(selected), len(tx_outputs),
            tx_size_bytes=_estimate_signed_tx_size_bytes(raw_tx, len(selected)),
        )
        if required_fee <= fee:
            return {'raw_tx': raw_tx}
        fee = required_fee
