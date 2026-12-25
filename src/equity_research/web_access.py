"""Access boundaries for the single-user app and optional Streamlit OIDC deployment."""

from hashlib import sha256
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from streamlit import context, get_option, login, logout, sidebar, stop, user, warning


def workspace_id(allowed):
    """Keep existing runs local. Require an allowlisted identity when serving remotely."""
    if not allowed:
        if get_option("server.address") in (
            "localhost",
            "127.0.0.1",
            "::1",
        ) and context.ip_address in (None, "127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return "local"
        warning(
            "Use the loopback address for local access or configure sign-in and RESEARCH_ALLOWED_SUBJECTS."
        )
        stop()
    if find_spec("authlib") is None:
        warning("Install the project's auth extra before enabling sign-in.")
        stop()
    if "is_logged_in" not in user:
        warning("Configure Streamlit authentication in .streamlit/secrets.toml before signing in.")
        stop()
    if not user.is_logged_in:
        if sidebar.button("Sign in"):
            login()
        stop()
    if sidebar.button("Sign out"):
        logout()
    subject = user.get("sub")
    issuer = user.get("iss")
    if not subject or not issuer or subject not in allowed:
        warning("This account has no access to the research workspace.")
        stop()
    return sha256(f"{issuer}\n{subject}".encode()).hexdigest()


def safe_url(url):
    """Limit clickable source links to ordinary web URLs."""
    try:
        parts = urlsplit(url)
        return parts.scheme in {"http", "https"} and bool(parts.hostname) and not parts.username
    except ValueError:
        return False


def workbook_bytes(path: Path, reports: Path):
    """Only offer local, non-macro workbooks with the expected Excel archive structure."""
    if (
        path.suffix.lower() != ".xlsx"
        or path.is_symlink()
        or path.resolve().parent != reports.resolve()
    ):
        return None
    try:
        if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
            return None
        content = path.read_bytes()
        with ZipFile(BytesIO(content)) as book:
            names = set(book.namelist())
            if not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
                return None
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                return None
        return content
    except (OSError, BadZipFile):
        return None
