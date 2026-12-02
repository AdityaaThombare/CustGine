"""Test runner that removes the throw-away private-media directory afterwards."""
import shutil
from pathlib import Path

from django.conf import settings
from django.test.runner import DiscoverRunner


class CleanMediaRunner(DiscoverRunner):
    def teardown_test_environment(self, **kwargs):
        super().teardown_test_environment(**kwargs)
        root = Path(settings.PRIVATE_MEDIA_ROOT)
        if root.name == "private_media_test" and root.exists():
            shutil.rmtree(root, ignore_errors=True)
