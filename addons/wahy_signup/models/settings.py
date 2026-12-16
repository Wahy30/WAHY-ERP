from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    wahy_signup_closed = fields.Boolean(string="قفل استمارة التسجيل", config_parameter="wahy_signup.closed")
    wahy_signup_link_days = fields.Integer(string="صلاحية رابط الشات بالأيام", config_parameter="wahy_signup.link_days",
                                           default=7)
    wahy_signup_hold_hours = fields.Integer(string="مدة حجز الميعاد المؤقت بالساعات",
                                            config_parameter="wahy_signup.hold_hours", default=12)
    wahy_signup_rate_limit = fields.Integer(string="أقصى عدد استمارات في الساعة لنفس الجهاز أو الرقم",
                                            config_parameter="wahy_signup.rate_limit", default=5)
    wahy_signup_consent_text = fields.Char(string="نص موافقة ولي الأمر", config_parameter="wahy_signup.consent_text")
    wahy_signup_whatsapp_number = fields.Char(string="رقم واتساب وحي لزرار Continue on WhatsApp",
                                              config_parameter="wahy_signup.whatsapp_number")
