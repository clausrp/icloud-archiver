"""iCloud authentication with 2FA support."""

import getpass
import logging
import sys

import click
import keyring
from pyicloud import PyiCloudService
from pyicloud.exceptions import (
    PyiCloudAPIResponseException,
    PyiCloudFailedLoginException,
    PyiCloudNoTrustedNumberAvailable,
    PyiCloudTrustedDevicePromptException,
    PyiCloudTrustedDeviceVerificationException,
)

logger = logging.getLogger(__name__)

from pathlib import Path
import shutil
from pyicloud.base import resolve_cookie_directory

KEYRING_SERVICE = "icloud-archiver"


def clear_credentials(apple_id: str) -> None:
    """Delete saved password from keychain and remove cached session files."""
    try:
        keyring.delete_password(KEYRING_SERVICE, apple_id)
    except Exception:
        pass
    try:
        cookie_dir = resolve_cookie_directory()
        if cookie_dir and Path(cookie_dir).exists():
            shutil.rmtree(cookie_dir, ignore_errors=True)
    except Exception as exc:
        logger.debug("Could not clear session cookies: %s", exc)


def authenticate(apple_id: str, reauth: bool = False) -> PyiCloudService:
    """Authenticate with iCloud, handling 2FA and session reuse.

    The password is stored in the system keychain after first use so the
    user is not prompted on every run.
    """
    if reauth:
        clear_credentials(apple_id)
        click.echo(f"Cleared saved credentials and cached sessions for {apple_id}.")

    password = None
    from_keyring = False
    if not reauth:
        try:
            password = keyring.get_password(KEYRING_SERVICE, apple_id)
            if password:
                from_keyring = True
                click.echo(f"Using saved password for {apple_id} from credential storage.")
                click.echo("  (Run with --reauth if you need to enter a new password)\n")
        except Exception as exc:
            logger.debug("Could not read password from keyring: %s", exc)

    if not password:
        password = getpass.getpass(f"iCloud password for {apple_id}: ")

    api = None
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

        # If saved keyring password failed, clear it and offer a fresh prompt
        if from_keyring:
            logger.warning("Saved keychain password for %s was rejected.", apple_id)
            try:
                keyring.delete_password(KEYRING_SERVICE, apple_id)
            except Exception:
                pass
            password = getpass.getpass(f"Please enter your iCloud password for {apple_id}: ")
            try:
                api = PyiCloudService(apple_id, password)
            except PyiCloudFailedLoginException:
                logger.error("Login failed. Check your Apple ID and password at https://appleid.apple.com.")
                sys.exit(1)
        else:
            logger.error("Login failed. Check your Apple ID and password at https://appleid.apple.com.")
            sys.exit(1)
    except PyiCloudAPIResponseException as exc:
        logger.error("iCloud API error during login: %s", exc)
        sys.exit(1)

    if api.requires_2fa:
        _handle_2fa(api)
    elif api.requires_2sa:
        _handle_2sa(api)

    # Persist password in keychain only after successful auth
    try:
        keyring.set_password(KEYRING_SERVICE, apple_id, password)
    except Exception as exc:
        logger.debug("Could not save password to keyring: %s", exc)

    logger.info("Authenticated as %s", apple_id)
    return api


def _handle_2fa(api: PyiCloudService) -> None:
    """Prompt for a 6-digit TOTP code (Apple HSA2 modern 2FA)."""
    click.echo()
    click.echo("=" * 60)
    click.echo("  iCloud Two-Factor Authentication (2FA) Required")
    click.echo("=" * 60)

    # Check for hardware security keys (FIDO2 / WebAuthn)
    fido2_devices = list(getattr(api, "fido2_devices", []) or [])
    if fido2_devices:
        click.echo("Security key (FIDO2) verification required.")
        for idx, _dev in enumerate(fido2_devices):
            click.echo(f"  [{idx}] Security key {idx}")
        selected = click.prompt("Select security key index", default=0, type=int)
        click.echo("Please touch your security key to continue...")
        try:
            api.confirm_security_key(fido2_devices[selected])
            click.echo("Security key verified successfully.")
            return
        except Exception as exc:
            logger.error("Security key verification failed: %s", exc)
            sys.exit(1)

    # Explicitly request 2FA delivery from Apple so trusted devices receive the prompt
    click.echo("Requesting 2FA verification code from Apple...")
    try:
        sent = api.request_2fa_code()
    except (PyiCloudNoTrustedNumberAvailable, PyiCloudTrustedDevicePromptException, PyiCloudAPIResponseException) as exc:
        logger.debug("request_2fa_code returned error: %s", exc)
        sent = False
    except Exception as exc:
        logger.debug("Unexpected error requesting 2FA: %s", exc)
        sent = False

    notice = getattr(api, "two_factor_delivery_notice", None)
    if notice:
        click.echo(f"Notice: {notice}")

    delivery_method = getattr(api, "two_factor_delivery_method", "unknown")
    if delivery_method == "trusted_device" or sent:
        click.echo("--> A verification code prompt has been sent to your trusted Apple devices (iPhone/iPad/Mac).")
        click.echo("    Tap 'Allow' on your device to view the 6-digit code.")
    elif delivery_method == "sms":
        click.echo("--> A verification code has been sent via SMS to your trusted phone number.")
    else:
        click.echo("--> Please check your Apple devices or SMS for the 6-digit verification code.")

    click.echo()
    click.echo("  💡 If you did NOT receive a push notification:")
    click.echo("     You can generate a valid code manually on your Apple device:")
    click.echo("     • iPhone/iPad : Settings > [Your Name] > Sign-In & Security > Get Verification Code")
    click.echo("     • Mac         : System Settings > [Your Name] > Sign-In & Security > Get Verification Code")
    click.echo()

    max_attempts = 3
    for attempt in range(max_attempts):
        code = click.prompt("Enter the 6-digit 2FA code", type=str).strip()
        if not code:
            click.echo("Code cannot be empty.")
            continue
        valid = False
        try:
            valid = api.validate_2fa_code(code)
            if valid:
                click.echo("2FA verification successful.")
                break
        except PyiCloudTrustedDeviceVerificationException as exc:
            logger.debug("Trusted device verification failed: %s", exc)
        except Exception as exc:
            logger.debug("validate_2fa_code exception: %s", exc)

        remaining = max_attempts - attempt - 1
        if remaining > 0:
            click.echo(f"Code was not accepted. {remaining} attempt(s) remaining.")
            click.echo("Requesting a fresh verification code from Apple...")
            try:
                api.request_2fa_code()
            except Exception as exc:
                logger.debug("Re-requesting 2FA code failed: %s", exc)
        else:
            logger.error("Failed to verify 2FA code after %d attempts.", max_attempts)
            sys.exit(1)

    if not api.is_trusted_session:
        try:
            api.trust_session()
        except Exception as exc:
            logger.debug("trust_session warning: %s", exc)


def _handle_2sa(api: PyiCloudService) -> None:
    """Handle legacy two-step authentication."""
    click.echo()
    click.echo("=" * 60)
    click.echo("  iCloud Two-Step Authentication (2SA) Required")
    click.echo("=" * 60)
    devices = api.trusted_devices or []
    if not devices:
        logger.error("Two-step authentication required, but no trusted devices found.")
        sys.exit(1)

    click.echo("Select a trusted device to receive your verification code:")
    for i, dev in enumerate(devices):
        desc = dev.get("deviceName") or dev.get("phoneNumber", f"Device {i}")
        click.echo(f"  [{i}] {desc}")

    idx = click.prompt("Device number", default=0, type=int)
    if idx < 0 or idx >= len(devices):
        logger.error("Invalid device selection.")
        sys.exit(1)

    device = devices[idx]
    if not api.send_verification_code(device):
        logger.error("Failed to send verification code to device.")
        sys.exit(1)

    click.echo("Verification code sent. Please check your device.")
    code = click.prompt("Enter the verification code", type=str).strip()
    if not api.validate_verification_code(device, code):
        logger.error("Invalid verification code.")
        sys.exit(1)

    click.echo("Verification successful.")
