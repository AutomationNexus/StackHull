"""A lint fixture: a forbidden import (never loaded as an app)."""

import subprocess


def pre_install(ctx):
    subprocess.run(["true"], check=False)
