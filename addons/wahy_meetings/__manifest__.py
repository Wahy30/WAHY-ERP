{
    "name": "Wahy Lesson Meetings",
    "summary": "Zoom or Google Meet link for each lesson, and attendance read from the meeting",
    "version": "20.0.1.1.0",
    "author": "Wahy",
    "license": "LGPL-3",
    "category": "Education",
    "depends": ["wahy_management", "odoo_zoom_meet_integration", "odoo_google_meet_integration"],
    "data": [
        "security/ir.access.csv",
        "data/cron.xml",
        "views/event.xml",
        "views/session.xml",
        "views/company.xml",
    ],
    "installable": True,
}
