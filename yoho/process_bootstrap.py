"""Translate a Windows child bootstrap failure into a recoverable exit code."""
import os
import sys

BOOTSTRAP_DENIED = 75


def start_frozen_worker(freeze_support):
    try:
        freeze_support()
    except PermissionError as error:
        if (os.name == 'nt' and sys.argv[1:2] == ['--multiprocessing-fork']
                and getattr(error, 'winerror', None) == 5):
            # There is no pipe to the parent yet. Exit without a second app dialog.
            raise SystemExit(BOOTSTRAP_DENIED) from None
        raise
