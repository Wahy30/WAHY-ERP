{
    "name": "Wahy Sign-up",
    "summary": "English sign-up form that ends with a free trial request: one family record, held trial times, "
               "staff approval, chat links and campaign source",
    "version": "20.0.1.0.0",
    "category": "Wahy",
    "license": "LGPL-3",
    "author": "Wahy Academy",
    "depends": ["website", "wahy_inbox_agents", "wahy_marketing_intelligence"],
    "data": [
        "security/ir.access.csv",
        "data/data.xml",
        "views/backend.xml",
        "views/pages.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "wahy_signup/static/src/signup.css",
            "wahy_signup/static/src/signup.js",
        ],
    },
    "installable": True,
}
