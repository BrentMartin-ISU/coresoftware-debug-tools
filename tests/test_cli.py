"""csdebug/cli.py: one command, `csdebug <sub>`, handing the rest of the arguments to that module's main."""

import pytest

from csdebug import cli


def test_subcommands_listed(capsys):
    with pytest.raises(SystemExit) as exit:
        cli.main(["--help"])
    assert exit.value.code == 0
    out = capsys.readouterr().out
    for sub in ("sweep", "cases", "audit", "writeup", "scrub", "runtime", "full"):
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


def test_bad_config_one_line(tmp_path, monkeypatch, capsys):
    """A typo in config.local.toml: one line naming the key, exit 2, for every subcommand that reads the config."""
    bad = tmp_path / "config.toml"
    bad.write_text('STAK = "none"\n')
    monkeypatch.setenv("CSDEBUG_CONFIG", str(bad))
    (tmp_path / ".clang-tidy").write_text("")
    monkeypatch.chdir(tmp_path)  # a checkout, so sweep gets as far as the config
    (tmp_path / "f.txt").write_text("x")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "Makefile.am").write_text("libp_la_SOURCES = A.cc\n")
    (tmp_path / "pkg" / "A.cc").write_text("")
    for argv in (["sweep", "--package", "pkg"], ["scrub", "f.txt"]):
        assert cli.main(argv) == 2, argv
        err = capsys.readouterr().err
        assert len(err.strip().splitlines()) == 1 and "STAK" in err and "Traceback" not in err, (argv, err)


def test_not_an_editable_install_one_line(tmp_path, monkeypatch, capsys):
    """Installed without -e, the package sits apart from config.local.toml and audit/: refuse, never run on half."""
    from csdebug import settings

    monkeypatch.setattr(settings, "ROOT", tmp_path / "site-packages")
    assert cli.main(["writeup"]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "pip install" in err and "-e" in err
