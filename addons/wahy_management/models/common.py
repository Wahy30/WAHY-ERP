from odoo import fields

EDUCATION_GROUPS = (
    "base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,"
    "wahy_core.group_wahy_coordination"
)
FINANCE_GROUPS = (
    "base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,"
    "wahy_core.group_wahy_accountant"
)

PARAM_LATE_RATE = "wahy_management.late_rate_per_minute"
PARAM_LATE_GRACE = "wahy_management.late_grace_minutes"
PARAM_MISSED_REPORT_AMOUNT = "wahy_management.missed_report_amount"
PARAM_REPORT_DEADLINE_DAY = "wahy_management.report_deadline_day"
PARAM_TEACHER_ABSENCE_AMOUNT = "wahy_management.teacher_absence_amount"
PARAM_FAMILY_NOTICE_HOURS = "wahy_management.family_notice_hours"


def get_param(env, key, default=0.0):
    try:
        return env["ir.config_parameter"].sudo().get_float(key, default)
    except (TypeError, ValueError):
        return default


def month_start(value):
    return fields.Date.start_of(value, "month") if value else False


def window_action(env, name, model, records=None, domain=None, context=None, views=("list", "form")):
    action = {
        "type": "ir.actions.act_window",
        "name": name,
        "res_model": model,
        "views": [(False, view) for view in views],
        "domain": domain if domain is not None else [("id", "in", records.ids if records is not None else [])],
        "context": context or {},
    }
    if records is not None and domain is None and len(records) == 1:
        action.update(views=[(False, "form")], res_id=records.id)
    return action
