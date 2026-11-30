def register_blueprints(app):
    from . import (auth, dashboard, masters, students, payments, approvals, reports, bulk, driver, admin)
    for module in (auth, dashboard, masters, students, payments, approvals, reports, bulk, driver, admin):
        app.register_blueprint(module.bp)
