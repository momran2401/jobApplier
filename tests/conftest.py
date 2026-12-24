"""Keeps the tests away from your real workspace, your Keychain and the internet. Importing jobapplier.app opens a
workspace straight away, so the folder has to be set before any test module is loaded."""
import os
import socket
import tempfile

os.environ["JOBAPPLIER_DATA"] = tempfile.mkdtemp(prefix="jobapplier-tests-")

import keyring  # noqa: E402
import pytest  # noqa: E402
from keyring.backend import KeyringBackend  # noqa: E402
from keyring.errors import PasswordDeleteError  # noqa: E402


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.saved = {}

    def get_password(self, service, name):
        return self.saved.get((service, name))

    def set_password(self, service, name, value):
        self.saved[(service, name)] = value

    def delete_password(self, service, name):
        if self.saved.pop((service, name), None) is None:
            raise PasswordDeleteError(name)


keyring.set_keyring(MemoryKeyring())


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    from jobapplier.security import secret
    keyring.set_keyring(MemoryKeyring())
    secret.cache_clear()
    connect = socket.socket.connect

    def local_only(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in {"127.0.0.1", "::1", "localhost"}:
            raise OSError(f"Tests must not use the network ({address[0]}).")
        return connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", local_only)
    yield
    secret.cache_clear()
