# SPDX-License-Identifier: GPL-3.0-only
"""Isolate temporary Git repositories from the invoking checkout."""
from contextlib import contextmanager
import os
from unittest.mock import patch


@contextmanager
def isolated_git_environment():
    # Git's repository-local variables can override cwd, including for Git
    # subprocesses invoked by the code under test. Strip the entire Git
    # namespace to cover indexed config, identity and future variables too.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith('GIT_')}
    # Fixtures use explicit local identities; never execute user Git hooks
    # or inherit global configuration from the developer's actual checkout.
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
    with patch.dict(os.environ, env, clear=True):
        yield
