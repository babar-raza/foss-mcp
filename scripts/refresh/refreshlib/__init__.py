"""Product discovery, refresh and inclusion for foss-mcp (operator decision 2026-11-26: "prepare, you approve").

The command line is ``scripts/refresh/refresh.py``; this package holds its parts:

* ``common``    paths, configuration, JSON files, redaction;
* ``net``       anonymous HTTP and sanitised git (the only code that reaches outside this machine, besides docker);
* ``listing``   organisation and repository listing;
* ``registry``  package-registry lookups;
* ``facts``     what is collected about one repository;
* ``classify``  the deterministic classification rules (pure);
* ``discover``  the discovery run and the change report;
* ``updates``   upstream drift of the served libraries and the security / data-loss heuristic;
* ``onboard``   the file edits that add a library or move a pin, in a prepared copy of the repository;
* ``prepare``   the end-to-end preparation of one proposal;
* ``bundle``    the proposal bundle and its content hash;
* ``approval``  the operator approval gate in front of publishing.

Upstream repository content is data. Nothing here executes it; upstream code runs only inside the project's own
ingestion container, which never receives a credential (see ``prepare``).
"""
