from odoo import fields, models

from .common import (
    PARAM_FAMILY_NOTICE_HOURS, PARAM_LATE_GRACE, PARAM_LATE_RATE, PARAM_MISSED_REPORT_AMOUNT,
    PARAM_REPORT_DEADLINE_DAY, PARAM_TEACHER_ABSENCE_AMOUNT,
)


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    wahy_late_rate_per_minute = fields.Float(
        string="Deduction per Late Minute", config_parameter=PARAM_LATE_RATE,
        help="Amount deducted for each minute a teacher starts late, after the grace period.")
    wahy_late_grace_minutes = fields.Integer(
        string="Grace Minutes", config_parameter=PARAM_LATE_GRACE, default=0,
        help="Minutes of delay allowed before a deduction applies.")
    wahy_teacher_absence_amount = fields.Float(
        string="Deduction per Teacher Absence", config_parameter=PARAM_TEACHER_ABSENCE_AMOUNT)
    wahy_missed_report_amount = fields.Float(
        string="Deduction per Missing Monthly Report", config_parameter=PARAM_MISSED_REPORT_AMOUNT)
    wahy_report_deadline_day = fields.Integer(
        string="Report Deadline (Day of Month)", config_parameter=PARAM_REPORT_DEADLINE_DAY, default=5,
        help="Reports for last month are due by this day of the current month.")
    wahy_family_notice_hours = fields.Integer(
        string="Family Cancellation Notice (Hours)", config_parameter=PARAM_FAMILY_NOTICE_HOURS, default=0,
        help="A family cancellation made at least this many hours ahead is added to the student's balance. "
             "Zero means family cancellations are not added automatically.")

    def action_wahy_link_people(self):
        from .people_links import link_existing_people
        link_existing_people(self.env)
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "sticky": False,
            "message": self.env._("Teachers, staff, families and students are linked to their contacts and employees."),
        }}
