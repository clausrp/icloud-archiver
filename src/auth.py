"""iCloud authentication with 2FA support."""

import getpass
import logging
import sys

import keyring
from keyring.errors import PasswordDeleteError
from pyicloud import PyiCloudService
from pyicloud.exceptions import PyiCloudFailedLoginException, PyiCloudAPIResponseException

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "icloud-archiver"


def authenticate(apple_id: str) -> PyiCloudService:
    """Authenticate with iCloud, handling 2FA and session reuse.

    The password is stored in the system keychain after first use so the
    user is not prompted on every run.
    """
    password = keyring.get_password(KEYRING_SERVICE, apple_id)
    if not password:
        password = getpass.getpass(f"iCloud password for {apple_id}: ")

    try:
        api = PyiCloudService(apple_id, password)
    except PyiCloudFailedLoginException as exc:
        # A 503 / service error is wrapped in PyiCloudFailedLoginException by pyicloud.
        # Only treat it as a bad password when the underlying cause is NOT a server error.
        cause = exc.__cause__
        is_server_error = (
            cause is not None
            and hasattr(cause, "args")
            and any(
                str(a) for a in cause.args
                if isinstance(a, str) and ("503" in a or "unavailable" in a.lower())
            )
        )
        if is_server_error:
            logger.error(
                "iCloud is temporarily unavailable (503). "
                "This is an Apple-side issue — please try again in a few minutes."
            )
            sys.exit(1)

        # Genuine bad credentials — clear cached password so user is prompted next run
        try:
            keyring.delete_password(KEYRING_SERVICE, apple_id)
        except PasswordDeleteError:
            pass  # Nothing cached yet, that's fine
        logger.error("Login failed. Check your Apple ID and password.")
        sys.exit(1)
    except PyiCloudAPIResponseException as exc:
        logger.error("iCloud API error during login: %s", exc)
        sys.exit(1)

    if api.requires_2fa:
        _handle_2fa(api)
    elif api.requires_2sa:
        _handle_2sa(api)

    # Persist password in keychain only after successful auth
    keyring.set_password(KEYRING_SERVICE, apple_id, password)

    logger.info("Authenticated as %s", apple_id)
    return api


def _handle_2fa(api: PyiCloudService) -> None:
    """Prompt for a 6-digit TOTP code (modern 2FA)."""
    code = input("Enter the 6-digit 2FA code sent to your device: ").strip()
    result = api.validate_2fa_code(code)
    if not result:
        logger.error("Invalid 2FA code.")
        sys.exit(1)
    if not api.is_trusted_session:
        api.trust_session()


def _handle_2sa(api: PyiCloudService) -> None:
    """Handle legacy two-step authentication."""
    devices = api.trusted_devices
    for i, dev in enumerate(devices):
        desc = dev.get("deviceName") or dev.get("phoneNumber", f"Device {i}")
        print(f"  [{i}] {desc}")
    idx = int(input("Select device to receive code: ").strip())
    api.send_verification_code(devices[idx])
    code = input("Enter the verification code: ").strip()
    if not api.validate_verification_code(devices[idx], code):
        logger.error("Invalid verification code.")
        sys.exit(1)
