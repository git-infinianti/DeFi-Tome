"""
WSGI config for Tome project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/wsgi/
"""

import logging
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'Tome.settings')

application = get_wsgi_application()

try:
    # The pets of Quibloom have to know that players can visit, even before anybody does.
    from Quibloom import uptime
    uptime.start()
except Exception:
    logging.getLogger(__name__).exception('Quibloom does not know yet that the site is running. The first visit will tell it.')
