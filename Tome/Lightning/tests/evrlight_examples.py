"""Fixed examples: real events from a public relay, and output of the original EvrLight buyer page."""

# Captured from a public relay on 2026-11-29 (public data).
REAL_OFFER = {
    'id': '32ec9a810891ea715b661b85f7d52e3a8b7775394f2d1b38ac6bbccfc0d10d9f',
    'pubkey': 'eb36d560d13eaaefd947d64131078a1aecd21b7c66eb62d8184ce27ff5b892ae',
    'created_at': 1795914332,
    'kind': 10042,
    'tags': [],
    'content': (
        '{"offer_id":"a0d0c9c6335e80e06e1679caf830e776cf126e2a22c81c1f12a9cd29b4bd8cc3","pubkey":"02f3f2'
        '630bd4ddd5a7c75704b5df5c09bdd8489d4979855e130a88b40ecf1bd8e0","seller_pubkey":"992063b3a4525497'
        '9c6a20aa62c7ba78ca5c9aeb1ed0fe2aa31b481324e9ee8d","asset_name":"SWAPASSET","asset_min_amount":1'
        '5,"asset_max_amount":40,"fee_type":"percentage","fee":2,"rate_asset_per_btc":20000000,"evr_bund'
        'le_amount":2,"rate_evr_per_btc":100000000,"network":"testnet","buyer_protocol_version":3}'
    ),
    'sig': (
        'a4bcb9db26608b5126191a6c24ee9d657d4a272d33286226a36bc496cd11b1ad06233ea29a64e01a2fe7a6e1c45bda5'
        'bdc762444e8b4c1259aa585b0f7a479ad'
    ),
}
REAL_STATUS = {
    'id': 'be567e537dc54a6418ea5ded2097635252bd28cc8638b529deda548bdb593132',
    'pubkey': 'eb36d560d13eaaefd947d64131078a1aecd21b7c66eb62d8184ce27ff5b892ae',
    'created_at': 1795575740,
    'kind': 30042,
    'tags': [
        ['d', 'c94c1374bef533159e89eb396c0860193361538cbcb070fbbe5ea519d6abd9b7'],
        ['e', '311c7bf5e5272481dbf9591fd05e068094abbdfb92de5e03ef88af82760b7f7b'],
        ['p', '5ef81f4af05cdf4378cab4169d3fe5f5f4d7b2948d164b2852277b1be0327431'],
    ],
    'content': (
        '{"status":"purchase_delivered","offer_created_at":1795575235,"seller_pubkey":"992063b3a45254979'
        'c6a20aa62c7ba78ca5c9aeb1ed0fe2aa31b481324e9ee8d","asset_name":"SWAPASSET","rate_evr_per_btc":10'
        '0000000,"amount":2,"seller_address":"n2ju2aHfpe3XLrzaUicVs4sqzanVK1vzrc","buyer_address":"n3xAu'
        'gfcdJeEfR7MDkgZsQqZ6exVwLNUXj","asset_amount":26,"rate_asset_per_btc":20000000}'
    ),
    'sig': (
        '636fe14a4e4e6ad46d037d08b2b2d834500b68f2afd5566e854ce839dfd4a285cbca4c914bcf0da934bb55d151411b4'
        '6799dc692fb1236488a8c72c784a81068'
    ),
}

# Made by the original buyer page, run under Node.
PAGE_READER_KEY = '70c22459c11d8d0d28e3670c5129e70c35396bed65b660dec75f5cd65f3b72ac'
PAGE_WRITER = '4d44b6b44b19373fb32e162dbbe0976f96764dfa9d6a900afb2a383a7278263d'
PAGE_TEXT = '{"error":"no\\n"}'
PAGE_PAYLOAD = (
    'Ahu5ff6+1BFsjuU/+RCwQGE7RKTaPnDKGdSAznuGBCH7E6v2aTcmW8lUAT4Oz322BI/Ce+m98LlDH4LEi9ffsyEpPPJFH1o'
    'ZWKuiiXP/93TQJr7tyuF5hfoKljBgYyabHVh8'
)
PAGE_LONG_TEXT = 'é' * 200
PAGE_LONG_PAYLOAD = (
    'AqTWQHGzVRaU0ZanSOAmrxUzBt8kbE649mNDWerjg6m9JrTQkP26ZWoQ/K2YWLsk352M5d6xnQrkKSF/R6WIgYM/HWKToRj'
    'yGhqDJwjgRGiWOppwQMr2023i1xHJn9Gm8Ad4l+A679B8/voAakQ0P0bwtyFl2f5oMmZ+10EJ3QRt0dSbM5OYJww9zvzGq8'
    'EMe1TLG37sSnHl6/dkvtwmoocFopXx7rJ+KX7h899yzVTKWgETHD8COwiexo6gkAmBfPKrN3oORbJ6h+vitxf1mzTet0Krx'
    '6ZwM67zFK+/4vfB1QYBGlOm2ctl4BqZ8xObghEIpGUvIac/MHwU32t72XvDE1DM13QD1NdFpC+basBebUgICh11ckL+BZOQ'
    '4s1COLXbIyU8jR9jjvFuamWQjzEknA7SsqnAZmqWFQIHA1VsrZuTAxyXdzL4mp0ad7Uxw8dxVI2KtLGWavE3c3GPQZDsJRd'
    'DvsGFDxKke1vNZqWt85HeQvT+IhzKIdPbdq3VXgMnzES7KOQH+vh5GoK2bJpnz4H0gLGZA5p1U+Won4rS3hbTzfjKfrxH+z'
    '6I7egpVHC+Rok98Kx7zi2Mi6kB4WNmvMI3Fd5x8QsicbsE/scXVuX13GJ9Cx+TIaGTf0W2wzCXPAaWOZQ98LeNcavWxEJ9U'
    'tqJ7onM7mJnuAZAbMeVbFU='
)
PAGE_EVENT = {
    'id': '3e4b9a080c242844b22430bf7bdcf85d849c4589003a9ac9339c5cbe1ca361a4',
    'pubkey': '4d44b6b44b19373fb32e162dbbe0976f96764dfa9d6a900afb2a383a7278263d',
    'created_at': 1790000000,
    'kind': 4044,
    'tags': [['p', 'a651bb2fe2142460d98cd7072c10fe810c912db401731a734b7a883f8ee4fd19'], ['t', '\n']],
    'content': 'line\n"q"\\ \t\r\x08\x0c\x01\x1f\x7f/ é𝄞\u2028<',
    'sig': (
        '607c76721a99e0d3e95ecd48f7000f7ee3909bd618c5b662a13e7848595942af9fbb255dbd8474fb37a04a68b2b20b9'
        '74468a0bed474f25182d188a71d55641f'
    ),
}
