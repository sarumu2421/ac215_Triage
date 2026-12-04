# shared test setup. every route except / and /health needs a signed-in user (auth.py), so by
# default every test runs w sign-in off: each request counts as auth.DEV_USER. tests about sign-in
# itself (test_auth.py) turn it back on; tests about who owns what pick a user w as_user()
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(autouse=True)
def signed_in_as_dev_user(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")


@pytest.fixture
def as_user():
    # as_user("alice") -> every request after it is made by "alice" (until the test ends)
    import app
    import auth

    def switch(user):
        app.app.dependency_overrides[auth.current_user] = lambda: user
    yield switch
    app.app.dependency_overrides.clear()
