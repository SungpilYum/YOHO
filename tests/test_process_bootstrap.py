import os
import sys

import pytest

from yoho.process_bootstrap import BOOTSTRAP_DENIED, start_frozen_worker


@pytest.mark.skipif(os.name != 'nt', reason='Windows DuplicateHandle')
def test_pipe_access_denied_exits_child_without_failing_the_main_entry(monkeypatch):
    def denied():
        error = PermissionError('pipe')
        error.winerror = 5
        raise error

    monkeypatch.setattr(sys, 'argv', ['YOHO.exe', '--multiprocessing-fork'])
    with pytest.raises(SystemExit) as error:
        start_frozen_worker(denied)
    assert error.value.code == BOOTSTRAP_DENIED
    monkeypatch.setattr(sys, 'argv', ['YOHO.exe'])
    with pytest.raises(PermissionError):
        start_frozen_worker(denied)
