from odoo import SUPERUSER_ID, api
from odoo.addons.wahy_billing.packages import translate_monthly_packages


def migrate(cr, version):
    translate_monthly_packages(api.Environment(cr, SUPERUSER_ID, {}))
