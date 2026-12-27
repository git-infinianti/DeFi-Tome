"""Canonical spelling of Evrmore asset names."""


def normalize_asset_name(value):
    """Return the name as the chain spells it.

    Root, sub, qualifier and restricted names are always upper case. The tag of a
    unique asset (ROOT#tag) or message channel (ROOT~tag) is case-sensitive, so
    ROOT#abc and ROOT#ABC are different assets.
    """
    name = str(value or '').strip()
    for marker in ('#', '~'):
        root, found, tag = name.partition(marker)
        if found and root:
            return f'{root.upper()}{marker}{tag}'
    return name.upper()
