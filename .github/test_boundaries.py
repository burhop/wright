from importlib import import_module
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import venv
import zipfile

import pytest

from check_installed import CheckCommercialImports, CheckLocalConnections, check_packages, check_source
from test_distribution import check_provider_python, normalize_wheel_platform, pinned_digests, verify


def test_provider_launcher_checks_the_environment_it_starts(tmp_path):
    builder = venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt")
    selected = tmp_path / "selected"
    builder.create(selected)
    python = Path(builder.ensure_directories(selected).env_exec_cmd)
    alias = tmp_path / "alias"
    alias.mkdir()
    check_provider_python(alias / ".." / python.relative_to(tmp_path), selected)

    other = tmp_path / "other"
    builder.create(other)
    other_python = Path(builder.ensure_directories(other).env_exec_cmd)
    with pytest.raises(ValueError, match="started .*expected"):
        check_provider_python(other_python, selected)


def test_unreviewed_filenames_fail_before_installation(tmp_path):
    (tmp_path / "wright_workflow-1.2.3-py3-none-any.whl").touch()
    (tmp_path / "wright_workflow-1.2.3.tar.gz").touch()
    with pytest.raises(ValueError, match="exactly the reviewed wheel and sdist"):
        verify(tmp_path)


def test_wheel_platform_reproduces_the_reference_bytes(tmp_path):
    def build(platform, content):
        path = tmp_path / f"{platform}.whl"
        with zipfile.ZipFile(path, "w") as archive:
            for name in ("engine/module.py", "engine.dist-info/RECORD"):
                member = zipfile.ZipInfo(name)
                member.create_system = platform
                member.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(member, content)
        return path

    reference = build(0, b"line one\r\n").read_bytes()
    unix = build(3, b"line one\r\n")
    assert unix.read_bytes() != reference
    normalize_wheel_platform(unix)
    assert unix.read_bytes() == reference
    changed = build(3, b"line one\n")
    normalize_wheel_platform(changed)
    assert changed.read_bytes() != reference


def test_unreviewed_bytes_fail_before_installation(tmp_path):
    for filename in pinned_digests():
        (tmp_path / filename).write_bytes(b"unreviewed")
    with pytest.raises(ValueError, match="differs from the reviewed shared artifact"):
        verify(tmp_path)


def test_static_import_in_an_unused_branch_is_checked(tmp_path):
    source = tmp_path / "example.py"
    source.write_text("if False:\n    from wright_pro import workspace\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unreviewed module: wright_pro"):
        check_source(source)


def test_optional_dynamic_import_is_recorded(monkeypatch):
    guard = CheckCommercialImports()
    monkeypatch.setattr(sys, "meta_path", [guard, *sys.meta_path])
    with pytest.raises(ModuleNotFoundError):
        import_module("wright_pro")
    assert guard.attempted == {"wright_pro"}


def test_transitive_private_distribution_is_rejected():
    engine = SimpleNamespace(requires=["jsonschema", "mcp", "pydantic"])
    report = {"install": [{"metadata": {"name": name}} for name in ("wright_workflow", "wright_pro")]}
    with pytest.raises(ValueError, match="Commercial distribution.*wright-pro"):
        check_packages(report, engine)


def test_network_observer_allows_loopback_and_rejects_external_lookup():
    observer = CheckLocalConnections()
    observer("socket.getaddrinfo", ("localhost", 80))
    observer("socket.connect", (None, ("::1", 80, 0, 0)))
    observer("socket.connect", (None, ("127.0.0.1", 80)))
    with pytest.raises(RuntimeError, match="External network access"):
        observer("socket.getaddrinfo", ("catalog.example.invalid", 80))
    assert observer.attempted == {"catalog.example.invalid"}
