#!/usr/bin/env python3
"""Prompt for an initial administrator password and print only its hash."""
from getpass import getpass
from utils.passwords import hash_password

first = getpass("New administrator password (12+ characters): ")
second = getpass("Repeat password: ")
if first != second:
    raise SystemExit("Passwords do not match")
try:
    print(hash_password(first))
except ValueError as exc:
    raise SystemExit(str(exc))
