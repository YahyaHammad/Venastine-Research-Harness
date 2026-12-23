"""
tests/test_citation_groups.py

ROADMAP_v3 §112 (LG16, LG20, batch 357): works grouped by the references
they share, keeping only what holds still. What is measured on real topics
is in §112; these hold the rule itself, on made-up works.

A made-up line of work is some works that each cite ten of one pool of
twelve references, so any two share at least eight. Loose works, which
share nothing with anything, stand around it: without them every reference
is one the works here cite often, and sharing it says nothing.
"""

import os
import random
import subprocess  # nosec B404 - a second process, for its own hash seed
import sys

import pytest

from core.reasoning import citation_groups as cg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _line(name, size=9, pool=12):
    """{work: its references}: `size` works of one line."""
    return {f"{name}{i:02}": [f"{name}-r{(i + j) % pool}" for j in range(10)]
            for i in range(size)}


def _loose(count=40):
    return {f"z{i:02}": [f"z{i}-r{j}" for j in range(12)] for i in range(count)}


def _names(found):
    return [sorted({work[0] for work in group}) for group in found]


class TestTheGroups:

    def test_each_line_is_a_group_and_the_rest_are_in_none(self):
        found = cg.groups({**_line("b"), **_line("a", 11), **_loose()})
        assert found == [sorted(_line("a", 11)), sorted(_line("b"))]

    def test_the_largest_is_first_then_by_first_id(self):
        works = {**_line("c"), **_line("b"), **_line("a"), **_line("d", 12), **_loose()}
        assert _names(cg.groups(works)) == [["d"], ["a"], ["b"], ["c"]]

    @pytest.mark.parametrize("size, groups", [(cg.MIN_GROUP - 1, 0), (cg.MIN_GROUP, 1)])
    def test_the_fewest_works_in_one(self, size, groups):
        assert len(cg.groups({**_line("a", size), **_loose()})) == groups

    def test_a_work_with_too_few_references_is_in_none(self):
        works = {**_line("a", 10), **_loose()}
        works["a03"] = works["a03"][:cg.MIN_REFERENCES - 1]
        (group,) = cg.groups(works)
        assert "a03" not in group and len(group) == 9
        assert "a03" not in cg._alike(works)
        works["a03"] = _line("a", 10)["a03"][:cg.MIN_REFERENCES]
        assert "a03" in cg._alike(works)

    def test_a_work_like_two_lines_does_not_join_them(self):
        """Half its references are one line's and half the other's."""
        works = {**_line("a", 12), **_line("b", 12), **_loose()}
        works["m"] = [*(f"a-r{j}" for j in range(6)), *(f"b-r{j}" for j in range(6))]
        assert [set(name) - {"m"} for name in _names(cg.groups(works))] == [{"a"}, {"b"}]

    def test_one_close_set_with_nothing_beside_it_can_be_missed(self):
        """A limit of the rule, held so that nothing reads "no group" as
        "nothing in common": sixteen works, each like all the others."""
        works = {**_line("a", 16), **_loose()}
        assert {len(others) for work, others in cg._alike(works).items()} == {15}
        assert cg.groups(works) == []

    def test_nothing_to_group(self):
        assert cg.groups({}) == []
        assert cg.groups({"a": [], "b": ["x"]}) == []
        assert cg.groups(_loose()) == []


class TestItHoldsStill:

    WORKS = {**_line("a", 12), **_line("b", 10), **_loose()}

    def test_whatever_order_the_works_and_references_come_in(self):
        rnd = random.Random(1)  # nosec B311 - a seeded shuffle
        expected = cg.groups(self.WORKS)
        for _ in range(3):
            order = rnd.sample(sorted(self.WORKS), len(self.WORKS))
            shuffled = {work: rnd.sample(self.WORKS[work], len(self.WORKS[work]))
                        for work in order}
            assert cg.groups(shuffled) == expected

    def test_a_reference_listed_twice_counts_once(self):
        twice = {work: refs + refs for work, refs in self.WORKS.items()}
        assert cg.groups(twice) == cg.groups(self.WORKS)
        assert cg._alike(twice) == cg._alike(self.WORKS)

    def test_whatever_process_asks(self):
        """Python orders a set of strings differently in each process, so a
        tie broken by one would be broken differently in the next. The works
        here are tied on purpose: every line has the same shape."""
        code = ("from core.reasoning import citation_groups as cg\n"
                "works = {f'{n}{i:02}': [f'{n}-r{(i * 5 + j * j) % 14}' "
                "for j in range(9)] for n in 'abcdef' for i in range(14)}\n"
                "print(cg.groups(works), cg._alike(works))")
        said = set()
        for seed in ("1", "2", "3"):
            done = subprocess.run([sys.executable, "-c", code], cwd=ROOT,  # nosec B603 - fixed arguments
                                  env={**os.environ, "PYTHONHASHSEED": seed},
                                  capture_output=True, text=True, timeout=60)
            assert done.returncode == 0, done.stderr
            said.add(done.stdout)
        assert len(said) == 1

    def test_works_left_out_change_no_ones_company(self):
        """Any fifth left out, whoever is still there is with who it was."""
        whole = {work: number for number, group in enumerate(cg.groups(self.WORKS))
                 for work in group}
        rnd = random.Random(2)  # nosec B311 - a seeded shuffle
        for _ in range(5):
            kept = rnd.sample(sorted(self.WORKS), int(0.8 * len(self.WORKS)))
            for group in cg.groups({work: self.WORKS[work] for work in kept}):
                assert len({whole.get(work) for work in group}) == 1

    def test_a_grouping_that_a_fifth_less_breaks_is_none(self, monkeypatch):
        """Two lines, half of what they cite being the same twelve works.
        Grouped whole every time, they pass for two lines of work."""
        rnd = random.Random(1)  # nosec B311 - a seeded shuffle
        works, shared = _loose(), [f"s{j}" for j in range(12)]
        for name in "ab":
            own = [f"{name}-r{j}" for j in range(16)]
            works.update({f"{name}{i:02}": rnd.sample(own, 12) + rnd.sample(shared, 12)
                          for i in range(14)})
        assert cg.groups(works) == []
        monkeypatch.setattr(cg, "LEFT_OUT", 0)
        assert _names(cg.groups(works)) == [["a"], ["b"]]

    def test_each_run_has_its_own_works_order_and_nearest_ties(self, monkeypatch):
        """What the runs differ in, and what each is given: a work tied to
        its nearest and no further, and the tie held from both ends."""
        seen, ran = [], cg._communities

        def communities(ties, order):
            seen.append((ties, order))
            return ran(ties, order)

        monkeypatch.setattr(cg, "_communities", communities)
        works = {**_line("a", 40), **_loose()}
        cg.groups(works)
        assert len(seen) == cg.RUNS
        for ties, order in seen:
            assert sorted(ties) == sorted(order)
            assert sum(map(len, ties.values())) <= 2 * cg.NEAREST * len(ties)
            assert all(ties[b][a] == tie for a in ties for b, tie in ties[a].items())
        assert len({frozenset(order) for _, order in seen}) == cg.RUNS
        a, b = next((a, b) for a in seen[0][1] for b in seen[0][1] if a < b)
        both = {order.index(a) < order.index(b) for _, order in seen
                if a in order and b in order}
        assert both == {True, False}

    def test_each_run_leaves_out_about_a_fifth_and_there_is_a_byte_for_each(self):
        assert cg.RUNS <= 32
        assert cg.LEFT_OUT / 256 == pytest.approx(0.2, abs=0.001)


class TestWhatIsAlike:
    """`_alike`: what two works share, beyond what luck would give."""

    @staticmethod
    def _pair(shared, own=7):
        """Two works sharing `shared` references, among loose ones."""
        both = [f"s{j}" for j in range(shared)]
        return {"a": both + [f"a{j}" for j in range(own)],
                "b": both + [f"b{j}" for j in range(own)], **_loose()}

    @pytest.mark.parametrize("shared, alike", [(2, False), (3, True)])
    def test_the_fewest_references_shared(self, shared, alike):
        assert ("a" in cg._alike(self._pair(shared))) == alike

    def test_how_alike(self):
        works = self._pair(4)
        works["b"] = works["b"][:9]
        near = cg._alike(works)
        assert near["a"] == [(pytest.approx(4 / (11 * 9) ** 0.5), "b")]
        assert near["b"] == [(near["a"][0][0], "a")]

    def test_the_most_alike_first_then_by_id(self):
        shared = [f"s{j}" for j in range(8)]
        works = {"a": shared, "d": shared[:5] + ["d1", "d2", "d3"],
                 "c": shared[:5] + ["c1", "c2", "c3"],
                 "b": shared[:7] + ["b1"], **_loose()}
        assert [other for _, other in cg._alike(works)["a"]] == ["b", "c", "d"]
        assert list(cg._alike(works)) == ["a", "b", "c", "d"]

    def test_references_everyone_cites_make_no_one_alike(self):
        """Thirty works that cite the same five famous papers, and nothing
        else in common: alike by the count alone, one group by it."""
        famous = [f"famous{j}" for j in range(5)]
        works = {f"w{i:02}": famous + [f"w{i}-r{j}" for j in range(7)]
                 for i in range(30)}
        assert cg._alike(works) == {} and cg.groups(works) == []

    def test_references_dealt_at_random_make_no_group(self):
        """The same works, and every reference cited as often, but by whom is
        shuffled. Real lines make groups; this must not."""
        works = {**_line("a", 12), **_line("b", 12), **_line("c", 12), **_loose(20)}
        assert len(cg.groups(works)) == 3
        rnd = random.Random(3)  # nosec B311 - a seeded shuffle
        cards = [reference for refs in works.values() for reference in refs]
        rnd.shuffle(cards)
        dealt = {work: [cards.pop() for _ in refs] for work, refs in works.items()}
        assert cg.groups(dealt) == []

    def test_a_reference_too_common_to_say_anything_is_not_counted(self, monkeypatch):
        """Every reference of the line is cited by ten of its twelve."""
        works = {**_line("a", 12), **_loose()}
        monkeypatch.setattr(cg, "COMMON", 10)
        assert cg._alike(works) != {}
        monkeypatch.setattr(cg, "COMMON", 9)
        assert cg._alike(works) == {}


class TestTheSteps:

    def test_two_tight_sets_are_two_communities_whatever_the_order(self):
        ties = {n: {} for n in "abcdefgh"}
        for side in ("abcd", "efgh"):
            for x in side:
                ties[x].update({y: 1.0 for y in side if y != x})
        ties["d"]["e"] = ties["e"]["d"] = 0.5
        for order in ("abcdefgh", "hgfedcba", "aebfcgdh"):
            where = cg._communities(ties, list(order))
            assert len({where[x] for x in "abcd"}) == 1
            assert len({where[x] for x in "efgh"}) == 1
            assert where["a"] != where["e"]

    def test_communities_of_communities(self):
        """Eight triangles in a ring, tied in pairs: a pass over single works
        finds the triangles, and only treating each as one finds the pairs."""
        ties: dict = {}

        def tie(x, y, weight):
            ties.setdefault(x, {})[y] = weight
            ties.setdefault(y, {})[x] = weight

        for t in range(8):
            for x, y in ((0, 1), (1, 2), (0, 2)):
                tie(f"{t}{x}", f"{t}{y}", 1.0)
        for t in range(0, 8, 2):
            for x in range(3):
                tie(f"{t}{x}", f"{t + 1}{x}", 0.6)
        where = cg._communities(ties, sorted(ties))
        assert len(set(where.values())) == 4
        assert where["00"] == where["10"] != where["20"]

    @staticmethod
    def _tied(pairs):
        tied: dict = {}
        for a, b in pairs:
            tied.setdefault(a, set()).add(b)
            tied.setdefault(b, set()).add(a)
        return tied

    def test_a_work_tied_to_under_half_of_its_group_leaves_it(self):
        everyone = [f"w{i}" for i in range(10)]
        pairs = [(a, b) for i, a in enumerate(everyone) for b in everyone[i + 1:]]
        hanging = [("x", work) for work in everyone[:4]]
        assert cg._close(self._tied(pairs + hanging)) == [everyone]
        half = [("x", work) for work in everyone[:5]]
        assert cg._close(self._tied(pairs + half)) == [[*everyone, "x"]]

    def test_the_loosest_go_first_and_the_rest_are_asked_again(self):
        """Nine works hang on one of eight that all hold together, so the
        eight are at first tied to under half of the seventeen as well."""
        core = [f"c{i}" for i in range(8)]
        pairs = [(a, b) for i, a in enumerate(core) for b in core[i + 1:]]
        hanging = [("c0", f"p{i}") for i in range(9)]
        assert cg._close(self._tied(pairs + hanging)) == [core]
