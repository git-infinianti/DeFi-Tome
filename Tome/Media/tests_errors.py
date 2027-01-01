"""What went wrong on IPFS stays in the log; people see a plain message."""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse


class UploadErrorTests(TestCase):
    def test_a_failed_upload_shows_no_internal_details(self):
        user = User.objects.create_user('maker', password='pw-maker-123')
        self.client.force_login(user)
        broken = RuntimeError('http://10.0.0.5:5001/api/v0 refused token abc123')
        with patch('Media.views.KuboAPIUploader') as uploader, self.assertLogs('Media.views', 'ERROR'):
            uploader.return_value.upload_fileobj.side_effect = broken
            response = self.client.post(reverse('media_upload'), {'file': SimpleUploadedFile('a.txt', b'hello')})
        self.assertContains(response, 'could not be uploaded to IPFS')
        self.assertNotContains(response, 'abc123')
        self.assertNotContains(response, '10.0.0.5')
