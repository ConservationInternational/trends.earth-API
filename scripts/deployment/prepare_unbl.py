#!/usr/bin/env python3
"""Prepare API-only UNBL deployment configuration without printing credentials."""

import argparse
import os
from pathlib import Path
import re


def prepare(environment_file: Path, key_file: Path, secret_name: str) -> None:
    enabled = os.environ.get("UNBL_ENABLED", "false")
    if enabled not in ("true", "false"):
        raise ValueError("UNBL_ENABLED must be true or false")
    settings = [f"UNBL_ENABLED={enabled}"]
    key = ""
    if enabled == "true":
        key = os.environ.get("UNBL_API_KEY", "")
        if (
            not key
            or len(key) > 8192
            or any(ord(char) < 33 or ord(char) > 126 for char in key)
        ):
            raise ValueError(
                "UNBL_ENABLED=true requires a single-line UNBL_API_KEY secret"
            )
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", secret_name):
            raise ValueError("Invalid UNBL Docker secret name")
        settings.append(f"UNBL_API_KEY_SECRET_NAME={secret_name}")

    # Keep the key out of the shared env_file used by workers/migrations.
    descriptor = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as target:
        os.fchmod(target.fileno(), 0o600)
        target.write(key)
    with environment_file.open("a", encoding="utf-8") as target:
        target.write("\n# UNBL gateway (key is a separate API-only Docker secret)\n")
        target.write("\n".join(settings) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment-file", type=Path, required=True)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--secret-name", required=True)
    args = parser.parse_args()
    try:
        prepare(args.environment_file, args.key_file, args.secret_name)
    except ValueError as exc:
        parser.exit(1, f"UNBL deployment configuration: {exc}\n")
