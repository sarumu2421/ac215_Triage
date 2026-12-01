# auth.py - who is calling: checks the firebase login token the frontend sends on every request
# ("Authorization: Bearer <id token>") and returns the user's id. routes that need a signed-in user
# take `user: str = Depends(current_user)`; app.py also puts it on every router, so only / and
# /health are open.
#
# the token is verified w google's public keys (google-auth, already a dependency - no firebase
# admin sdk needed): signed by google, not expired, issued for our firebase project.
#
# AUTH_DISABLED=1 skips the check and treats every caller as DEV_USER - for local dev and the ci
# tests only. never set it on the deployed app: there, a missing/bad token is a 401
import logging
import os

import google.auth.exceptions
from fastapi import Header, HTTPException
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

log = logging.getLogger("triage.auth")

DEV_USER = "dev-user"
# fetches (and caches per process) google's public keys for checking token signatures
_request = google_requests.Request()


def auth_disabled():
    return os.environ.get("AUTH_DISABLED") == "1"


def firebase_project():
    # firebase was added to the same gcp project, so its id is the gcp project's by default
    return os.environ.get("FIREBASE_PROJECT_ID") or os.environ.get("GCP_PROJECT")


def current_user(authorization: str | None = Header(default=None)) -> str:
    if auth_disabled():
        return DEV_USER
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="sign in required",
                            headers={"WWW-Authenticate": "Bearer"})
    token = authorization.removeprefix("Bearer ").strip()
    try:
        claims = id_token.verify_firebase_token(token, _request, audience=firebase_project())
    except google.auth.exceptions.TransportError as e:
        # couldn't download google's keys - our problem, not a bad token
        log.warning("token check failed, google's keys unreachable: %s", e)
        raise HTTPException(status_code=503, detail="sign-in check unavailable, try again")
    except (ValueError, google.auth.exceptions.GoogleAuthError):
        # expired, wrong project, tampered with, not a token at all
        claims = None
    if not claims or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="invalid or expired sign-in, sign in again",
                            headers={"WWW-Authenticate": "Bearer"})
    return claims["sub"]  # firebase's user id (same as claims["user_id"])
