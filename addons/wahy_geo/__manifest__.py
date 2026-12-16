{
    "name": "Wahy: State time zones",
    "summary": "Which IANA time zones each state or province uses, managed from Contacts > Localization",
    "version": "20.0.1.0.0",
    "category": "Hidden",
    "license": "LGPL-3",
    "author": "Wahy Academy",
    # Only Odoo's own contacts data: any Wahy module (sign-up, families, teachers, scheduling) can build on this.
    "depends": ["contacts"],
    "data": [
        "security/ir.access.csv",
        "data/us_state_timezones.xml",
        "views/state_timezone_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
}
