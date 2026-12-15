"""Venastine's benchmark runner: a Harbor agent adapter and a report layer.

See bench/README.md. Every module here but `agent` is standard library
only and runs on the harness's own Python, so the main suite tests it;
`agent` imports Harbor, which needs Python 3.12+.
"""
