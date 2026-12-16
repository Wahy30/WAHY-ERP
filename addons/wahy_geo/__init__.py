from . import models

# What some countries call their first-level divisions (ISO 3166-2 categories). Filled once at install and only
# where empty, so names changed later in Contacts > Localization > Countries are kept.
STATE_LABELS = {
    "US": "State", "CA": "Province or territory", "AU": "State or territory", "IN": "State", "MY": "State",
    "NG": "State", "EG": "Governorate", "SA": "Region", "AE": "Emirate", "GB": "County or area", "PK": "Province",
}


def post_init_hook(env):
    for country in env["res.country"].search([("code", "in", list(STATE_LABELS))]):
        if not country.wahy_state_label:
            country.wahy_state_label = STATE_LABELS[country.code]
