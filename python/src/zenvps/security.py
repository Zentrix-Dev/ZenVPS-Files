"""Security helpers: input validation, sanitization, secret generation.

Every value that crosses a trust boundary (Discord slash-command input,
container names, OS image strings, etc.) must pass through one of the
validators in this module.  Failures raise :class:`ValidationError` with a
human-friendly message that can be surfaced directly to the user.
"""

from __future__ import annotations

import re
import secrets
import string
from typing import List, Optional, Tuple

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ValidationError(ValueError):
    """Raised when user-supplied input fails validation."""


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# Docker references: [registry/][namespace/]name[:tag][@digest]
_DOCKER_IMAGE_RE = re.compile(
    r"^(?:(?P<registry>[a-z0-9.\-]+(?::\d+)?)/)?"
    r"(?P<name>[a-z0-9](?:[a-z0-9._\-]*[a-z0-9])?"
    r"(?:/[a-z0-9](?:[a-z0-9._\-]*[a-z0-9])?)*)"
    r"(?::(?P<tag>[A-Za-z0-9_.\-]{1,128}))?"
    r"(?:@(?P<digest>sha256:[a-f0-9]{64}))?$"
)

# Container names per Docker spec: [a-zA-Z0-9][a-zA-Z0-9_.-]
_CONTAINER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.\-]{0,62}$")

# VPS IDs — short, URL-safe, human-readable
_VPS_ID_RE = re.compile(r"^[A-Z0-9]{8}$")

# Usernames — POSIX + Debian policy compliant
_USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_\-]{0,31}$")

# Discord user IDs are 17-20 digit snowflakes
_USER_ID_RE = re.compile(r"^\d{17,20}$")

# Free-form notes (max 500 chars, no control characters)
_NOTE_RE = re.compile(r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]{0,500}$")

# Shell-safe subset — used to reject obviously malicious strings before
# passing them to subprocess (we still always use exec, never shell=True)
_SHELL_METACHAR_RE = re.compile(r"[;&|`$\(\)\{\}\[\]<>\\\n\r]")

# Known-safe OS image whitelist; user can override via env, but this is the
# default allow-list for /deploy command autocomplete
DEFAULT_OS_WHITELIST: Tuple[str, ...] = (
    "ubuntu:22.04",
    "ubuntu:24.04",
    "debian:12",
    "debian:11",
)


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------


def validate_docker_image(image: str, *, allow_custom: bool = False,
                          whitelist: Optional[Tuple[str, ...]] = None) -> str:
    """Validate a Docker image reference.

    Parameters
    ----------
    image:
        The image reference to validate (e.g. ``"ubuntu:22.04"``).
    allow_custom:
        If ``False`` (default), only images in ``whitelist`` are accepted.
    whitelist:
        Optional tuple of allowed image references.  Defaults to
        :data:`DEFAULT_OS_WHITELIST`.
    """
    if not isinstance(image, str) or not image:
        raise ValidationError("Image reference is required")
    if len(image) > 256:
        raise ValidationError("Image reference too long")
    if not _DOCKER_IMAGE_RE.match(image):
        raise ValidationError(
            f"Invalid Docker image reference: {image!r}.  "
            "Expected format like 'ubuntu:22.04' or 'registry.example.com/ns/name:tag'."
        )
    if not allow_custom:
        wl = whitelist or DEFAULT_OS_WHITELIST
        if image not in wl:
            raise ValidationError(
                f"Image {image!r} is not in the allowed list.  "
                f"Allowed: {', '.join(wl)}"
            )
    return image


def validate_container_name(name: str) -> str:
    if not isinstance(name, str) or not _CONTAINER_NAME_RE.match(name):
        raise ValidationError(
            "Container name must start with an alphanumeric character and "
            "contain only [a-zA-Z0-9_.-] (max 63 chars)."
        )
    return name


def validate_vps_id(vps_id: str) -> str:
    if not isinstance(vps_id, str) or not _VPS_ID_RE.match(vps_id):
        raise ValidationError("VPS ID must be exactly 8 uppercase alphanumeric characters.")
    return vps_id


def validate_username(name: str) -> str:
    if not isinstance(name, str) or not _USERNAME_RE.match(name):
        raise ValidationError(
            "Username must start with a lowercase letter or underscore, "
            "contain only [a-z0-9_-], and be at most 32 characters."
        )
    # Reject reserved names
    reserved = {"root", "toor", "daemon", "bin", "sys", "admin", "administrator"}
    if name.lower() in reserved:
        raise ValidationError(f"Username {name!r} is reserved")
    return name


def validate_user_id(user_id: str | int) -> str:
    s = str(user_id)
    if not _USER_ID_RE.match(s):
        raise ValidationError(f"Invalid Discord user ID: {user_id!r}")
    return s


def validate_note(note: str) -> str:
    if not isinstance(note, str) or not _NOTE_RE.match(note):
        raise ValidationError("Notes must be 0-500 chars with no control characters.")
    return note


def validate_port(port: int) -> int:
    if not isinstance(port, int) or port < 1 or port > 65535:
        raise ValidationError(f"Port must be 1-65535, got {port!r}")
    # Privileged ports require NET_BIND_SERVICE; reject by default
    if port < 1024:
        raise ValidationError("Privileged ports (<1024) are not allowed")
    return port


def validate_memory_mb(mb: int, *, minimum: int = 256, maximum: int = 8192) -> int:
    if not isinstance(mb, int) or mb < minimum or mb > maximum:
        raise ValidationError(f"Memory must be {minimum}-{maximum} MB, got {mb!r}")
    return mb


def validate_cpu_cores(cores: float, *, minimum: float = 0.1, maximum: float = 4.0) -> float:
    if not isinstance(cores, (int, float)) or cores < minimum or cores > maximum:
        raise ValidationError(f"CPU cores must be {minimum}-{maximum}, got {cores!r}")
    return float(cores)


def validate_disk_mb(mb: int, *, minimum: int = 512, maximum: int = 51200) -> int:
    if not isinstance(mb, int) or mb < minimum or mb > maximum:
        raise ValidationError(f"Disk must be {minimum}-{maximum} MB, got {mb!r}")
    return mb


def sanitize_for_log(value: str, *, max_len: int = 200) -> str:
    """Strip shell metacharacters and limit length for safe logging."""
    if not isinstance(value, str):
        value = str(value)
    value = _SHELL_METACHAR_RE.sub("?", value)
    if len(value) > max_len:
        value = value[:max_len] + "..."
    return value


def assert_no_path_traversal(path: str) -> str:
    """Reject path components that escape a parent directory."""
    if not isinstance(path, str):
        raise ValidationError("Path must be a string")
    if "\x00" in path:
        raise ValidationError("Null byte in path")
    if ".." in path.split("/"):
        raise ValidationError("Path traversal detected")
    return path


# ---------------------------------------------------------------------------
# Secret generation
# ---------------------------------------------------------------------------

# Use SystemRandom for anything security-sensitive
_RNG = secrets.SystemRandom()


def generate_vps_id() -> str:
    """8-char uppercase alphanumeric VPS ID (1.6 billion entropy, ~36 bits)."""
    alphabet = string.ascii_uppercase + string.digits
    # Avoid ambiguous chars: 0/O, 1/I
    alphabet = alphabet.replace("O", "").replace("I", "").replace("0", "").replace("1", "")
    return "".join(_RNG.choice(alphabet) for _ in range(8))


def generate_token(length: int = 32) -> str:
    """URL-safe random token (default ~192 bits of entropy)."""
    return secrets.token_urlsafe(length)


def generate_password(length: int = 20) -> str:
    """Random password with letters, digits, and a curated punctuation set.

    Punctuation is restricted to characters that are valid in both ``/etc/shadow``
    and shell single-quoted strings to avoid downstream parsing headaches.
    """
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_=+"
    return "".join(_RNG.choice(alphabet) for _ in range(length))


def generate_username() -> str:
    """Generate a random POSIX username (e.g. ``"u3kf82"``)."""
    alphabet = string.ascii_lowercase + string.digits
    return "u" + "".join(_RNG.choice(alphabet) for _ in range(6))


# ---------------------------------------------------------------------------
# Subprocess safety
# ---------------------------------------------------------------------------


def safe_exec_args(*args: str) -> List[str]:
    """Validate that each arg is a non-empty string with no shell metacharacters.

    Use this before passing a list to ``asyncio.create_subprocess_exec`` to
    catch accidentally-injected shell syntax.  Note that we use ``exec`` (not
    ``shell``) everywhere, so this is defense-in-depth, not the primary
    barrier.
    """
    out: List[str] = []
    for a in args:
        if not isinstance(a, str) or not a:
            raise ValidationError("Empty argument")
        if _SHELL_METACHAR_RE.search(a):
            raise ValidationError(f"Shell metacharacter in argument: {sanitize_for_log(a)}")
        out.append(a)
    return out
