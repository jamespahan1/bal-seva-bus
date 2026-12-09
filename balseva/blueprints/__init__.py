def register_blueprints(app):
    from . import (accounts, admin, approvals, auth, bulk, dashboard, driver, driver_ops, expenses, feeadmin, files, fuel,
                   masters, payments, reports, students, whatsapp, push_pwa, ai)
    for module in (auth, dashboard, masters, students, payments, approvals, reports, bulk, driver, driver_ops, admin,
                   files, fuel, expenses, accounts, feeadmin, whatsapp, push_pwa, ai):
        app.register_blueprint(module.bp)
    app.register_blueprint(whatsapp.hook)
    app.register_blueprint(push_pwa.root)
    from . import prefs
    app.register_blueprint(prefs.bp)
    from . import sessions
    app.register_blueprint(sessions.bp)
    from . import documents, maintenance
    app.register_blueprint(documents.bp)
    app.register_blueprint(maintenance.bp)
    from . import notifications
    app.register_blueprint(notifications.bp)
