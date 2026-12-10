{
    "name": "Wahy Academy Operations",
    "version": "20.0.2.0.0",
    "category": "Education",
    "depends": ["wahy_teachers", "base_import"],
    "data": [
        "security/ir.access.csv",
        "data/subjects.xml",
        "data/reminders.xml",
        "views/sales.xml",
        "views/education.xml",
        "views/reporting.xml",
        "views/settings.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "wahy_operations/static/src/dashboard/dashboard.js",
            "wahy_operations/static/src/dashboard/dashboard.xml",
        ],
    },
    "license": "Other proprietary",
    "installable": True,
    "application": True,
}
