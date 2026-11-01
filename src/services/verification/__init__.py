"""Document verification (no-AI version). Contract: docs/document-verification.md.

    checks.py    - pure check functions (ISO 6346, fuzzy names, expiry, ...)
    rules.py     - pure auto-approval rules
    providers.py - external lookups (bank receipt, carrier BL), OFF by default
    service.py   - records, local checks, decisions, queue / detail / stats

Import the submodules directly (e.g. `from src.services.verification import service`); this
package module stays import-light so the pure modules can be used without the database.
"""
