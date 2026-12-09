"""OAuth for Google APIs (Gmail, YouTube): a Desktop-app client, one token file per API.

Tokens are written mode 0600 under .secrets/ (gitignored). Scopes are fixed per caller and
read-only: casefile never writes to Gmail or YouTube.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any


def credentials(
    client_secrets: Path,
    token_path: Path,
    scopes: Sequence[str],
    *,
    interactive: bool,
    api: str,
    auth_cmd: str,
) -> Any:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), list(scopes))
        if not creds.has_scopes(list(scopes)):  # scopes changed since the token was made
            creds = None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    elif interactive:
        if not client_secrets.exists():
            raise FileNotFoundError(
                f"{client_secrets} not found: create an OAuth client (Desktop app) in your GCP "
                f"project with the {api} enabled and save its JSON there"
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), list(scopes))
        creds = flow.run_local_server(port=0)
    else:
        raise PermissionError(f"{api} not authorized; run `{auth_cmd}`")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json())
    token_path.chmod(0o600)
    return creds
