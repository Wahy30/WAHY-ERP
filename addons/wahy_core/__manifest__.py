{
    "name": "Wahy Core",
    "author": "Wahy",
    "version": "20.0.1.1.0",
    "category": "Education",
    "depends": ["base", "mail"],
    "data": ["security/roles.xml", "data/branding.xml", "views/menu.xml", "views/branding.xml"],
    "license": "Other proprietary",
    "installable": True,
    "assets": {
        "web._assets_primary_variables": [("before", "web/static/src/scss/primary_variables.scss", "wahy_core/static/src/scss/brand_variables.scss")],
        "web.assets_backend": [
            "wahy_core/static/src/scss/user_menu.scss",
            "wahy_core/static/src/scss/wahy_theme.scss",
            "wahy_core/static/src/launcher/launcher.js",
            "wahy_core/static/src/launcher/launcher.xml",
            "wahy_core/static/src/launcher/launcher.scss",
        ],
    },
}
