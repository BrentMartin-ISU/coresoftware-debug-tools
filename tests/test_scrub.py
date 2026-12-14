"""csdebug/scrub.py: nothing private and no run output in what is committed."""

from csdebug.scrub import machine_patterns, scrub


def problems(name: str, content: bytes, patterns: list[str] | None = None) -> list[str]:
    return scrub({name: content}, patterns or [])


def test_private_pattern_blocked():
    [message] = problems("a.py", b"host = 'secret-host'\n", ["secret-host"])
    assert message.startswith("a.py:")


def test_run_output_kinds_blocked():
    for name in ("x.root", "logs/run.log", "p.last.json", "docs/sweep/write-up.md"):
        assert problems(name, b"anything"), name


def test_url_with_port_blocked():
    assert problems("n.md", b"see http://h.example:" + b"8080/x\n")  # split: this file must pass the scrub


def test_ssh_key_name_blocked():
    assert problems("n.md", b"ssh -i ~/.ssh/id_" + b"ed25519 node\n")


def test_cvmfs_path_allowed():
    assert problems("s.py", b'STACK = "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0"\n') == []


def test_binary_not_crashing():
    assert problems("a.bin", b"\xff\xfe\x00") == []


def test_machine_patterns_from_environment():
    patterns = machine_patterns({"HOME": "/home/someone", "USERNAME": "someone", "COMPUTERNAME": "BOX-1"})
    assert problems("a.py", b"C:/Users/someone/x\n", patterns)
    assert problems("a.py", b"/home/someone/x\n", patterns)
    assert problems("a.py", b"built on BOX-1\n", patterns)
    assert problems("a.py", b"/home/other/x\n", patterns) == []


def test_user_folder_from_working_path():
    # inside WSL, HOME names the Linux user; the Windows user folder shows in the checkout's path
    patterns = machine_patterns({}, cwd="/mnt/c/Users/someone/coresoftware-debug-tools")
    assert problems("a.md", b"see C:\\Users\\someone\\x\n", patterns)
