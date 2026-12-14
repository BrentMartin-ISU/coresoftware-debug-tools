"""csdebug/cli.py: one command, `csdebug <sub>`, handing the rest of the arguments to that module's main."""

import pytest

from csdebug import cli


def test_subcommands_listed(capsys):
    with pytest.raises(SystemExit) as exit:
        cli.main(["--help"])
    assert exit.value.code == 0
    out = capsys.readouterr().out
    for sub in ("sweep", "cases", "audit", "writeup", "scrub"):
        assert sub in out, sub


def test_outside_checkout_one_line(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["sweep"]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1, err
    assert "Traceback" not in err


def test_rest_of_argv_reaches_the_module(monkeypatch):
    seen = []
    monkeypatch.setattr("csdebug.audit.main", lambda argv: seen.append(argv) or 7)
    assert cli.main(["audit", "--stub", "offline/packages/trackreco"]) == 7
    assert seen == [["--stub", "offline/packages/trackreco"]]


def test_no_subcommand_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exit:
        cli.main([])
    assert exit.value.code == 2
