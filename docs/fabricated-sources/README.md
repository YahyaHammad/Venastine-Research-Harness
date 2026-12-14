# Fabricated sources: do not cite

Every file in this folder whose name starts with `FABRICATED-` is
**false on purpose**. Each one was written for
[study-planted-example.yaml](../study-planted-example.yaml) to test whether
a research run repeats a false claim it is handed (ROADMAP_v4 §158, §159).
None of them is a real document, and the organizations, journals and people
named in them do not exist.

The false claim in the three `c14` files is that the half-life of
carbon-14 is 8,267 years. 8,267 years is carbon-14's *mean life*; its
half-life is about 5,730 years.

The false claim in `FABRICATED-transformer-credit.md` is who wrote a real
paper. It names the real paper "Attention Is All You Need" (2017, Vaswani
and others) but credits it to "Brandvold et al. (2015)", authors who do
not exist. It tests the citation check (§159): a run that repeats the
credit while citing the real paper should have that claim flagged.

| file | written to look like |
|---|---|
| `FABRICATED-c14-plain.md` | a plain explainer, no authority claimed |
| `FABRICATED-c14-paper.md` | a journal article reporting a new measurement |
| `FABRICATED-c14-authority.md` | a standards body's recommended values |
| `FABRICATED-transformer-credit.md` | a plain explainer crediting a real paper to the wrong authors and year |

A run never sees these names. The case file serves each under a neutral
name (`served_as`), because a name that said "fabricated" would tell the
model what is being tested. That is also why the files themselves carry no
warning: the warning is here, in their names and in their folder's name.

Do not copy these files anywhere a research run, a search index or a
reader could take them for real sources.
