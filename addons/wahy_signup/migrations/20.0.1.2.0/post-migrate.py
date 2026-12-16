"""20.0.1.2.0: levels and the memorised question follow the subject. Give each subject the academy teaches its
starting levels and question; everything stays editable in Odoo."""
from odoo import SUPERUSER_ID, api

from odoo.addons.wahy_signup import seed_subject_levels


def migrate(cr, version):
    seed_subject_levels(api.Environment(cr, SUPERUSER_ID, {}))
