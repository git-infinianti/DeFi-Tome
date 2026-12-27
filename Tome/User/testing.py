"""Helpers shared by the test suites."""

from .password_check import remember_password_confirmation


def confirm_password_recently(client):
    """Make a signed-in test client look like it entered its password a moment ago."""
    session = client.session
    remember_password_confirmation(session)
    session.save()
