from odoo import _, models
from odoo.exceptions import ValidationError


class ResPartner(models.Model):
    _inherit = "res.partner"

    def action_open_wahy_customer(self):
        self.ensure_one()
        self.check_access("read")
        customers = self.env["wahy.family"].with_context(active_test=False)
        customer = customers.search([("partner_id", "=", self.id)], limit=1)
        action = {
            "type": "ir.actions.act_window", "name": _("Wahy Customer"),
            "res_model": customers._name, "views": [(False, "form")],
        }
        if customer:
            action["res_id"] = customer.id
        else:
            customers.check_access("create")
            action["context"] = {"default_partner_id": self.id}
        return action

    def write(self, vals):
        changes = {"name", "email", "active", "type"}.intersection(vals)
        if not self or not changes:
            return super().write(vals)
        self.check_access("write")
        customers = self.env["wahy.family"].sudo().with_context(active_test=False).search(
            [("partner_id", "in", self.ids)]
        )
        name_removed = "name" in vals and not (vals["name"] or "").strip()
        type_changed = "type" in vals and vals["type"] != "contact"
        if customers and (name_removed or type_changed):
            raise ValidationError(_("A Wahy customer must remain a named Odoo Contact."))
        previous = {customer.id: customer.email for customer in customers} if "email" in vals else {}
        result = super().write(vals)
        if "name" in vals:
            students = customers.with_context(active_test=False).child_ids
            students._sync_contact_name()
        if {"email", "active"}.intersection(vals):
            customers.filtered(lambda customer: (
                not customer.partner_id.active or customer.id in previous and customer.email != previous[customer.id]
            ))._cancel_pending_contact_mail()
        return result
