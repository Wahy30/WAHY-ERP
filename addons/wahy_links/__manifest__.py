{
    "name": "Wahy Links",
    "summary": "One place for the buttons that link Wahy records together: subjects, packages, lessons, "
               "trials, registrations and trial requests open each other with counts. Also the Packages screen and a chat "
               "top bar that fits at 100% zoom.",
    "version": "20.0.1.1.0",
    "category": "Wahy",
    "license": "LGPL-3",
    "author": "Wahy Academy",
    "depends": ["wahy_management", "wahy_signup"],
    "data": [
        "security/ir.access.csv",
        "views/links.xml",
        "views/packages.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "wahy_links/static/src/chatter_topbar.scss",
            "wahy_links/static/src/chatter_topbar.js",
        ],
    },
    "installable": True,
}
