"""The keeper (keeper.py): what Task Scheduler starts for a service on Windows. It is plain Python, so it is tried
on every system: the command runs with its output in the log, comes again after a failure, and the lock and the
pid file say that it runs."""
import sys

import pytest


class Out(Exception):
    """The test's way out of a keeper that never ends."""


@pytest.fixture
def keeper(tmp_path, monkeypatch):
    from diane import config, keeper
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    pauses = []

    def sleep(s):
        pauses.append(s)
        if len(pauses) >= 2:
            raise Out
    monkeypatch.setattr(keeper, "sleep", sleep)
    keeper.pauses = pauses
    return keeper


def py(code):
    return [sys.executable, "-c", code]


def test_a_command_that_fails_comes_again_and_its_output_is_in_the_log(keeper):
    from diane.read import lock_held
    seen = []
    code = "import os, sys; print('said by the service', os.environ['FROM_THE_TASK']); sys.exit(3)"
    orig = keeper.sleep

    def sleep(s):
        seen.append((lock_held(keeper.lock_name("svc")), keeper.pid("svc")))
        orig(s)
    keeper.sleep = sleep
    with pytest.raises(Out):
        keeper.keep("svc", py(code), every=7, env={"FROM_THE_TASK": "yes"})
    log = keeper.log_file("svc").read_text(encoding="utf-8")
    assert log.count("keeper: starts ") == 2 and log.count("said by the service yes") == 2
    assert log.count("keeper: it ended (3): again in 7 s") == 2 and keeper.pauses == [7, 7]
    import os
    assert seen[0] == (True, os.getpid()), "while it runs the lock is held and the pid is written"
    assert keeper.pid("svc") is None and not lock_held(keeper.lock_name("svc")), "and neither after"


def test_a_clean_end_ends_the_keeper_unless_it_is_kept_always(keeper):
    assert keeper.keep("svc", py("print('done')")) == 0
    assert "it ended by itself (0): the service ends with it" in keeper.log_file("svc").read_text(encoding="utf-8")
    assert keeper.pauses == []
    with pytest.raises(Out):
        keeper.keep("svc", py("pass"), always=True, every=1)
    assert keeper.pauses == [1, 1]


def test_a_second_keeper_of_the_same_service_steps_back(keeper):
    from diane import config
    held = config.hold(keeper.lock_name("svc"))
    try:
        assert keeper.keep("svc", py("print('never')")) == 0
        assert not keeper.log_file("svc").exists()
    finally:
        held.close()


def test_a_command_that_is_not_there_is_said_and_tried_again(keeper, tmp_path):
    with pytest.raises(Out):
        keeper.keep("svc", [str(tmp_path / "no-such-program")], every=2)
    assert keeper.log_file("svc").read_text(encoding="utf-8").count("keeper: could not start it:") == 2


def test_the_command_line_task_scheduler_gives_it(keeper):
    code = "import os; print(os.environ['A'], os.environ['B'])"
    assert keeper.main(["svc", "--every", "5", "--env", "A=one", "--env", "B=two=2", "--", *py(code)]) == 0
    assert "one two=2" in keeper.log_file("svc").read_text(encoding="utf-8")


def test_a_large_log_is_set_aside_at_a_start(keeper, monkeypatch):
    monkeypatch.setattr(keeper, "LOG_MAX", 10)
    log = keeper.log_file("svc")
    log.parent.mkdir(parents=True)
    log.write_text("x" * 50, encoding="utf-8")
    assert keeper.keep("svc", py("print('new')")) == 0
    assert log.with_name("svc.log.1").read_text(encoding="utf-8") == "x" * 50 and "new" in log.read_text(encoding="utf-8")
