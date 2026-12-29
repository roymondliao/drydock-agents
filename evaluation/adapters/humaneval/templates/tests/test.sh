#!/bin/bash
set -eu
chown root:root /logs/verifier
chmod 700 /logs/verifier
exec python3 -I /tests/score.py
