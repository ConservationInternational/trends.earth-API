"""Prepare deployment secrets without exposing the key to shared environments."""

import importlib.util
import logging
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.deployment.prepare_unbl import prepare


def test_unbl_cursors_are_not_written_to_gunicorn_access_logs():
    spec = importlib.util.spec_from_file_location(
        "unbl_gunicorn", Path(__file__).parents[1] / "gunicorn.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    record = logging.LogRecord(
        "access",
        logging.INFO,
        "",
        1,
        "%(r)s",
        (
            {
                "U": "/api/v1/data/unbl/collections/test/items",
                "r": "GET /items?token=private HTTP/1.1",
            },
        ),
        None,
    )
    assert module.PublicShareAccessFilter().filter(record) is False
    record.args = {"U": "/api/v1/user/me"}
    assert module.PublicShareAccessFilter().filter(record) is True


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    env_file = tmp_path / "production.env"
    env_file.write_text("API_PUBLIC_URL=https://api.example.test\n")
    key_file = tmp_path / "unbl-api-key"
    monkeypatch.delenv("UNBL_API_KEY", raising=False)
    monkeypatch.setenv("UNBL_ENABLED", "true")
    return env_file, key_file


def test_secret_is_not_interpolated_or_written_to_shared_environment(
    deployment, monkeypatch
):
    env_file, key_file = deployment
    key = "test-$literal#key&with=punctuation"
    monkeypatch.setenv("UNBL_API_KEY", key)
    prepare(env_file, key_file, "production_unbl_123_1")
    assert key_file.read_text() == key
    assert key_file.stat().st_mode & 0o777 == 0o600
    config = env_file.read_text()
    assert key not in config
    assert "UNBL_API_KEY=" not in config
    assert "UNBL_ENABLED=true" in config
    assert "UNBL_API_KEY_SECRET_NAME=production_unbl_123_1" in config


def test_disabled_deployment_does_not_package_an_unused_secret(deployment, monkeypatch):
    env_file, key_file = deployment
    monkeypatch.setenv("UNBL_ENABLED", "false")
    monkeypatch.setenv("UNBL_API_KEY", "unused-test-secret")
    prepare(env_file, key_file, "production_unbl_123_1")
    assert key_file.read_bytes() == b""
    assert "UNBL_ENABLED=false" in env_file.read_text()
    assert "unused-test-secret" not in env_file.read_text()


@pytest.mark.parametrize(
    "name,value",
    [
        ("UNBL_API_KEY", ""),
        ("UNBL_API_KEY", "bad\nkey"),
        ("UNBL_API_KEY", "bad\rkey"),
        ("UNBL_API_KEY", " key "),
        ("UNBL_ENABLED", "invalid"),
    ],
)
def test_invalid_deployment_fails_before_writing_files(
    deployment, monkeypatch, name, value
):
    env_file, key_file = deployment
    original = env_file.read_bytes()
    monkeypatch.setenv("UNBL_API_KEY", "valid-test-key")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        prepare(env_file, key_file, "production_unbl_123_1")
    assert not key_file.exists()
    assert env_file.read_bytes() == original


def test_cli_does_not_print_the_secret_on_success_or_failure(deployment, monkeypatch):
    env_file, key_file = deployment
    script = Path(__file__).resolve().parents[1] / "scripts/deployment/prepare_unbl.py"
    key = "cli-test-key"
    monkeypatch.setenv("UNBL_API_KEY", key)
    command = [
        sys.executable,
        str(script),
        "--environment-file",
        str(env_file),
        "--key-file",
        str(key_file),
        "--secret-name",
        "production_unbl_123_1",
    ]
    success = subprocess.run(  # noqa: S603 -- Runs our deployment helper.
        command, env=os.environ.copy(), capture_output=True, check=False
    )
    assert success.returncode == 0
    assert key.encode() not in success.stdout + success.stderr
    monkeypatch.setenv("UNBL_API_KEY", key + "\ninvalid")
    failure = subprocess.run(  # noqa: S603 -- Runs our deployment helper.
        command, env=os.environ.copy(), capture_output=True, check=False
    )
    assert failure.returncode == 1
    assert key.encode() not in failure.stdout + failure.stderr
    assert b"UNBL_API_KEY secret" in failure.stderr
