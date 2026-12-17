"""OAuth Server-to-Server sign-in. Turns each way it can fail into a plain fix.

Two requests: the IMS token request, then one cheap call to Customer Journey Analytics, the
first page of the data view list with one entry, which shows whether the credential can reach
it. No value of the credential, token or header ever goes into a message.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import requests

from chd.config import MASK, Credentials, mask_client_id
from chd.text import inert, whole

IMS_TOKEN_URL = "https://ims-na1.adobelogin.com/ims/token/v3"
# The Customer Journey Analytics API. Every request of the tool after the token goes here.
CJA_BASE = "https://cja.adobe.io"
# The product step of the sign-in: the first page of the data view list, with one entry.
ACCESS_PATH = "/data/dataviews"
ACCESS_PARAMS = {"limit": 1, "page": 0}
# Seconds to wait for a connection, and then for the answer.
TIMEOUT = (10, 60)
# Tries of the token request and of the product step when Adobe is busy (HTTP 429 or 5xx) or
# the network fails, and the waits in seconds between them. A wrong credential is never tried
# again.
SIGN_IN_TRIES = 3
SIGN_IN_WAITS = (1.0, 3.0)
# Network errors that are worth another try. ChunkedEncodingError means the connection
# dropped while the answer was being read. The client tries the same errors again.
TEMPORARY_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
)
# The longest wait that a Retry-After header can ask for. A longer one waits this long. The
# client uses the same limit for its own requests.
RETRY_AFTER_CAP = 120.0
_sleep = time.sleep
# Waits a number of seconds. A true result means that the wait ended early and that no other
# try should follow, as threading.Event.wait gives after the event is set.
Wait = Callable[[float], object]

# Without these, the token works but Customer Journey Analytics refuses it.
REQUIRED_SCOPES = ("openid", "AdobeID", "additional_info.projectedProductContext")

DEV_CONSOLE = (
    "In the Adobe Developer Console, open the project and its OAuth Server-to-Server credential."
)

WRONG_CLIENT_ID = (
    "Sign-in failed: Adobe does not know this client ID. " + DEV_CONSOLE + " Copy its client ID "
    "into the client_id value. Check that it has no extra spaces."
)
WRONG_SECRET = (
    "Sign-in failed: the client secret is wrong. " + DEV_CONSOLE + " Copy the client secret "
    'into the secret value. If you rotated the secret, use the new one. Click "Retrieve client '
    'secret" to see it.'
)
# The one message for "no access" in the CJA tools, rule L2.6 of the Adobe credentials
# standard. cja-audit-log-monitor uses the same words.
NO_PRODUCT_ACCESS = (
    "The credential cannot reach Customer Journey Analytics. Add the Customer Journey "
    "Analytics API and the Adobe Experience Platform API to the credential in the Developer "
    "Console, and add its technical account to a CJA product profile in the Admin Console."
)
# Added to NO_PRODUCT_ACCESS when the scopes lack one that CJA needs. {missing} names them.
SCOPE_HINT = (
    " The scopes value also lacks {missing}. "
    + DEV_CONSOLE
    + " Copy the full scopes list into the scopes value."
)
SCOPE_REJECTED = (
    "Sign-in failed: Adobe rejected the scopes. " + DEV_CONSOLE + " Copy the full scopes list "
    "into the scopes value, exactly as it is shown there."
)
NOT_READABLE = (
    "Sign-in worked, but the tool could not read the answer of Customer Journey Analytics. "
    "Wait a little and try again."
)
NOT_FROM_ADOBE = (
    "Sign-in failed: the answer to the sign-in request did not come from Adobe's sign-in "
    "service. It may come from a proxy or from the sign-in page of a network, e.g., the Wi-Fi of "
    "a hotel. Sign in to the network or check the proxy settings, then try again."
)
NO_DATA_VIEWS = (
    "This credential signs in but sees no data views. In the Adobe Admin Console, open the "
    "Customer Journey Analytics product profile that holds the credential's technical account, and add the "
    "data views you want to check. Changes can take a while to reach Customer Journey Analytics."
)


# The two steps of a sign-in, as the live test of the Adobe credentials standard names them:
# the token request, and the one call to Customer Journey Analytics that shows access.
SIGN_IN = "sign_in"
PRODUCT_ACCESS = "product_access"
# The note on a network error of the second step. Without it, the error is of the first step.
AFTER_TOKEN = "The token request worked. The call to Customer Journey Analytics failed."
# The longest text from Adobe that an error keeps.
ADOBE_TEXT_LIMIT = 200


class SignInError(Exception):
    """Sign-in failed. The message says what to fix and never holds a credential value.

    code is the name of the failure in the Adobe credentials standard, e.g., bad_secret, and
    step is the step that failed. adobe_text is the error description of the answer for a
    failure that the tool cannot name. It is cut short and holds no secret. Only the JSON of
    chd check shows it, after status, the HTTP status of that answer.
    """

    def __init__(
        self,
        message: str,
        code: str = "sign_in_failed",
        step: str = SIGN_IN,
        adobe_text: str = "",
        status: int | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.step = step
        self.adobe_text = adobe_text
        self.status = status


class SignInUnavailable(SignInError):
    """Adobe's sign-in service kept answering with a temporary error. The credential may be fine."""


@dataclass(frozen=True)
class SignIn:
    header: dict


def _json(resp: Any) -> Any:
    try:
        return whole(resp.json())
    except ValueError:
        return None


def _missing_scopes(scopes: str) -> list[str]:
    have = {s.strip() for s in scopes.replace(" ", ",").split(",") if s.strip()}
    return [s for s in REQUIRED_SCOPES if s not in have]


def adobe_text(text: str, secrets: tuple[str, ...], client_id: str) -> str:
    """Text from an answer of Adobe, safe to show: no secret, the client ID only as
    mask_client_id() shows it, no character that changes the terminal, and no longer than
    ADOBE_TEXT_LIMIT. The secrets are removed first, so that no part of one is left at the cut."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, MASK)
    if client_id:
        text = text.replace(client_id, mask_client_id(client_id))
    return inert(text)[:ADOBE_TEXT_LIMIT]


def _adobe_text(description: str, creds: Credentials) -> str:
    """The error or the error description of a sign-in answer, safe to show. See adobe_text."""
    return adobe_text(description, (creds.secret,), creds.client_id)


def failed_step(error: BaseException) -> str:
    """The step of the sign-in that a SignInError or a network error stopped."""
    if isinstance(error, SignInError):
        return error.step
    return PRODUCT_ACCESS if AFTER_TOKEN in getattr(error, "__notes__", ()) else SIGN_IN


def _is_temporary(status: int) -> bool:
    return status == 429 or status >= 500


# Adobe's "temporarily unavailable" code. It comes with HTTP 403 from Customer Journey
# Analytics but clears on a retry. The sign-in check and the client both try it again.
TEMPORARY_403 = "403025"


def _is_temporary_answer(resp: Any) -> bool:
    """Whether a Customer Journey Analytics answer is temporary: HTTP 429, a 5xx status, or
    HTTP 403 with the error code 403025."""
    if _is_temporary(resp.status_code):
        return True
    if resp.status_code != 403:
        return False
    body = _json(resp)
    code = body.get("errorCode") or body.get("error_code") if isinstance(body, dict) else None
    return str(code) == TEMPORARY_403


def retry_after(delay: float, headers: Any) -> float:
    """The wait before the next try: delay, or longer when the Retry-After header asks for it.

    The wait is never longer than RETRY_AFTER_CAP, unless delay itself is. Retry-After may
    also be a date. Then the delay stays as it is.
    """
    value = headers.get("Retry-After") if headers else None
    try:
        if value:
            return min(RETRY_AFTER_CAP, max(delay, float(value)))
    except ValueError:
        pass  # Retry-After holds a date, which the delay already covers.
    return delay


def _cut_short(wait: Wait | None, attempt: int, resp: Any = None) -> bool:
    """Wait before the next try. True when the wait ended early, e.g., after Ctrl-C.

    resp is the temporary answer, if any. Its Retry-After header can make the wait longer.
    """
    delay = SIGN_IN_WAITS[min(attempt, len(SIGN_IN_WAITS)) - 1]
    if resp is not None:
        delay = retry_after(delay, getattr(resp, "headers", None))
    return bool((wait or _sleep)(delay))


def _tried(
    send: Callable[[], Any],
    wait: Wait | None = None,
    temporary: Callable[[Any], bool] = lambda resp: _is_temporary(resp.status_code),
) -> Any:
    """The answer of send(). Tries again while the answer or the network error is temporary.
    temporary says whether an answer is temporary.

    wait(seconds) waits between the tries. When it returns True, e.g., the wait of a stop
    signal that was set, there is no other try. The last answer is returned, or the last
    network error is raised.
    """
    attempt = 1
    while True:
        try:
            resp = send()
        except TEMPORARY_ERRORS:
            if attempt >= SIGN_IN_TRIES or _cut_short(wait, attempt):
                raise
        else:
            if attempt >= SIGN_IN_TRIES or not temporary(resp) or _cut_short(wait, attempt, resp):
                return resp
        attempt += 1


def get_token(session: Any, creds: Credentials, wait: Wait | None = None) -> str:
    """A new access token. wait(seconds) waits between the tries, see _tried."""
    resp = _tried(
        lambda: session.post(
            IMS_TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": creds.client_id,
                "client_secret": creds.secret,
                "scope": creds.scopes,
            },
            timeout=TIMEOUT,
        ),
        wait,
    )
    body = _json(resp)
    body = body if isinstance(body, dict) else {}
    token = body.get("access_token")
    if resp.status_code == 200 and isinstance(token, str) and token:
        return token
    if resp.status_code == 200:
        # Adobe's sign-in service answers 200 only with a token. Another answer with 200 comes
        # from something between, e.g., a proxy or the sign-in page of a network.
        raise SignInError(NOT_FROM_ADOBE, "unreachable")
    error = str(body.get("error") or "")
    desc = str(body.get("error_description") or "")
    if error == "invalid_client" and "secret" in desc:
        raise SignInError(WRONG_SECRET, "bad_secret")
    if error == "invalid_client":
        raise SignInError(WRONG_CLIENT_ID, "bad_client_id")
    if error == "invalid_scope":
        raise SignInError(SCOPE_REJECTED, "scopes_rejected")
    # The error code comes from the answer, which may not be from Adobe, e.g., from a proxy
    # that sends the request back. So it gets the same care as the error description.
    code = f", error {_adobe_text(error, creds)}" if error else ""
    if _is_temporary(resp.status_code):
        # Adobe answered, so this is sign_in_failed and not unreachable. The credential may be
        # right, so the message names the status and says that the cause can be at Adobe. It
        # stays whole in the JSON of chd check, with Adobe's own text in it.
        said = f" Adobe's message: {_adobe_text(desc, creds)}." if desc else ""
        raise SignInUnavailable(
            f"Sign-in failed: Adobe's sign-in service answered HTTP {resp.status_code}{code} "
            f"{SIGN_IN_TRIES} times.{said} The cause can be at Adobe, so the credential may be "
            "right. Wait a few minutes and try again.",
            "sign_in_failed",
        )
    raise SignInError(
        f"Sign-in failed: Adobe answered HTTP {resp.status_code}{code}. Check the credential in "
        "the Adobe Developer Console, then try again.",
        adobe_text=_adobe_text(desc, creds),
        status=resp.status_code,
    )


def header_for(token: str, creds: Credentials) -> dict:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "x-api-key": creds.client_id,
        "x-gw-ims-org-id": creds.org_id,
    }


def check_access(session: Any, header: dict, creds: Credentials) -> None:
    """Raise a SignInError when the credential cannot reach Customer Journey Analytics.

    An empty list of data views is not missing access, because a credential with access can
    see no data view. The caller says so when it lists them.
    """
    resp = _tried(
        lambda: session.get(
            CJA_BASE + ACCESS_PATH, headers=header, params=ACCESS_PARAMS, timeout=TIMEOUT
        ),
        temporary=_is_temporary_answer,
    )
    # CJA answered, so a failure here is product_check_failed or no_product_access. A
    # network error, which is unreachable, is raised by _tried.
    if _is_temporary_answer(resp):
        raise SignInUnavailable(
            f"Sign-in worked, but Customer Journey Analytics answered HTTP {resp.status_code} "
            f"{SIGN_IN_TRIES} times. This is a problem at Adobe, not with the credential. Wait a "
            "little and try again.",
            "product_check_failed",
            PRODUCT_ACCESS,
        )
    if resp.status_code in (401, 403):
        missing = _missing_scopes(creds.scopes)
        hint = SCOPE_HINT.format(missing=", ".join(missing)) if missing else ""
        raise SignInError(NO_PRODUCT_ACCESS + hint, "no_product_access", PRODUCT_ACCESS)
    if resp.status_code != 200:
        raise SignInError(
            f"Sign-in worked, but Customer Journey Analytics answered HTTP {resp.status_code}. "
            "Wait a little and try again.",
            "product_check_failed",
            PRODUCT_ACCESS,
        )
    if not isinstance(_json(resp), dict):
        raise SignInError(NOT_READABLE, "product_check_failed", PRODUCT_ACCESS)


def sign_in(session: Any, creds: Credentials) -> SignIn:
    token = get_token(session, creds)
    header = header_for(token, creds)
    try:
        check_access(session, header, creds)
    except requests.RequestException as e:
        # The error keeps its type and its text. The note only says which step failed.
        e.add_note(AFTER_TOKEN)
        raise
    return SignIn(header)
