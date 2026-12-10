{
    "name": "Wahy Academy Operations",
    "version": "20.0.3.0.2",
    "category": "Education",
    "depends": ["wahy_teachers", "base_import", "contacts"],
    "data": [
        "security/ir.access.csv",
        "data/subjects.xml",
        "data/reminders.xml",
        "views/sales.xml",
        "views/contact.xml",
        "views/education.xml",
        "views/reporting.xml",
        "views/settings.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "wahy_operations/static/src/dashboard/dashboard.js",
            "wahy_operations/static/src/dashboard/dashboard.xml",
            "wahy_operations/static/src/dashboard/dashboard.scss",
        ],
    },
    "license": "Other proprietary",
    "installable": True,
    "application": True,
}
