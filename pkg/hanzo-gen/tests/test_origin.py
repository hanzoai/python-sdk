"""The vendored copy is the spec of the gen commit it names, and the package is not published yet."""

from __future__ import annotations

import re
import glob
from pathlib import Path

import pytest
import check_origin
from hanzo_gen import spec

SHA = "0123456789abcdef0123456789abcdef01234567"
DIGEST = "ab" * 32


def test_the_vendored_origin_names_a_full_commit() -> None:
    sha = check_origin.commit((spec.ROOT / "ORIGIN").read_text(encoding="utf-8"))
    assert re.fullmatch(r"[0-9a-f]{40}", sha)


@pytest.mark.parametrize(
    "origin",
    ["", "hanzoai/gen\n", "hanzoai/gen 113545b\n", f"hanzoai/gen {SHA.upper()}\n", f"other/gen {SHA}\n", f"hanzoai/gen {SHA}\nmore\n"],
)
def test_an_origin_that_is_not_a_full_commit_of_gen_is_refused(origin: str) -> None:
    with pytest.raises(ValueError, match="must read"):
        check_origin.commit(origin)


def test_gens_published_digest_must_equal_the_vendored_one() -> None:
    asked: list[str] = []

    def get(address: str) -> str:
        asked.append(address)
        return DIGEST + "\n"

    assert check_origin.check(f"hanzoai/gen {SHA}\n", DIGEST, DIGEST, get) == SHA
    assert asked == [f"https://raw.githubusercontent.com/hanzoai/gen/{SHA}/spec/DIGEST"]
    with pytest.raises(ValueError, match="publishes"):
        check_origin.check(f"hanzoai/gen {SHA}\n", DIGEST, DIGEST, lambda _: "cd" * 32)
    with pytest.raises(ValueError, match="not a SHA-256"):
        check_origin.check(f"hanzoai/gen {SHA}\n", DIGEST, DIGEST, lambda _: "404: Not Found")


def test_a_pin_that_moved_without_the_copy_is_refused() -> None:
    with pytest.raises(ValueError, match="the pin"):
        check_origin.check(f"hanzoai/gen {SHA}\n", DIGEST, "cd" * 32, lambda _: DIGEST)


def test_the_files_vendored_here_are_the_ones_pinned() -> None:
    assert spec.digest() == spec.PINNED_DIGEST == (spec.ROOT / "DIGEST").read_text(encoding="utf-8").strip()


def _pypi_globs(text: str) -> list[str]:
    """The `pypi:` list of hanzo.yml, written as a flow list or as a block list."""
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if not ln.startswith("pypi:"):
            continue
        flow = ln.removeprefix("pypi:").strip()
        if flow:
            return [g.strip().strip('"') for g in flow.strip("[]").split(",")]
        out = []
        for item in lines[i + 1 :]:
            if not item.startswith("  - "):
                break
            out.append(item.removeprefix("  - ").strip().strip('"'))
        return out
    raise AssertionError("hanzo.yml has no pypi: list")


def test_the_pypi_publish_list_is_every_package_but_hanzo_gen() -> None:
    """The publish lane expands each `pypi:` entry as a shell glob; this is that expansion, held to equal
    the root and every `pkg/*` package except hanzo-gen: nothing published twice, nothing dropped."""
    repo = Path(__file__).resolve().parents[3]
    manifest = repo / "hanzo.yml"
    if not manifest.is_file():
        pytest.skip("not inside hanzoai/python-sdk")
    entries = _pypi_globs(manifest.read_text(encoding="utf-8"))
    assert entries, "hanzo.yml pypi: names nothing"
    published = {Path(d) for g in entries for d in glob.glob(str(repo / g)) if (Path(d) / "pyproject.toml").is_file()}
    packages = {d for d in (repo / "pkg").iterdir() if (d / "pyproject.toml").is_file()}
    assert repo / "pkg" / "hanzo-gen" in packages, "the exclusion names a package that exists"
    assert published == (packages - {repo / "pkg" / "hanzo-gen"}) | {repo}
