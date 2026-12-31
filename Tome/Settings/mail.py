"""How the site introduces itself to a mail server, and what to check when an email can't be sent."""
import smtplib
import ssl
from urllib.parse import urlsplit

from django.conf import settings
from django.core.mail.backends import smtp
from django.core.mail.utils import DNS_NAME


# Backends that print or keep emails instead of sending them.
NOT_SENDING = ('console', 'dummy', 'filebased')


def sends_email():
    """Whether this site can really send emails."""
    return not any(f'.{name}.' in settings.EMAIL_BACKEND for name in NOT_SENDING)


class FirstRefusal:
    """Keeps why a mail server refused the sign-in.

    Python then tries another way to sign in. Where the server hangs up on that one, only "Connection unexpectedly
    closed" would be left, and nobody could tell that the password is wrong.
    """
    refusal = None

    def auth(self, *args, **options):
        try:
            return super().auth(*args, **options)
        except (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected) as error:
            if self.refusal is None and isinstance(error, smtplib.SMTPAuthenticationError):
                self.refusal = error
            raise self.refusal or error


class SMTP(FirstRefusal, smtplib.SMTP):
    pass


class SMTPOverSSL(FirstRefusal, smtplib.SMTP_SSL):
    pass


class EmailBackend(smtp.EmailBackend):
    """Django's own way to send, which settings.py replaces with this one."""

    @property
    def connection_class(self):
        return SMTPOverSSL if self.use_ssl else SMTP


def introduce_by_public_name():
    """Greet mail servers with the public name of the site, where it has one.

    Django uses the name of the computer. On a home computer that is often "localhost" or a made-up one, and Google's
    relay (smtp-relay.gmail.com) hangs up on those without saying why.
    """
    name = urlsplit(settings.PUBLIC_SITE_URL).hostname
    if name:
        DNS_NAME._fqdn = name  # Django has no setting for this. Its own code keeps the name here too.


def what_to_check(error):
    """A sentence for the log about an email that wasn't sent, or '' where the error itself says enough."""
    server = f'{settings.EMAIL_HOST}:{settings.EMAIL_PORT}'
    if isinstance(error, smtplib.SMTPAuthenticationError):
        advice = f'{server} refused the sign-in of {settings.EMAIL_HOST_USER}: check EMAIL_HOST_USER and EMAIL_HOST_PASSWORD.'
        if settings.EMAIL_HOST.endswith('gmail.com'):
            advice += (
                ' Google needs an app password made in that same account, not the normal password: '
                'https://myaccount.google.com/apppasswords'
            )
        return advice
    if isinstance(error, smtplib.SMTPServerDisconnected):
        advice = f'{server} hung up without a reason. The site introduced itself as "{DNS_NAME}".'
        if 'smtp-relay' in settings.EMAIL_HOST:
            advice += (
                ' This relay only takes computers and senders allowed in the Google Admin console. '
                'With an app password, use EMAIL_HOST=smtp.gmail.com instead.'
            )
        else:
            advice += ' Check EMAIL_HOST, EMAIL_PORT, EMAIL_USE_TLS and EMAIL_USE_SSL.'
        return advice
    if isinstance(error, ssl.SSLCertVerificationError):
        return f'The certificate of {server} could not be checked. Run pip install -r requirements.txt and start again.'
    if isinstance(error, OSError) and not isinstance(error, smtplib.SMTPException):
        return f'No working connection to {server}: check EMAIL_HOST, EMAIL_PORT, EMAIL_USE_TLS and EMAIL_USE_SSL.'
    return ''
