"""Built-in reference rows (accounts, payment modes, expense categories, message templates).

The services also create these lazily on first use, which is fine for one user but races when two
requests arrive at once on an empty database (unique-constraint errors on PostgreSQL). Production runs
`flask seed-defaults` at start-up so they always exist before the first request.
"""
from ..extensions import db


def seed_defaults():
    from . import expenses, ledger
    from . import whatsapp
    ledger.ensure_accounts()
    ledger.ensure_modes()
    expenses.ensure_categories()
    whatsapp.ensure_templates()
    db.session.commit()
