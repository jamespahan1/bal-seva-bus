def register_blueprints(app):
    from . import (accounts, admin, approvals, auth, bulk, dashboard, driver, driver_ops, expenses, feeadmin, files, fuel,
                   masters, payments, reports, students)
    for module in (auth, dashboard, masters, students, payments, approvals, reports, bulk, driver, driver_ops, admin,
                   files, fuel, expenses, accounts, feeadmin):
        app.register_blueprint(module.bp)
