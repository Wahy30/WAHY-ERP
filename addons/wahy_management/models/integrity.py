"""Data integrity rules for Wahy people.

New or edited records may not reuse the phone or email of another active
family or teacher, so the same person is not entered twice. Records that
lessons, subscriptions or invoices depend on are archived, never deleted.
Existing duplicates are reported by the audit and are not touched here.
"""
from odoo import _, api, models
from odoo.exceptions import UserError, ValidationError

from .people_links import _digits


def _clash(records, field, label):
    model = records.with_context(active_test=True)
    for record in records.filtered("active"):
        value = record[field]
        if not value:
            continue
        if field == "phone":
            key = _digits(value)
            if not key:
                continue
            others = model.search_fetch([("id", "!=", record.id), ("phone", "!=", False)], ["phone"])
            others = others.filtered(lambda r: _digits(r.phone) == key)
        else:
            others = model.search([("id", "!=", record.id), (field, "=ilike", value.strip())])
        if others:
            raise ValidationError(_("%(label)s %(value)s is already used by %(name)s. Open that record instead of "
                                    "creating a second one.", label=label, value=value, name=others[0].display_name))


class WahyFamily(models.Model):
    _inherit = "wahy.family"

    @api.constrains("phone", "email", "active")
    def _check_unique_contact_details(self):
        _clash(self, "phone", _("The phone"))
        _clash(self, "email", _("The email"))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_history(self):
        if self.env["wahy.child"].with_context(active_test=False).search_count(
                [("family_id", "in", self.ids)], limit=1):
            raise UserError(_("This family has students. Archive it instead of deleting it."))


class WahyTeacher(models.Model):
    _inherit = "wahy.teacher"

    @api.constrains("phone", "email", "active")
    def _check_unique_contact_details(self):
        _clash(self, "phone", _("The phone"))
        _clash(self, "email", _("The email"))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_history(self):
        domain = [("teacher_id", "in", self.ids)]
        if any(self.env[model].sudo().with_context(active_test=False).search_count(domain, limit=1)
               for model in ("wahy.subscription", "wahy.session", "wahy.progress", "wahy.teacher.adjustment")):
            raise UserError(_("This teacher has lessons or records. Archive the teacher instead of deleting."))


class WahyChild(models.Model):
    _inherit = "wahy.child"

    @api.ondelete(at_uninstall=False)
    def _unlink_except_history(self):
        if self._has_academic_activity():
            raise UserError(_("This student has subscriptions or lessons. Archive the student instead of deleting."))


class WahySubscription(models.Model):
    _inherit = "wahy.subscription"

    @api.ondelete(at_uninstall=False)
    def _unlink_except_history(self):
        if self.env["wahy.session"].sudo().search_count(
                [("subscription_id", "in", self.ids), ("state", "!=", "scheduled")], limit=1):
            raise UserError(_("This subscription has recorded lessons. Stop it instead of deleting it."))
        if "wahy_subscription_id" in self.env["account.move.line"]._fields and \
                self.env["account.move.line"].sudo().search_count([("wahy_subscription_id", "in", self.ids)], limit=1):
            raise UserError(_("This subscription has invoices. Stop it instead of deleting it."))
