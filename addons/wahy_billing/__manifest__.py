{
    "name": "Wahy Academy Billing",
    "version": "20.0.1.2.0",
    "author": "Wahy",
    "category": "Education",
    "depends": ["wahy_operations", "account"],
    "data": [
        "security/ir.access.csv",
        "views/billing.xml",
    ],
    "post_init_hook": "post_init_hook",
    "license": "Other proprietary",
    "installable": True,
}
