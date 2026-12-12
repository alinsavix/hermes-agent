"""A gateway a Microsoft Store install's sign-in launcher started is still recognized (#154335).

The chain is wscript -> the alias (``%LOCALAPPDATA%\\Microsoft\\WindowsApps\\<name>.exe``), which
Windows starts as the payload's launcher exe ``bin\\<name>.exe`` -> ``python.exe`` running that exe's
embedded entry point with the same arguments. A desktop channel build names its launcher
``hermes-<channel>``, so the matcher must know this install's own launcher name.
"""
import pytest
from pathlib import Path

import gateway.status as gateway_status
from pm import environments

pytestmark = pytest.mark.platforms("any")

_PACKAGE = r"C:\Program Files\WindowsApps\NousResearchInc.HermesAgent_2026.7946.591.0_x64__sznbd6dv1j3v4"
_PYTHON = rf'"{_PACKAGE}\app\resources\agent-payload\tools\python-3.14\python.exe"'
_ALIASES = r"C:\Users\Sam\AppData\Local\Microsoft\WindowsApps"


def _shapes(name):
    exe = rf'"{_PACKAGE}\app\resources\agent-payload\bin\{name}.exe"'
    return [
        rf'"{_ALIASES}\{name}.exe" gateway run',  # how the launcher spells it
        rf'"{_ALIASES}\NousResearchInc.HermesAgent_sznbd6dv1j3v4\{name}.exe" --profile work gateway run',
        f"{exe} gateway run",  # the launcher exe Windows started
        f"{_PYTHON} {exe} gateway run",  # its python child
        f"{_PYTHON} {exe} -p work gateway run --quiet",
    ]


@pytest.fixture
def launcher_names(monkeypatch):
    def use(*names):
        monkeypatch.setattr(gateway_status, "cli_launcher_names", lambda: frozenset(names))
        gateway_status._gateway_command_subcommand.cache_clear()

    yield use
    gateway_status._gateway_command_subcommand.cache_clear()


@pytest.mark.parametrize("command", _shapes("hermes"))
def test_a_stable_store_gateway_is_recognized(launcher_names, command):
    launcher_names("hermes", "hermes.exe")
    assert gateway_status.looks_like_gateway_command_line(command)


@pytest.mark.parametrize("command", _shapes("hermes-canary"))
def test_a_channel_store_gateway_is_recognized_by_this_install(launcher_names, command):
    launcher_names("hermes", "hermes.exe", "hermes-canary", "hermes-canary.exe")
    assert gateway_status.looks_like_gateway_command_line(command)
    launcher_names("hermes", "hermes.exe")  # another install's name is not ours
    assert not gateway_status.looks_like_gateway_command_line(command)


@pytest.mark.parametrize("command", [
    rf'"{_ALIASES}\hermes-canary.exe" gateway status',
    rf'"{_ALIASES}\hermes-canary-acp.exe" gateway run',
    rf'"{_ALIASES}\hermes-canaryx.exe" gateway run',
    r'wscript.exe //B //Nologo "C:\Users\Sam\AppData\Local\hermes\gateway-service\Hermes_Gateway.vbs"',
])
def test_other_commands_are_not_a_gateway(launcher_names, command):
    launcher_names("hermes", "hermes.exe", "hermes-canary", "hermes-canary.exe")
    assert not gateway_status.looks_like_gateway_command_line(command)


def test_unrelated_command_does_not_resolve_install_launcher_names(monkeypatch):
    def fail_if_called():
        raise AssertionError("unrelated commands must not inspect the install payload")

    monkeypatch.setattr(gateway_status, "cli_launcher_names", fail_if_called)
    gateway_status._gateway_command_subcommand.cache_clear()
    try:
        assert not gateway_status.looks_like_gateway_command_line("/opt/tools/python -m pytest tests/unit.py")
    finally:
        gateway_status._gateway_command_subcommand.cache_clear()


def test_the_launcher_names_come_from_the_payload(monkeypatch):
    monkeypatch.setattr(environments, "cli_command_name", lambda _root: "hermes-canary")
    monkeypatch.setattr(
        environments,
        "dependency_home_root",
        lambda: Path(__file__).resolve().parents[2].parent,
    )
    environments.cli_launcher_names.cache_clear()
    try:
        assert environments.cli_launcher_names() == {"hermes", "hermes.exe", "hermes-canary", "hermes-canary.exe"}
    finally:
        environments.cli_launcher_names.cache_clear()


@pytest.mark.parametrize("error_source", ["project_root", "dependency_home"])
def test_launcher_name_resolution_failures_keep_stable_names(monkeypatch, error_source):
    if error_source == "project_root":
        monkeypatch.setattr(
            "hermes_cli._startup_fast.project_root_str",
            lambda: (_ for _ in ()).throw(OSError("unreadable checkout")),
        )
    else:
        monkeypatch.setattr(
            environments,
            "dependency_home_root",
            lambda: (_ for _ in ()).throw(OSError("unreadable home")),
        )

    environments.cli_launcher_names.cache_clear()
    try:
        assert environments.cli_launcher_names() == {"hermes", "hermes.exe"}
    finally:
        environments.cli_launcher_names.cache_clear()


@pytest.mark.parametrize("error", [RuntimeError("payload launcher escapes its root"),
                                   ValueError("lstat: embedded null character in path")])
def test_an_unreadable_manifest_keeps_the_stable_names(monkeypatch, error):
    def broken_manifest(_root):
        raise error

    monkeypatch.setattr(environments, "cli_command_name", broken_manifest)
    environments.cli_launcher_names.cache_clear()
    gateway_status._gateway_command_subcommand.cache_clear()
    try:
        assert environments.cli_launcher_names() == {"hermes", "hermes.exe"}
        assert gateway_status.looks_like_gateway_command_line("hermes gateway run")
    finally:
        environments.cli_launcher_names.cache_clear()
        gateway_status._gateway_command_subcommand.cache_clear()
