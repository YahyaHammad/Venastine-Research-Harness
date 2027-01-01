# Old-style arXiv ids

2027-01-01

**Asked for:** issue #545, `hep-th/9901001` was not recognised by `citations` or in text by the lineage stage, and an
OpenAlex URL with a query string was refused.

**Decided:**

- **The `archive(.SC)?/NNNNNNN` form is added to the two id patterns,** as the issue suggested. The DOI is lowercased, as
  `doi_for` already does for the same id inside a URL, so both spellings give one key.
- **`openalex_id` drops a query, a fragment and a trailing slash from a URL** before matching. A bare `W123` is untouched.

**Rejected:**

- **Checking the archive name against arXiv's list.** The issue names it as not wanted.
