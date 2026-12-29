from django.utils.http import url_has_allowed_host_and_scheme


def requested_next_url(request):
    next_url = request.POST.get('next') or request.GET.get('next')
    if (
        next_url
        and next_url.startswith('/')
        and not next_url.startswith('//')
        and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        )
    ):
        return next_url
    return None
