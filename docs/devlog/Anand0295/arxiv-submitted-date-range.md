# Add submitted_from and submitted_to filters to arxiv_search (#379)

**Decided:** Validate `YYYY-MM-DD` dates in `ArxivSearchParams`, emit `submittedDate:[YYYYMMDDTTTT TO YYYYMMDDTTTT]` in `_build_search_query()`, and include both in the cache key.

**Rejected:** Client-side date filtering after fetch, which wastes arXiv result slots.
