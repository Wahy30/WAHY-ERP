"""Trial-time numbers kept in Wahy settings, not in the code.

Trial length and the minimum notice apply everywhere a trial is offered or checked (the form and the chat), so the
chat and the form keep offering the same times. How far ahead the form looks and how many times it shows apply to
the form. A missing or out-of-range value falls back to the old fixed number, so nothing breaks if a field is cleared.
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

PARAM_TRIAL_MINUTES = "wahy_signup.trial_minutes"
PARAM_TRIAL_NOTICE = "wahy_signup.trial_notice_hours"
PARAM_TRIAL_DAYS = "wahy_signup.trial_days"
PARAM_TRIAL_RECOMMENDED = "wahy_signup.trial_recommended"
PARAM_TRIAL_OTHER = "wahy_signup.trial_other"
PARAM_TRIAL_PER_DAY = "wahy_signup.trial_per_day"

# key: (default, lowest allowed, highest allowed)
TRIAL_SETTINGS = {
    PARAM_TRIAL_MINUTES: (30, 15, 180),
    PARAM_TRIAL_NOTICE: (3, 0, 72),
    PARAM_TRIAL_DAYS: (10, 1, 60),
    PARAM_TRIAL_RECOMMENDED: (8, 1, 30),
    PARAM_TRIAL_OTHER: (6, 0, 30),
    PARAM_TRIAL_PER_DAY: (2, 1, 24),
}


def trial_setting(env, key):
    default, low, high = TRIAL_SETTINGS[key]
    raw = env["ir.config_parameter"].sudo().get_str(key)
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return value if low <= value <= high else default


class TrialFinder(models.AbstractModel):
    _inherit = "wahy.trial.finder"

    @api.model
    def wahy_find(self, label, limit=6, days=7, minutes=None, subject=None, gender=None, per_teacher=2,
                  min_notice_hours=None, every=False):
        if minutes is None:
            minutes = trial_setting(self.env, PARAM_TRIAL_MINUTES)
        if min_notice_hours is None:
            min_notice_hours = trial_setting(self.env, PARAM_TRIAL_NOTICE)
        return super().wahy_find(label, limit=limit, days=days, minutes=minutes, subject=subject, gender=gender,
                                 per_teacher=per_teacher, min_notice_hours=min_notice_hours, every=every)

    @api.model
    def wahy_is_free(self, teacher, starts_at, minutes=None, subject=None, gender=None, min_notice_hours=None):
        if minutes is None:
            minutes = trial_setting(self.env, PARAM_TRIAL_MINUTES)
        if min_notice_hours is None:
            min_notice_hours = trial_setting(self.env, PARAM_TRIAL_NOTICE)
        return super().wahy_is_free(teacher, starts_at, minutes=minutes, subject=subject, gender=gender,
                                    min_notice_hours=min_notice_hours)


class Conversation(models.Model):
    _inherit = "wahy.conversation"

    def _wahy_trial_slots(self, limit=6, days=7, minutes=None, subject=None, gender=None):
        # The chat offers trials of the same length as the form.
        return super()._wahy_trial_slots(limit=limit, days=days,
                                         minutes=minutes or trial_setting(self.env, PARAM_TRIAL_MINUTES),
                                         subject=subject, gender=gender)


class BookingRequest(models.Model):
    _inherit = "wahy.agent.booking.request"

    minutes = fields.Integer(default=lambda self: trial_setting(self.env, PARAM_TRIAL_MINUTES))


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    wahy_trial_minutes = fields.Integer(string="مدة التجربة بالدقايق", config_parameter=PARAM_TRIAL_MINUTES,
                                        default=30)
    wahy_trial_notice_hours = fields.Integer(string="أقل وقت قبل ميعاد التجربة بالساعات",
                                             config_parameter=PARAM_TRIAL_NOTICE, default=3)
    wahy_trial_days = fields.Integer(string="الاستمارة بتدور كام يوم قدام", config_parameter=PARAM_TRIAL_DAYS,
                                     default=10)
    wahy_trial_recommended = fields.Integer(string="عدد المواعيد المقترحة", config_parameter=PARAM_TRIAL_RECOMMENDED,
                                            default=8)
    wahy_trial_other = fields.Integer(string="عدد المواعيد التانية", config_parameter=PARAM_TRIAL_OTHER, default=6)
    wahy_trial_per_day = fields.Integer(string="أقصى عدد مواعيد في اليوم", config_parameter=PARAM_TRIAL_PER_DAY,
                                        default=2)

    @api.constrains("wahy_trial_minutes", "wahy_trial_notice_hours", "wahy_trial_days", "wahy_trial_recommended",
                    "wahy_trial_other", "wahy_trial_per_day")
    def _check_wahy_trial_numbers(self):
        names = {"wahy_trial_minutes": PARAM_TRIAL_MINUTES, "wahy_trial_notice_hours": PARAM_TRIAL_NOTICE,
                 "wahy_trial_days": PARAM_TRIAL_DAYS, "wahy_trial_recommended": PARAM_TRIAL_RECOMMENDED,
                 "wahy_trial_other": PARAM_TRIAL_OTHER, "wahy_trial_per_day": PARAM_TRIAL_PER_DAY}
        for record in self:
            for field, key in names.items():
                _default, low, high = TRIAL_SETTINGS[key]
                value = record[field]
                if not low <= value <= high:
                    raise ValidationError("%s لازم يكون من %s لـ %s" % (record._fields[field].string, low, high))
