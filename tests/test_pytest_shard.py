"""ops/ci/pytest-shard.py: whole files, every file in one shard, shards about even."""
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "ops/ci/pytest-shard.py"

COLLECTED = "\n".join(
    [f"tests/test_big.py::T::test_{i}" for i in range(9)]
    + [f"tests/test_mid.py::test_{i}[a::b]" for i in range(5)]
    + [f"ops/ci/test_small.py::test_{i}" for i in range(4)]
    + [f"tests/test_one.py::test_{i}" for i in range(1)]
    + ["", "19 tests collected in 0.10s"]
) + "\n"


def shard(n, i, text=COLLECTED):
    return subprocess.run([sys.executable, str(SCRIPT), str(n), str(i)], input=text, capture_output=True, text=True)


def test_every_file_is_in_exactly_one_shard():
    got = [shard(3, i).stdout.split() for i in (1, 2, 3)]
    flat = [f for files in got for f in files]
    assert sorted(flat) == sorted({"tests/test_big.py", "tests/test_mid.py", "ops/ci/test_small.py", "tests/test_one.py"})
    assert len(flat) == len(set(flat))


def test_largest_files_are_dealt_to_the_lightest_shard():
    # 9, 5, 4, 1 tests over 3 shards: 9 | 5 | 4, then the 1 to the lightest (4).
    assert shard(3, 1).stdout.split() == ["tests/test_big.py"]
    assert shard(3, 2).stdout.split() == ["tests/test_mid.py"]
    assert shard(3, 3).stdout.split() == ["ops/ci/test_small.py", "tests/test_one.py"]
    assert "5 of 19 tests" in shard(3, 3).stderr


def test_the_same_input_gives_the_same_shards():
    reordered = "\n".join(reversed(COLLECTED.strip().splitlines())) + "\n"
    for i in (1, 2, 3):
        assert shard(3, i).stdout == shard(3, i, reordered).stdout


def test_one_shard_takes_every_file():
    assert len(shard(1, 1).stdout.split()) == 4


def test_a_bad_shard_or_no_tests_is_refused():
    for args in ((3, 0), (3, 4), (0, 1)):
        r = shard(*args)
        assert r.returncode == 2 and r.stdout == "", args
    r = shard(3, 1, "no tests ran in 0.01s\n")
    assert r.returncode == 2 and "no test collected" in r.stderr
