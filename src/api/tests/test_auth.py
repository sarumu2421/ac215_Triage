# sign-in (auth.py): the api only answers signed-in users, identified by the firebase token the
# frontend sends. google's token check is faked here (no network, no real tokens); what's tested
# is what the api does w its answer
import auth
import google.auth.exceptions
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def sign_in_on(monkeypatch):
    # conftest turns sign-in off for every test; these tests are about sign-in, so back on
    monkeypatch.delenv("AUTH_DISABLED")
    monkeypatch.setenv("GCP_PROJECT", "ac215-triage")
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)


def fake_google_check(monkeypatch, result):
    # what google's verify_firebase_token answers: claims, or an exception to raise
    seen = {}

    def verify(token, request, audience):
        seen.update(token=token, audience=audience)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(auth.id_token, "verify_firebase_token", verify)
    return seen


def status_of(authorization):
    with pytest.raises(HTTPException) as e:
        auth.current_user(authorization)
    return e.value.status_code, e.value.detail


def test_valid_token_gives_the_firebase_user_id(monkeypatch):
    seen = fake_google_check(monkeypatch, {"sub": "uid-123", "email": "a@b.c"})
    assert auth.current_user("Bearer tok.en.value") == "uid-123"
    # the token is checked against our firebase project (= the gcp project unless set)
    assert seen == {"token": "tok.en.value", "audience": "ac215-triage"}


def test_firebase_project_can_be_set_separately(monkeypatch):
    seen = fake_google_check(monkeypatch, {"sub": "u"})
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "other-project")
    auth.current_user("Bearer t")
    assert seen["audience"] == "other-project"


@pytest.mark.parametrize("header", [None, "", "tok-without-bearer", "Basic abc"])
def test_missing_or_malformed_header_is_401(header):
    assert status_of(header) == (401, "sign in required")


@pytest.mark.parametrize("answer", [
    ValueError("Token expired"),                            # expired / wrong project / tampered
    google.auth.exceptions.GoogleAuthError("bad signature"),
    None,                                                   # no claims at all
    {"email": "no-sub@x.y"},                                # claims w/o a user id
])
def test_rejected_token_is_401(monkeypatch, answer):
    fake_google_check(monkeypatch, answer)
    assert status_of("Bearer t") == (401, "invalid or expired sign-in, sign in again")


def test_google_keys_unreachable_is_503_not_401(monkeypatch):
    # can't download google's public keys -> our problem, so don't tell the user to sign in again
    fake_google_check(monkeypatch, google.auth.exceptions.TransportError("timeout"))
    assert status_of("Bearer t")[0] == 503


def test_auth_disabled_makes_everyone_the_dev_user(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    assert auth.current_user(None) == auth.DEV_USER


def test_every_route_needs_sign_in_except_root_and_health():
    import app
    client = TestClient(app.app)
    for path in ["/patients", "/trials", "/trials/NCT1", "/patients/P001/match", "/patients/P001/criteria",
                 "/matches"]:
        assert client.get(path).status_code == 401, path
    assert client.post("/patients/match", json={"age": 50}).status_code == 401
    assert client.post("/patients", json={"patient_id": "S-1"}).status_code == 401
    assert client.get("/").status_code == 200
