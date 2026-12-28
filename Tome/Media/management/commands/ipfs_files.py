import httpx
from django.core.management.base import BaseCommand, CommandError

from Listings.models import UniqueAssetMintRequest
from Media.kubo_api import FILES_FOLDER, KuboAPIUploader, storage_is_ready
from Media.models import IPFSUpload
from Wallet.models import AssetCreationRequest


def recorded_files():
    """Return the CID and name of each file that people stored through this site."""
    files = {}
    for upload in IPFSUpload.objects.exclude(ipfs_hash='').order_by('created_at'):
        files.setdefault(upload.ipfs_hash, upload.display_filename)
    for request in AssetCreationRequest.objects.filter(status=AssetCreationRequest.STATUS_BROADCAST):
        cid = str(request.parameters.get('ipfs_hash') or '').strip()
        if cid:
            files.setdefault(cid, f'{request.asset_name.replace("/", "_")} details.json')
    for mint in UniqueAssetMintRequest.objects.exclude(metadata_ipfs_cid=''):
        files.setdefault(
            mint.metadata_ipfs_cid, f'{mint.root_name.replace("/", "_")}_{mint.asset_tag}_metadata.json',
        )
    return files


class Command(BaseCommand):
    help = 'Check that the images and asset details stored through this site are pinned, and list them in IPFS Desktop.'

    def handle(self, *args, **options):
        if not storage_is_ready():
            raise CommandError('IPFS does not answer. Open IPFS Desktop on this computer, then run this again.')

        node = KuboAPIUploader()
        files = recorded_files()
        missing = 0
        for cid, name in files.items():
            try:
                pinned = node.is_pinned(cid)
                path = node.show_in_files(cid, name) if pinned else ''
            except (httpx.HTTPError, ValueError) as exc:
                raise CommandError(f'IPFS could not handle {name} ({cid}): {exc}') from exc
            missing += not pinned
            self.stdout.write(f'[ok] {cid} {path}' if pinned else f'[--] {cid} {name}: not pinned on this computer')
        self.stdout.write(
            f'{len(files) - missing} of {len(files)} files are pinned. '
            f'They are listed on the Files page of IPFS Desktop, in the folder "{FILES_FOLDER.strip("/")}".'
        )
