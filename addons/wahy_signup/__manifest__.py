{
    "name": "Wahy Sign-up",
    "summary": "English sign-up form that ends with a free trial request: one family record, held trial times, "
               "staff approval, chat links and campaign source",
    "version": "20.0.1.3.5",
    "category": "Wahy",
    "license": "LGPL-3",
    "author": "Wahy Academy",
    "depends": ["website", "wahy_inbox_agents", "wahy_marketing_intelligence", "wahy_geo", "phone_validation",
                "utm", "wahy_billing"],
    "data": [
        "security/ir.access.csv",
        "data/data.xml",
        "data/options.xml",
        "views/backend.xml",
        "views/both_times.xml",
        "views/pages.xml",
    ],
    "assets": {
        "web.assets_tests": [
            "wahy_signup/static/tests/tours/*.js",
        ],
        "web.assets_frontend": [
            "wahy_signup/static/src/signup.css",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
}
