"""
tests/test_dependency_notices.py

Batch 308 (ROADMAP_v3 §133, LN1-LN3). `docs/THIRD_PARTY_NOTICES.md`'s
dependency tables against the files that declare each dependency, and each
installed package's declared license against its row.

WHY A TEST, found by an outside licensing review and verified: eight rows of
the core table still named the versions batch 234 pinned -- anthropic 2.1.0
against a requirements.txt of 2.5.0, and seven more -- because nothing read
the table. The npm prepublish gate checks that the file SHIPS, not what it
says. So every table here is held to its manifest in BOTH directions (a row
nothing declares is as wrong as a declaration with no row), and the license
column to what the installed wheel itself declares, which is the check that
notices a dependency relicensing under an unchanged row.

The license check reads the RUNNING environment: a row whose package is not
installed, or is installed at a version its row does not allow, is skipped
and says so. CI installs requirements.txt and requirements-test.txt exactly,
so there the core and test rows are all checked, and
`test_ci_checks_every_core_and_test_license` refuses to let them skip.
"""

from __future__ import annotations

import os
import re
import tomllib
from importlib import metadata
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
NOTICES = ROOT / "docs" / "THIRD_PARTY_NOTICES.md"
WORKFLOWS = ROOT / ".github" / "workflows"

CORE = "Runtime / core dependencies"
TEST = "Test dependencies (not used by end users during runtime, only for CI and developer testing)"
OPTIONAL = "Optional dependencies (`pyproject.toml` extras)"
BUILD = "Build backend"
HOSTED = "Hosted demo (`deploy/`, ROADMAP_v3 §79)"
TOOLING = "Development and deployment tooling"
HOSTED_REQUIREMENTS = "`deploy/hosted/requirements.txt`"
BENCH = "Benchmark runner (`bench/`, ROADMAP_v4)"
BENCH_REQUIREMENTS = "`bench/requirements.txt`"


# ---------------------------------------------------------------------------
# ---- Reading the notices and the manifests --------------------------------
# ---------------------------------------------------------------------------

def tables(text: str) -> dict[str, list[list[str]]]:
    """Each heading's table rows as stripped cells, header and rule dropped.

    A heading with no table has no entry. Cells never contain a pipe in this
    file; a row that did would split wrongly and fail the tests below, which
    is the right outcome for a table nobody could read either."""
    found: dict[str, list[list[str]]] = {}
    heading = None
    for line in text.splitlines():
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
        elif line.startswith("|") and heading is not None:
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            found.setdefault(heading, []).append(cells)
    return {heading: rows[2:] for heading, rows in found.items()}


def first_code(cell: str) -> str | None:
    """The first backticked span in a cell, or None."""
    match = re.search(r"`([^`]*)`", cell)
    return match.group(1) if match else None


def rows_by_name(rows: list[list[str]]) -> dict[str, list[str]]:
    return {canonicalize_name(row[0]): row for row in rows}


def requirements(path: Path) -> dict[str, Requirement]:
    """A requirements file's entries by canonical name, comments dropped."""
    found = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            requirement = Requirement(line)
            found[canonicalize_name(requirement.name)] = requirement
    return found


def same_spec(cell_spec: str | None, requirement: Requirement) -> bool:
    """A row's backticked specifier and a declaration's, compared as sets, so
    `>=15.0.0,<16` and `<16,>=15.0.0` agree and `>=14.2,<16` does not."""
    return SpecifierSet(cell_spec or "") == requirement.specifier


# Per test, not per module: this file groups its tests in classes, and under
# `--dist loadscope` a module-scoped fixture beside a class is set up once per
# group a worker takes (test_storage_e2e.py holds every file to that rule).
# Reading two small files a test costs nothing worth that.
@pytest.fixture
def notices() -> dict[str, list[list[str]]]:
    return tables(NOTICES.read_text(encoding="utf-8"))


@pytest.fixture
def pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def workflow_pins() -> dict[str, set[str]]:
    """Every `name==version` a workflow installs, by canonical name, with
    every version it is pinned at -- two would be a drift of their own."""
    pins: dict[str, set[str]] = {}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        for name, version in re.findall(
                r"[\"' ]([A-Za-z0-9_.\-]+)==([0-9][0-9A-Za-z.]*)", text):
            pins.setdefault(canonicalize_name(name), set()).add(version)
    return pins


def gitleaks_versions() -> set[str]:
    versions = set()
    for path in sorted(WORKFLOWS.glob("*.yml")):
        versions |= set(re.findall(
            r"releases/download/v([0-9.]+)/gitleaks_\1_",
            path.read_text(encoding="utf-8")))
    return versions


# ---------------------------------------------------------------------------
# ---- The reader itself ------------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheTableReader:
    """Controls: the checks below are only as good as what reads the file."""

    def test_it_keeps_each_heading_s_rows_and_drops_header_and_rule(self):
        text = ("## A\n\n| Package | Version |\n|---|---|\n| x | `==1` |\n"
                "### B\n| P | V |\n|---|---|\n| y | `>=2` |\n| z | `<3` |\n")
        assert tables(text) == {"A": [["x", "`==1`"]],
                                "B": [["y", "`>=2`"], ["z", "`<3`"]]}

    def test_every_table_this_file_checks_is_found(self, notices):
        for heading in (CORE, TEST, OPTIONAL, BUILD, HOSTED, BENCH, TOOLING):
            assert notices.get(heading), f"no table under {heading!r}"

    def test_specifiers_compare_as_sets_not_as_strings(self):
        assert same_spec(">=15.0.0,<16", Requirement("rich<16,>=15.0.0"))
        assert not same_spec(">=14.2,<16", Requirement("rich>=15.0.0,<16"))
        assert not same_spec("==2.1.0", Requirement("anthropic==2.5.0"))
        assert same_spec(None, Requirement("markdown"))


# ---------------------------------------------------------------------------
# ---- LN1: every table names what its manifest declares, at its version ----
# ---------------------------------------------------------------------------

class TestTheCoreTableIsRequirementsTxt:
    """requirements.txt is the one dependency list (pyproject reads it)."""

    def test_the_same_packages_in_both(self, notices):
        declared = set(requirements(ROOT / "requirements.txt"))
        listed = set(rows_by_name(notices[CORE]))
        assert listed == declared, (
            f"in requirements.txt with no row: {sorted(declared - listed)}; "
            f"a row nothing declares: {sorted(listed - declared)}")

    @pytest.mark.parametrize(
        "name", sorted(requirements(ROOT / "requirements.txt")))
    def test_each_row_states_its_declared_version(self, notices, name):
        requirement = requirements(ROOT / "requirements.txt")[name]
        row = rows_by_name(notices[CORE]).get(name)
        assert row is not None, f"{name} has no row in the core table"
        assert same_spec(first_code(row[1]), requirement), (
            f"{name}: the notice says {row[1]}, requirements.txt says "
            f"{requirement.specifier}")


class TestTheTestTableIsRequirementsTestTxt:
    TRANSITIVE = {"execnet": "pytest-xdist"}

    def test_the_same_packages_in_both_beside_the_named_transitives(
            self, notices):
        declared = set(requirements(ROOT / "requirements-test.txt"))
        listed = set(rows_by_name(notices[TEST]))
        assert listed - set(self.TRANSITIVE) == declared

    def test_each_declared_row_states_its_version(self, notices):
        rows = rows_by_name(notices[TEST])
        for name, requirement in requirements(
                ROOT / "requirements-test.txt").items():
            assert same_spec(first_code(rows[name][1]), requirement), name

    def test_a_transitive_row_names_what_brings_it(self, notices):
        rows = rows_by_name(notices[TEST])
        for name, parent in self.TRANSITIVE.items():
            assert rows[name][1] == f"transitive (via `{parent}`)"
            assert parent in requirements(ROOT / "requirements-test.txt")

    def test_the_test_extra_is_the_same_list(self, pyproject):
        """The file's own header says the two cannot drift; held here too,
        since the table is checked against only one of them."""
        extra = {canonicalize_name(Requirement(r).name): Requirement(r)
                 for r in pyproject["project"]["optional-dependencies"]["test"]}
        declared = requirements(ROOT / "requirements-test.txt")
        assert {k: str(v.specifier) for k, v in extra.items()} == \
            {k: str(v.specifier) for k, v in declared.items()}


class TestTheOptionalTableIsPyprojectsExtras:

    def _declared(self, pyproject) -> dict[str, tuple[str, Requirement]]:
        found = {}
        for extra, entries in pyproject["project"]["optional-dependencies"].items():
            if extra == "test":
                continue  # the test table's, checked above
            for entry in entries:
                requirement = Requirement(entry)
                found[canonicalize_name(requirement.name)] = (extra, requirement)
        return found

    def test_the_same_packages_in_both(self, notices, pyproject):
        assert set(rows_by_name(notices[OPTIONAL])) == set(self._declared(pyproject))

    def test_each_row_names_its_extra_and_version(self, notices, pyproject):
        rows = rows_by_name(notices[OPTIONAL])
        for name, (extra, requirement) in self._declared(pyproject).items():
            cell = rows[name][1]
            assert f"(extra `{extra}`)" in cell, f"{name}: {cell}"
            if requirement.specifier:
                assert same_spec(first_code(cell), requirement), f"{name}: {cell}"
            else:
                assert cell.startswith("unpinned"), f"{name}: {cell}"


class TestTheBuildBackendRow:

    def test_it_states_build_system_requires(self, notices, pyproject):
        declared = {canonicalize_name(Requirement(r).name): Requirement(r)
                    for r in pyproject["build-system"]["requires"]}
        rows = rows_by_name(notices[BUILD])
        assert set(rows) == set(declared)
        for name, requirement in declared.items():
            assert same_spec(first_code(rows[name][1]), requirement), name


class TestTheHostedTableIsTheBridgesRequirements:
    """The rows whose *Where* is deploy/hosted/requirements.txt. Gradio's and
    spaces' rows are the builder's constants, held by test_demo_bundle.py."""

    def test_the_same_packages_in_both(self, notices):
        declared = requirements(ROOT / "deploy" / "hosted" / "requirements.txt")
        listed = {name: row for name, row in rows_by_name(notices[HOSTED]).items()
                  if row[-1].startswith(HOSTED_REQUIREMENTS)}
        assert set(listed) == set(declared)
        for name, requirement in declared.items():
            assert same_spec(first_code(listed[name][1]), requirement), name


class TestTheBenchTableIsTheRunnersRequirements:
    """The benchmark runner's own environment (bench/requirements.txt), held
    like the hosted bridge's: every declaration a row, every row declared."""

    def test_the_same_packages_in_both(self, notices):
        declared = requirements(ROOT / "bench" / "requirements.txt")
        listed = rows_by_name(notices[BENCH])
        assert set(listed) == set(declared)
        for name, requirement in declared.items():
            assert same_spec(first_code(listed[name][1]), requirement), name
            assert listed[name][-1].startswith(BENCH_REQUIREMENTS), name

    def test_the_root_notice_names_the_runner(self):
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        assert "bench/" in notice and "Harbor (Apache-2.0)" in notice


class TestTheToolingTableIsTheWorkflowsPins:

    def test_every_pinned_tool_has_one_version_across_workflows(self):
        pins = workflow_pins()
        assert pins, "no `name==version` found in .github/workflows"
        assert {name: versions for name, versions in pins.items()
                if len(versions) > 1} == {}
        assert len(gitleaks_versions()) == 1

    def test_every_pinned_tool_has_a_row_at_that_version(self, notices):
        """Tooling first, then the core table: pyyaml is a harness
        dependency that the deploy workflow also installs on its own."""
        rows = {**rows_by_name(notices[CORE]), **rows_by_name(notices[TOOLING])}
        for name, (version,) in workflow_pins().items():
            assert name in rows, f"a workflow installs {name} with no row"
            assert first_code(rows[name][1]) == f"=={version}", (
                f"{name}: a workflow pins {version}, the notice says "
                f"{rows[name][1]}")

    def test_every_tooling_row_with_a_pin_is_one_a_workflow_installs(
            self, notices):
        pins = workflow_pins()
        for name, row in rows_by_name(notices[TOOLING]).items():
            spec = first_code(row[1])
            if name == "gitleaks":
                assert {spec} == gitleaks_versions()
            elif spec and spec.startswith("=="):
                assert pins.get(name) == {spec[2:]}, (
                    f"{name}: the notice says {spec}, the workflows pin "
                    f"{sorted(pins.get(name, ()))}")


# ---------------------------------------------------------------------------
# ---- LN2: each installed package's declared license matches its row -------
# ---------------------------------------------------------------------------

# What a wheel's metadata calls a license, by the SPDX id a row uses. The
# Trove classifier `BSD License` and the bare `BSD` do not say which BSD, so
# they match any BSD-n-Clause row. Anything NOT here fails the check below:
# that is the point -- a new spelling is read and added, a new license is a
# row to change.
ALIASES = {
    "MIT": "MIT", "MIT License": "MIT",
    "Apache-2.0": "Apache-2.0", "Apache Software License": "Apache-2.0",
    "Apache 2.0": "Apache-2.0", "Apache License 2.0": "Apache-2.0",
    "BSD-3-Clause": "BSD-3-Clause", "BSD-2-Clause": "BSD-2-Clause",
    "BSD License": "BSD", "BSD": "BSD",
    "PSF-2.0": "PSF-2.0", "PSFL": "PSF-2.0",
    "Python Software Foundation License": "PSF-2.0",
}


def row_expression(cell: str) -> str:
    """The SPDX expression a license cell opens with: everything before the
    first parenthesis or comma, as `Apache-2.0 (relicensed ...)` reads."""
    return re.split(r"[(,]", cell, maxsplit=1)[0].strip()


def declared_licenses(dist) -> list[str]:
    """What a distribution's metadata says its license is: the PEP 639
    expression, a one-line `License` field (some carry the whole text, which
    says nothing comparable), and the Trove license classifiers."""
    md = dist.metadata
    found = []
    if md.get("License-Expression"):
        found.append(md["License-Expression"].strip())
    license_field = (md.get("License") or "").strip()
    if license_field and "\n" not in license_field and len(license_field) <= 60:
        found.append(license_field)
    for classifier in md.get_all("Classifier") or []:
        if classifier.startswith("License ::"):
            found.append(classifier.split("::")[-1].strip())
    return found


#: Each license's own words, for a package whose metadata declares none.
#: Batch 317: setuptools 78.1.1-80.2.0 carry no expression, no `License`
#: field and no classifier (read from PyPI), and CI's Python 3.11.18 ships
#: one, so the check failed there while the license file said MIT. Every
#: phrase must appear, whitespace aside; the first license that matches wins,
#: so BSD-3-Clause, which holds BSD-2-Clause's words and more, comes first.
LICENSE_TEXTS = (
    ("MIT", ("Permission is hereby granted, free of charge, to any person "
             "obtaining a copy",)),
    ("Apache-2.0", ("Apache License", "Version 2.0, January 2004")),
    ("BSD-3-Clause", ("Redistribution and use in source and binary forms",
                      "Neither the name")),
    ("BSD-2-Clause", ("Redistribution and use in source and binary forms",)),
)


def licenses_in_files(dist) -> list[str]:
    """The SPDX id each license file the distribution names reads as, by
    LICENSE_TEXTS; a file it cannot find or read is passed over. PEP 639
    puts the files under `licenses/` in the dist-info; older wheels at its
    root."""
    found = []
    for name in dist.metadata.get_all("License-File") or []:
        text = dist.read_text(f"licenses/{name}") or dist.read_text(name)
        if not text:
            continue
        flat = " ".join(text.split())
        for spdx, phrases in LICENSE_TEXTS:
            if all(phrase in flat for phrase in phrases):
                found.append(spdx)
                break
    return found


def licenses_of(dist) -> list[str]:
    """The metadata's licenses; the license files' only where it names none
    (batch 317)."""
    return declared_licenses(dist) or licenses_in_files(dist)


def mismatch(declared: list[str], expression: str) -> str | None:
    """Why a package's declared licenses disagree with its row, or None."""
    if not declared:
        return ("the metadata declares no license, and no license file it "
                "names reads as one LICENSE_TEXTS knows; read its license files")
    ids = set(re.split(r"\s+(?:OR|AND)\s+", expression))
    for value in declared:
        if value == expression:
            continue
        spdx = ALIASES.get(value)
        if spdx is None:
            return f"the metadata says {value!r}, which this check cannot read"
        if spdx == "BSD":
            if not any(i.startswith("BSD-") for i in ids):
                return f"the metadata says {value!r}, the row {expression!r}"
        elif spdx not in ids:
            return f"the metadata says {value!r}, the row {expression!r}"
    return None


class TestTheLicenseComparison:
    """Controls for `mismatch`, which the parametrized check rests on."""

    def test_an_exact_expression_and_its_classifier_agree(self):
        assert mismatch(["Apache-2.0 OR BSD-3-Clause"],
                        "Apache-2.0 OR BSD-3-Clause") is None
        assert mismatch(["Apache-2.0", "Apache Software License"],
                        "Apache-2.0") is None

    def test_a_vague_bsd_matches_a_bsd_row_and_nothing_else(self):
        assert mismatch(["BSD", "BSD License"], "BSD-3-Clause") is None
        assert mismatch(["BSD License"], "MIT") is not None

    def test_a_relicensed_package_fails(self):
        assert mismatch(["Apache-2.0"], "MIT") is not None
        assert mismatch(["MIT"], "Apache-2.0") is not None

    def test_an_unknown_spelling_or_no_license_fails(self):
        assert "cannot read" in mismatch(["GPL-3.0-only"], "MIT")
        assert "declares no license" in mismatch([], "MIT")

    def test_a_package_at_a_version_its_row_refuses_is_not_checked(self):
        """So a stale venv skips rather than passing for the wrong wheel."""
        dist, why = installed_at_row_version("pytest", "`==0.0.1`")
        assert dist is None and "the row says ==0.0.1" in why
        dist, why = installed_at_row_version("pytest", "`>=1`")
        assert dist is not None and why is None
        dist, why = installed_at_row_version("no-such-package-308", "`>=1`")
        assert dist is None and "not installed" in why

    def test_the_row_expression_stops_at_the_explanation(self):
        assert row_expression("Apache-2.0 (relicensed from MIT at 2.0.0; x)") \
            == "Apache-2.0"
        assert row_expression("MIT OR Apache-2.0") == "MIT OR Apache-2.0"
        assert row_expression("MIT, with separate vendor notices") == "MIT"


# Wrapped inside the phrase LICENSE_TEXTS looks for, as license files are.
_MIT = ("""MIT License

Permission is hereby granted, free of charge, to any person
obtaining a copy of this software and associated documentation files
(the "Software"), to deal in the Software without restriction.""")
_BSD_2 = ("""Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:""")
_BSD_3 = _BSD_2 + """
3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products."""


class TestALicenseReadFromItsFile:
    """Batch 317. setuptools 78.1.1-80.2.0 declare no license in their
    metadata, and CI's Python 3.11.18 ships one: the row's check failed there
    while the file it ships says MIT. A package whose metadata is silent is
    read from the license files it names instead."""

    @staticmethod
    def _dist(tmp_path, files, *, declared=(), named=("LICENSE",)):
        from importlib.metadata import PathDistribution

        info = tmp_path / "example-1.0.dist-info"
        info.mkdir()
        lines = ["Metadata-Version: 2.4", "Name: example", "Version: 1.0",
                 *[f"License-File: {name}" for name in named],
                 *[f"Classifier: License :: OSI Approved :: {value}"
                   for value in declared]]
        (info / "METADATA").write_text(
            "".join(f"{line}\n" for line in lines), encoding="utf-8")
        for relative, text in files.items():
            path = info / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return PathDistribution(info)

    def test_a_silent_package_s_mit_file_satisfies_an_mit_row(self, tmp_path):
        dist = self._dist(tmp_path, {"licenses/LICENSE": _MIT})
        assert declared_licenses(dist) == []
        assert licenses_in_files(dist) == ["MIT"]
        assert mismatch(licenses_in_files(dist), "MIT") is None
        assert mismatch(licenses_in_files(dist), "Apache-2.0") is not None

    def test_an_older_wheel_keeps_the_file_at_the_dist_info_root(self, tmp_path):
        assert licenses_in_files(self._dist(tmp_path, {"LICENSE": _MIT})) == ["MIT"]

    def test_three_clause_bsd_is_not_read_as_two(self, tmp_path):
        both = self._dist(tmp_path, {"licenses/A": _BSD_3, "licenses/B": _BSD_2},
                          named=("A", "B"))
        assert licenses_in_files(both) == ["BSD-3-Clause", "BSD-2-Clause"]

    def test_a_file_it_cannot_find_counts_for_nothing(self, tmp_path):
        assert licenses_in_files(self._dist(tmp_path, {})) == []

    def test_a_file_it_cannot_read_as_a_license_counts_for_nothing(
            self, tmp_path):
        unknown = self._dist(tmp_path, {"licenses/LICENSE": "All rights reserved."})
        assert licenses_in_files(unknown) == []
        assert "declares no license" in mismatch(licenses_in_files(unknown), "MIT")

    def test_the_metadata_decides_where_it_says_anything(self, tmp_path):
        """The files are a fallback: a package that declares Apache-2.0 and
        ships an MIT file is still Apache-2.0 to the check."""
        dist = self._dist(tmp_path, {"licenses/LICENSE": _MIT},
                          declared=("Apache Software License",))
        assert licenses_of(dist) == ["Apache Software License"]
        assert mismatch(licenses_of(dist), "MIT") is not None

    def test_the_check_falls_back_to_the_file_only_when_the_metadata_is_silent(
            self, tmp_path):
        """`licenses_of` is what the parametrized check reads."""
        silent = self._dist(tmp_path, {"licenses/LICENSE": _MIT})
        assert licenses_of(silent) == ["MIT"]
        assert mismatch(licenses_of(silent), "MIT") is None


def _license_rows() -> list[tuple[str, str, str, str]]:
    """(table, package, version cell, license cell) for every table whose
    rows have a license column, read once at collection."""
    found = []
    all_tables = tables(NOTICES.read_text(encoding="utf-8"))
    for heading, column in ((CORE, 2), (TEST, 2), (OPTIONAL, 2),
                            (BUILD, 2), (HOSTED, 2), (BENCH, 2),
                            (TOOLING, 2)):
        for row in all_tables.get(heading, []):
            found.append((heading, row[0], row[1], row[column]))
    return found


def installed_at_row_version(package: str, version_cell: str):
    """The installed distribution when its version is one the row allows;
    otherwise the reason it is not checked."""
    try:
        dist = metadata.distribution(package)
    except metadata.PackageNotFoundError:
        return None, f"{package} is not installed here"
    spec = first_code(version_cell)
    if spec and re.match(r"[<>=!~]", spec) and dist.version not in SpecifierSet(spec):
        return None, f"{package} {dist.version} is installed, the row says {spec}"
    return dist, None


_SHORT = {CORE: "core", TEST: "test", OPTIONAL: "optional", BUILD: "build",
          HOSTED: "hosted", BENCH: "bench", TOOLING: "tooling"}


@pytest.mark.parametrize(
    "table,package,version_cell,license_cell", _license_rows(),
    ids=[f"{_SHORT[row[0]]}:{row[1]}" for row in _license_rows()])
def test_the_installed_package_declares_its_row_s_license(
        table, package, version_cell, license_cell):
    dist, why_not = installed_at_row_version(package, version_cell)
    if dist is None:
        pytest.skip(why_not)
    reason = mismatch(licenses_of(dist), row_expression(license_cell))
    assert reason is None, f"{package} ({table}): {reason}"


class TestTheCodeOfConductCarriesItsLicense:
    """LN4. Adapted from the Contributor Covenant 3.0, which is CC BY-SA 4.0:
    the adapted file must say so, credit the original, list what it changed,
    and keep none of upstream's fill-in notes."""

    TEXT = (ROOT / "docs" / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")

    def test_it_is_the_3_0_text_with_its_attribution(self):
        assert self.TEXT.startswith("# Contributor Covenant 3.0 Code of Conduct")
        assert "adapted from the Contributor Covenant, version 3.0" in self.TEXT
        assert "licensed under CC BY-SA 4.0" in self.TEXT

    def test_it_says_the_adapted_file_is_cc_by_sa_and_lists_its_changes(self):
        assert "**Changes from the original.**" in self.TEXT
        assert "This adapted Code of Conduct is licensed under CC BY-SA 4.0" \
            in self.TEXT

    def test_no_fill_in_note_or_page_header_is_left(self):
        assert "[NOTE:" not in self.TEXT
        assert "+++" not in self.TEXT

    def test_the_private_channel_and_its_warning_survive(self):
        assert "YahyaHammad@proton.me" in self.TEXT
        assert "Do not use the GitHub issue tracker for a conduct report" \
            in self.TEXT

    def test_notice_and_the_notices_name_its_license(self):
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        assert "CODE_OF_CONDUCT.md" in notice and "CC BY-SA 4.0" in notice
        rows = tables(NOTICES.read_text(encoding="utf-8"))[
            "Non-code third-party material"]
        covenant = next(row for row in rows if "Contributor Covenant" in row[0])
        assert "v3.0" in covenant[0] and "CC BY-SA 4.0" in covenant[3]


@pytest.mark.skipif(not os.environ.get("CI"),
                    reason="only CI installs both requirement files exactly")
def test_ci_checks_every_core_and_test_license():
    """LN3. The license check skips what is not installed; in CI nothing in
    the core or test table may be among them, or the check above would be
    green there for the reason that it read nothing."""
    skipped = [why for table, package, version, _ in _license_rows()
               if table in (CORE, TEST)
               for _, why in [installed_at_row_version(package, version)]
               if why]
    assert skipped == []
