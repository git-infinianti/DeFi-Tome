import smtplib
import socketserver
import ssl
import threading
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.core.mail.utils import DNS_NAME
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .mail import introduce_by_public_name, what_to_check


class MailServerTests(SimpleTestCase):
    def test_the_site_introduces_itself_by_its_public_name(self):
        with patch.object(DNS_NAME, '_fqdn', 'localhost', create=True):
            with override_settings(PUBLIC_SITE_URL=''):
                introduce_by_public_name()
                self.assertEqual(DNS_NAME.get_fqdn(), 'localhost')
            with override_settings(PUBLIC_SITE_URL='https://defitome.com'):
                introduce_by_public_name()
                self.assertEqual(DNS_NAME.get_fqdn(), 'defitome.com')

    @override_settings(EMAIL_HOST='smtp-relay.gmail.com', EMAIL_PORT=587)
    def test_each_error_says_what_to_check(self):
        for error, words in (
            (smtplib.SMTPServerDisconnected('Connection unexpectedly closed'), 'EMAIL_HOST=smtp.gmail.com'),
            (smtplib.SMTPAuthenticationError(535, b'no'), 'app password'),
            (ssl.SSLCertVerificationError('no'), 'certificate of smtp-relay.gmail.com:587'),
            (ConnectionRefusedError('no'), 'No working connection to smtp-relay.gmail.com:587'),
        ):
            with self.subTest(error):
                self.assertIn(words, what_to_check(error))
        self.assertEqual(what_to_check(smtplib.SMTPDataError(550, b'spam')), '')


class FailedEmailTests(TestCase):
    def test_the_log_says_what_to_check_when_a_new_email_fails(self):
        self.client.force_login(User.objects.create_user('anna', 'anna@example.com', 'pass'))
        with (
            patch('Settings.views.send_mail', side_effect=smtplib.SMTPServerDisconnected('Connection unexpectedly closed')),
            self.assertLogs('Settings.views', 'ERROR') as logs,
        ):
            self.client.post(reverse('resend_verification'))
        self.assertIn('hung up without a reason', logs.output[0])


class HangsUp(socketserver.StreamRequestHandler):
    """A mail server that refuses the first sign-in and hangs up on the second."""

    def handle(self):
        self.wfile.write(b'220 hello\r\n')
        refused = False
        for line in self.rfile:
            if line.upper().startswith(b'EHLO'):
                self.wfile.write(b'250-hello\r\n250 AUTH LOGIN PLAIN\r\n')
            elif refused:
                return
            else:
                refused = True
                self.wfile.write(b'535 5.7.8 Username and Password not accepted\r\n')


class RefusedSignInTests(SimpleTestCase):
    def setUp(self):
        server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), HangsUp)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        changed = override_settings(
            EMAIL_BACKEND='Settings.mail.EmailBackend', EMAIL_HOST='127.0.0.1', EMAIL_PORT=server.server_address[1],
            EMAIL_USE_TLS=False, EMAIL_USE_SSL=False, EMAIL_HOST_USER='me@example.com', EMAIL_HOST_PASSWORD='hunter2-secret',
        )
        changed.enable()
        self.addCleanup(changed.disable)

    def test_the_first_answer_is_kept_when_the_server_then_hangs_up(self):
        with self.assertRaises(smtplib.SMTPAuthenticationError) as refused:
            send_mail('subject', 'text', None, ['you@example.com'])
        self.assertIn(b'Username and Password not accepted', refused.exception.smtp_error)

    def test_the_check_says_what_is_wrong_without_showing_the_password(self):
        output = StringIO()
        with self.assertRaises(CommandError) as failed:
            call_command('check_email', 'you@example.com', stdout=output)
        self.assertIn('refused the sign-in of me@example.com', str(failed.exception))
        self.assertIn('Username and Password not accepted', str(failed.exception))
        self.assertIn('14 characters', output.getvalue())
        self.assertNotIn('hunter2', output.getvalue() + str(failed.exception))

    def test_the_check_says_when_nothing_is_set_up(self):
        with (
            override_settings(EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend'),
            self.assertRaisesMessage(CommandError, 'EMAIL_HOST_USER'),
        ):
            call_command('check_email', stdout=StringIO())
