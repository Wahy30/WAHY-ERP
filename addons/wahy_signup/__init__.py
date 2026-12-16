from . import models
from . import controllers

# Odoo's own marketing sources first offered under "How did you hear about us?" (Facebook, Instagram, Google,
# YouTube). Set once, at install or on the update that adds the switch, so later changes in Odoo are kept.
FORM_SOURCES = ("utm.utm_source_facebook", "utm.utm_source_instagram", "utm.utm_source_google",
                "utm.utm_source_youtube")


def seed_form_sources(env):
    for order, xmlid in enumerate(FORM_SOURCES, start=1):
        source = env.ref(xmlid, raise_if_not_found=False)
        if source and not source.wahy_signup_visible:
            source.write({"wahy_signup_visible": True, "wahy_signup_sequence": order * 10})


def post_init_hook(env):
    seed_form_sources(env)
