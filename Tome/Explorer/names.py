"""Plain words for the kinds of assets."""
from Wallet.asset_tracking import classify_asset_type
from Wallet.models import TrackedAsset

# In the order the asset pages offer them. `prefix` is how the node finds them.
KINDS = {
    TrackedAsset.ASSET_TYPE_MAIN: {
        'slug': 'main', 'label': 'Main asset', 'plural': 'Main assets', 'a': 'an asset',
        'about': 'A coin or item with a name of its own.'},
    TrackedAsset.ASSET_TYPE_SUB: {
        'slug': 'sub', 'label': 'Sub asset', 'plural': 'Sub assets', 'a': 'a sub asset',
        'about': 'Belongs to the main asset in the first part of its name.'},
    TrackedAsset.ASSET_TYPE_UNIQUE: {
        'slug': 'unique', 'label': 'Unique asset (NFT)', 'plural': 'Unique assets (NFTs)', 'a': 'a unique asset',
        'about': 'One of a kind. There is only one, and it can never be copied.'},
    TrackedAsset.ASSET_TYPE_MESSAGING: {
        'slug': 'channel', 'label': 'Message channel', 'plural': 'Message channels', 'a': 'a message channel',
        'about': 'Whoever holds it can post messages that anyone can read.'},
    TrackedAsset.ASSET_TYPE_RESTRICTED: {
        'slug': 'restricted', 'label': 'Restricted asset', 'plural': 'Restricted assets', 'a': 'a restricted asset',
        'about': 'Only addresses that meet the rules of its issuer can hold it.'},
    TrackedAsset.ASSET_TYPE_QUALIFIER: {
        'slug': 'qualifier', 'label': 'Qualifier (tag)', 'plural': 'Qualifiers (tags)', 'a': 'a qualifier',
        'about': 'A tag its owner gives to addresses, for example after checking who someone is.'},
    TrackedAsset.ASSET_TYPE_SUB_QUALIFIER: {
        'slug': 'sub-qualifier', 'label': 'Sub-qualifier (tag)', 'plural': 'Sub-qualifiers (tags)', 'a': 'a sub-qualifier',
        'about': 'A tag that belongs to a broader tag.'},
    TrackedAsset.ASSET_TYPE_ADMIN: {
        'slug': 'control', 'label': 'Control token', 'plural': 'Control tokens', 'a': 'a control token',
        'about': 'Whoever holds it runs the asset: they can make more of it and change its details.'},
}


def kind_of(name):
    return KINDS[classify_asset_type(str(name))]


def short(text, start=8, end=6):
    text = str(text or '')
    return text if len(text) <= start + end + 3 else f'{text[:start]}…{text[-end:]}'
