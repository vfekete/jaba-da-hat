"""The binary installs itself as ~/.local/bin/jdh and takes over from a running copy."""

import subprocess
import sys

import pytest

from jaba_da_hat import __version__, autostart


@pytest.fixture(params=["argv0", "env"])
def new(request, tmp_path, monkeypatch):
    """The started binary, lying outside the install directory."""
    f = tmp_path / "build" / f"jdh-{__version__}"
    f.parent.mkdir()
    f.write_bytes(b"new")
    monkeypatch.setattr(autostart, "_installed", None)
    if request.param == "env":
        monkeypatch.setenv("NUITKA_ONEFILE_BINARY", str(f))
    else:  # what Nuitka 4.3 really does: no such variable, argv[0] is the binary's full path
        monkeypatch.delenv("NUITKA_ONEFILE_BINARY", raising=False)
        monkeypatch.setattr(autostart, "__compiled__", True, raising=False)
        monkeypatch.setattr(sys, "argv", [str(f)])
    return f


def register(path, version):
    """A launcher as version *version* at *path* left it."""
    autostart.install_desktop_entry()
    f = autostart.applications_file()
    text = f.read_text().replace(f"Exec={autostart.executable_command()}", f"Exec={path}")
    f.write_text(text.replace(f"X-AppVersion={__version__}", f"X-AppVersion={version}"))


@pytest.fixture
def dest(new):
    return autostart.installed_binary()


def put(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def entry_exec(f):
    return next(line for line in f.read_text().splitlines() if line.startswith("Exec="))


def test_first_start_installs(new, dest, tmp_path):
    assert dest == tmp_path / "home/.local/bin/jdh"
    assert autostart.install_binary() == dest
    assert dest.read_bytes() == b"new" and dest.stat().st_mode & 0o111 and new.exists()
    assert entry_exec(autostart.applications_file()) == f"Exec={dest}"
    assert not autostart.autostart_file().exists()  # that is up to the setting
    assert autostart.refresh_registration() == "current"


def test_upgrade_in_place(new, dest):
    put(dest, b"old")
    register(dest, "0.0.1")
    assert autostart.install_binary() == dest
    assert dest.read_bytes() == b"new" and autostart.registered_version() == __version__
    assert [p.name for p in dest.parent.iterdir()] == ["jdh"]


def test_upgrade_from_versioned_file_keeps_it(new, dest, tmp_path):
    old = put(tmp_path / "my apps/jdh-0.0.1", b"old")
    link = old.with_name("jdh")
    link.symlink_to(old)
    other = old.with_name("my-link")
    other.symlink_to(old)
    register(f"'{old}'", "0.0.1")
    put(autostart.autostart_file(), b"[Desktop Entry]\nExec=/old/jdh-0.0.0\n")
    assert autostart.install_binary() == dest
    assert old.read_bytes() == b"old" and link.resolve() == dest and other.resolve() == old
    assert entry_exec(autostart.autostart_file()) == f"Exec={dest} --autostart"


def test_same_version_is_not_copied_unless_registering(new, dest):
    put(dest, b"installed")
    register(dest, __version__)
    assert autostart.install_binary() is None
    assert autostart.refresh_registration() == "current" and dest.read_bytes() == b"installed"
    autostart._installed = None
    assert autostart.install_binary(force=True) == dest and dest.read_bytes() == b"new"


def test_newer_is_left_alone(new, dest):
    put(dest, b"newer")
    register(dest, "99.0.0")
    assert autostart.install_binary() is None
    assert autostart.refresh_registration() == "newer" and dest.read_bytes() == b"newer"


@pytest.mark.parametrize("force", [False, True])
def test_foreign_program_is_not_touched(new, dest, force, tmp_path):
    put(dest, b"someone else's")
    assert autostart.install_binary(force) is None and dest.read_bytes() == b"someone else's"
    assert autostart.refresh_registration() == "registered"  # runs from where it is
    assert entry_exec(autostart.applications_file()) == f"Exec={new}"
    autostart.uninstall_desktop_entry()
    assert dest.exists()
    dest.unlink()
    dest.symlink_to(put(tmp_path / "other", b"x"))
    assert autostart.install_binary(force) is None and dest.is_symlink()


def test_installed_copy_does_not_reinstall(new, dest, monkeypatch):
    autostart.install_binary()
    monkeypatch.setattr(autostart, "_installed", None)
    monkeypatch.setenv("NUITKA_ONEFILE_BINARY", str(dest))
    assert autostart.install_binary() is None and autostart.install_binary(force=True) is None
    assert autostart.refresh_registration() == "current"


def test_failed_copy_keeps_old_version(new, dest, monkeypatch):
    put(dest, b"old")
    register(dest, "0.0.1")

    def full(*_a):
        raise OSError("No space left on device")

    monkeypatch.setattr(autostart.shutil, "copyfileobj", full)
    with pytest.raises(OSError):
        autostart.install_binary()
    assert [p.name for p in dest.parent.iterdir()] == ["jdh"] and dest.read_bytes() == b"old"
    assert autostart.registered_version() == "0.0.1"


def test_unregister_removes_installed_binary(new, dest):
    autostart.install_binary()
    assert dest in autostart.uninstall_desktop_entry()
    assert not dest.exists() and new.exists()


def test_from_source_nothing_is_installed(monkeypatch):
    monkeypatch.delenv("NUITKA_ONEFILE_BINARY", raising=False)
    assert autostart.install_binary(force=True) is None and not autostart.installed_binary().exists()


def test_stop_running_instance(qapp, tmp_path):
    from jaba_da_hat.main import _stop_running

    name = str(tmp_path / "sock")
    p = subprocess.Popen([sys.executable, "-c",
                          "import socket,sys,time; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]);"
                          "s.listen(); print('up', flush=True); time.sleep(60)", name], stdout=subprocess.PIPE)
    try:
        assert p.stdout.readline() == b"up\n"
        _stop_running(name)
        assert p.wait(5) == -15
    finally:
        p.kill()
        p.wait()
    _stop_running(name)  # nobody there: nothing happens
