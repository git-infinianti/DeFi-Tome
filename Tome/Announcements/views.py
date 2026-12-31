import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST

from Companion.models import DiscordLink
from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required

from .forms import AnnouncementForm
from .models import Announcement
from .services import (
    LIST_LIMIT,
    AlreadySubmitted,
    AnnouncementError,
    announcing_asset,
    assets_of_interest,
    follow,
    followed_assets,
    publish,
    refresh_status,
    unfollow,
    voices,
    visible_announcements,
)


@login_required
@require_GET
def feed(request):
    network_mode = get_current_network_mode()
    names = assets_of_interest(request.user, network_mode)
    refresh_status(network_mode, names)
    return render(request, 'announcements/feed.html', {
        'announcements': visible_announcements(network_mode, names)[:LIST_LIMIT],
        'followed': followed_assets(request.user, network_mode),
        'can_post': bool(voices(request.user, network_mode)),
        'discord_linked': DiscordLink.objects.filter(user=request.user).exists(),
    })


def _first_voice(name, choices):
    """What to speak with about an asset: its owner token, or else a channel of it."""
    asset = announcing_asset(name)
    return next((choice for choice in choices if choice == name or announcing_asset(choice) == asset), asset)


def _summarize_post(request):
    return f"Announce to everyone who follows {request.POST.get('asset', '')}: {request.POST.get('title', '')}"


@login_required
@password_required('publish this announcement', recent_ok=True, summarize=_summarize_post)
def create(request):
    network_mode = get_current_network_mode()
    assets = voices(request.user, network_mode)
    if request.method == 'POST':
        form = AnnouncementForm(request.POST, assets=assets)
        if form.is_valid():
            data = form.cleaned_data
            try:
                announcement = publish(
                    request.user, network_mode, data['post_id'], data['asset'],
                    data['title'], data['message'], data['link'],
                )
            except AlreadySubmitted:
                messages.info(request, 'That announcement was already submitted, so it was not sent twice.')
                return redirect('explorer_asset_detail', asset_name=announcing_asset(data['asset']))
            except AnnouncementError as exc:
                form.add_error(None, str(exc))
                # Nothing was published, so trying again must count as a new post.
                form.data = form.data.copy()
                form.data['post_id'] = str(uuid.uuid4())
            else:
                if announcement.status == Announcement.STATUS_SENDING:
                    messages.warning(
                        request,
                        'The network has not said yet whether it took your announcement. It appears here '
                        'if it did. Wait a few minutes before you post it again.',
                    )
                else:
                    messages.success(request, 'Your announcement is published.')
                return redirect('explorer_asset_detail', asset_name=announcing_asset(data['asset']))
    else:
        form = AnnouncementForm(
            assets=assets,
            initial={'asset': _first_voice(request.GET.get('asset', ''), assets)},
        )
    return render(request, 'announcements/create.html', {'form': form, 'assets': assets})


@login_required
@require_POST
def set_follow(request):
    network_mode = get_current_network_mode()
    asset_name = announcing_asset(request.POST.get('asset', ''))
    if not asset_name or len(asset_name) > 64:
        messages.error(request, 'That item has no announcements to follow.')
        return redirect('announcements')
    if request.POST.get('action') == 'unfollow':
        unfollow(request.user, network_mode, asset_name)
        messages.success(request, f'You no longer follow {asset_name}.')
    else:
        follow(request.user, network_mode, asset_name)
        messages.success(request, f'You now follow {asset_name}.')
    return redirect('explorer_asset_detail', asset_name=asset_name)
