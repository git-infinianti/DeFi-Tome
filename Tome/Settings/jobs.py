"""Runs the scheduled jobs beside the site where nothing else does, that is without Docker."""
import importlib.util
import logging

from django.conf import settings
from django.db import connection

logger = logging.getLogger(__name__)


def start_in_background():
    """Finish games, refunds and payments while nobody has a page open, and back up every day."""
    if connection.vendor != 'sqlite' or connection.is_in_memory_db():
        return None
    path = settings.PROJECT_ROOT / 'deploy' / 'jobs.py'
    try:
        spec = importlib.util.spec_from_file_location('deploy_jobs', path)
        jobs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(jobs)
        return jobs.start_beside_site(
            [connection.settings_dict['NAME'], settings.EVRMORE_AUTH_DATABASE_PATH],
            settings.PROJECT_ROOT / 'backups', settings.PROJECT_ROOT / 'jobs.log',
            zmq_endpoints=jobs.notification_endpoints(
                enabled=settings.CHAIN_ZMQ_ENABLED,
                testnet=settings.CHAIN_ZMQ_TESTNET_URL,
                mainnet=settings.CHAIN_ZMQ_MAINNET_URL,
            ),
        )
    except OSError:
        logger.exception('The scheduled jobs could not be started, so unfinished games and payments wait.')
