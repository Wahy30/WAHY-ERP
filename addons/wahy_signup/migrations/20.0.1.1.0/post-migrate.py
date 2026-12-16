"""20.0.1.1.0: the form's choices now live in Odoo. Offer Odoo's usual sources, and carry the old fixed reading
levels and "heard from" answers over to the new records on registrations already saved."""
from odoo import SUPERUSER_ID, api

from odoo.addons.wahy_signup import seed_form_sources

OLD_HEARD = {"facebook": "utm.utm_source_facebook", "instagram": "utm.utm_source_instagram",
             "google": "utm.utm_source_google", "youtube": "utm.utm_source_youtube",
             "tiktok": "wahy_signup.source_tiktok", "friend": "wahy_signup.source_friend",
             "other": "wahy_signup.source_other"}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    seed_form_sources(env)
    Level = env["wahy.reading.level"].with_context(active_test=False)
    for line in env["wahy.signup.student"].search([("level", "!=", False), ("level_id", "=", False)]):
        line.level_id = Level.search([("code", "=", line.level)], limit=1)
    for signup in env["wahy.signup"].search([("heard_from", "!=", False), ("heard_source_id", "=", False)]):
        source = env.ref(OLD_HEARD.get(signup.heard_from, ""), raise_if_not_found=False)
        if source:
            signup.heard_source_id = source
