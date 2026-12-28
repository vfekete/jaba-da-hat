"""XDG autostart and desktop-entry installation."""

from __future__ import annotations

import logging
import os
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from jaba_da_hat import APP_ID, APP_NAME, __version__

ICON_NAME = APP_ID
RESOURCES = Path(__file__).resolve().parent / "resources"
log = logging.getLogger(__name__)
_installed: Path | None = None  # the installed copy of this version, when it is not the file that was started


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or str(Path.home() / default))


def autostart_file() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "autostart" / f"{APP_ID}.desktop"


def applications_file() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "applications" / f"{APP_ID}.desktop"


def is_packaged() -> bool:
    """True when running as the Nuitka-built binary, not from source."""
    return bool(os.environ.get("NUITKA_ONEFILE_BINARY")) or "__compiled__" in globals()


def self_command() -> list[str]:
    """argv that starts *this* copy of the app — the packaged binary when frozen. See docs/comments-details.md [3]."""
    if _installed is not None:
        return [str(_installed)]
    onefile = os.environ.get("NUITKA_ONEFILE_BINARY")
    if onefile:
        return [onefile]
    if "__compiled__" in globals():
        return [sys.argv[0]]
    return [sys.executable, "-m", "jaba_da_hat"]


def executable_command() -> str:
    return shlex.join(self_command())


def icon_file(size: int = 256) -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "icons" / "hicolor" / f"{size}x{size}" / "apps" / f"{ICON_NAME}.png"


def desktop_entry(autostart: bool) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        "GenericName=Jabber Messenger",
        "Comment=Jabber/XMPP instant messenger living in the system tray",
        f"Exec={executable_command()}{' --autostart' if autostart else ''}",
        f"Icon={icon_file()}",  # absolute path: no icon-theme cache involved — see docs/comments-details.md [8]
        "Terminal=false",
        "Categories=Network;InstantMessaging;Chat;",
        "Keywords=jabber;xmpp;chat;im;",
        "StartupNotify=false",
        f"StartupWMClass={APP_ID}",
        f"X-AppVersion={__version__}",
    ]
    if autostart:
        lines += ["X-GNOME-Autostart-enabled=true", "X-GNOME-Autostart-Delay=3"]
    return "\n".join(lines) + "\n"


def is_enabled() -> bool:
    f = autostart_file()
    try:
        text = f.read_text(encoding="utf-8")
    except OSError:
        return False
    return "X-GNOME-Autostart-enabled=false" not in text and "Hidden=true" not in text


def is_stale() -> bool:
    """True when autostart is on but starts another copy of the app (e.g. the previous version's binary)."""
    if not is_enabled():
        return False
    m = re.search(r"^Exec=(.*)$", autostart_file().read_text(encoding="utf-8"), re.M)
    try:
        argv = shlex.split(m.group(1)) if m else []
    except ValueError:
        argv = []
    cmd = self_command()
    return argv[:len(cmd)] != cmd


def set_enabled(enabled: bool) -> None:
    f = autostart_file()
    if enabled:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(desktop_entry(autostart=True), encoding="utf-8")
    elif f.exists():
        f.unlink()


def install_desktop_entry() -> list[Path]:
    """Register: install the launcher .desktop file and the icon into the user's XDG data dir.

    An autostart entry that is on is pointed at this copy too, so login doesn't keep starting an old version.
    """
    written = []
    data = _xdg("XDG_DATA_HOME", ".local/share")
    for size in (64, 128, 256):
        src = RESOURCES / f"icon-{size}.png"
        if src.exists():
            dst = icon_file(size)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
            written.append(dst)
    app = applications_file()
    app.parent.mkdir(parents=True, exist_ok=True)
    app.write_text(desktop_entry(autostart=False), encoding="utf-8")
    written.append(app)
    if is_stale():
        set_enabled(True)
        written.append(autostart_file())
    _refresh_desktop_caches(data)
    return written


def _refresh_desktop_caches(data: Path) -> None:
    """Best effort: tell desktop-file-utils / GTK about the user-level changes (never touches system dirs)."""
    import subprocess

    cmds = []
    if shutil.which("update-desktop-database"):
        cmds.append(["update-desktop-database", str(data / "applications")])
    hicolor = data / "icons" / "hicolor"
    if shutil.which("gtk-update-icon-cache") and (hicolor / "index.theme").exists():
        cmds.append(["gtk-update-icon-cache", "-q", "-t", str(hicolor)])
    for cmd in cmds:
        try:
            subprocess.run(cmd, check=False, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass


def parse_version(text: str) -> tuple[int, ...]:
    """'1.2.3' / '1.2.3-rc1' → (1, 2, 3); unparsable → ()."""
    m = re.match(r"\s*(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else ()


def registered_version() -> str | None:
    """Version recorded in the installed launcher, or None if the app is not registered."""
    try:
        text = applications_file().read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"^X-AppVersion=(.*)$", text, re.M)
    return m.group(1).strip() if m else ""


def installed_binary() -> Path:
    """Where the app installs itself; the name has no version, so entries pointing there never go stale."""
    return Path.home() / ".local" / "bin" / "jdh"


def _entry_binary(entry: Path) -> Path | None:
    """The app binary (jdh or jdh-<version>) a .desktop file starts, or None if it starts anything else."""
    try:
        m = re.search(r"^Exec=(.*)$", entry.read_text(encoding="utf-8"), re.M)
        argv = [a for a in shlex.split(m.group(1)) if a != "--autostart"] if m else []
    except (OSError, ValueError):
        return None
    if len(argv) != 1 or not re.fullmatch(r"jdh(-\d+\.\d+\.\d+.*)?", Path(argv[0]).name):
        return None
    path = Path(argv[0])
    return path if path.is_file() else None


def _is_ours(dest: Path) -> bool:
    """True when the file at *dest* was installed by this app: one of our entries starts it."""
    return dest in (_entry_binary(applications_file()), _entry_binary(autostart_file()))


def install_binary(force: bool = False) -> Path | None:
    """Install this binary as ~/.local/bin/jdh unless the same or a newer version is registered.

    *force* (--register) installs it whatever is there. Returns the installed path when it copied itself;
    raises OSError when that failed, with the previous version still in place. See docs/comments-details.md [27].
    """
    global _installed
    if not is_packaged():
        return None
    me, dest = Path(self_command()[0]).resolve(), installed_binary()
    if dest.resolve() == me and not dest.is_symlink():
        return None  # this is the installed copy
    old = _entry_binary(applications_file())
    if not force:
        have, want = parse_version(registered_version() or ""), parse_version(__version__)
        if have > want:
            return None
        if have == want and old == dest:
            _installed = dest  # keep the entries pointing there, not at this copy
            return None
    if (dest.exists() or dest.is_symlink()) and not _is_ours(dest):
        log.warning("%s exists but was not installed by %s: left alone, not installing", dest, APP_NAME)
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    _copy_binary(me, dest)
    _installed = dest
    if old is not None and old != dest:  # e.g. ~/apps/jdh → jdh-<old version>; the old file itself stays
        link = old.with_name("jdh")
        try:
            if link.is_symlink() and link.resolve() == old.resolve():
                _replace_link(link, dest)
        except OSError as exc:
            log.warning("could not update the link %s: %s", link, exc)
    install_desktop_entry()
    return dest


def _copy_binary(src: Path, dest: Path) -> None:
    """Copy through a temporary file: *dest* is always complete, and may be a running program."""
    fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
            shutil.copyfileobj(inp, out, 1 << 20)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o755)
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _replace_link(link: Path, target: Path) -> None:
    tmp = link.with_name(f".{link.name}.{os.getpid()}")
    tmp.symlink_to(target)
    os.replace(tmp, link)


def refresh_registration(current: str = __version__) -> str:
    """Register if missing, re-register if an older version is registered.

    Returns "registered", "updated", "current" or "newer" (a newer version is registered — left alone).
    """
    installed = registered_version()
    if installed is None:
        install_desktop_entry()
        return "registered"
    have, want = parse_version(installed), parse_version(current)
    if have and have > want:
        return "newer"
    if have == want:
        try:
            same = applications_file().read_text(encoding="utf-8") == desktop_entry(autostart=False)
        except OSError:
            same = False
        if same and icon_file().exists() and not is_stale():
            return "current"
        # same version but stale entry (moved binary, older icon reference, old autostart): rewrite it
    install_desktop_entry()
    return "updated"


def uninstall_desktop_entry() -> list[Path]:
    """Unregister: remove the installed binary, launcher, autostart entry and icons."""
    removed = []
    data = _xdg("XDG_DATA_HOME", ".local/share")
    candidates = [applications_file(), autostart_file()]
    candidates += [icon_file(s) for s in (64, 128, 256)]
    if _is_ours(installed_binary()):
        candidates.append(installed_binary())
    for p in candidates:
        if p.exists():
            p.unlink()
            removed.append(p)
    if removed:
        _refresh_desktop_caches(data)
    return removed
