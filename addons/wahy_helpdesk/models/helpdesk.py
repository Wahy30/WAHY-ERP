from odoo import _, api, fields, models


class HelpdeskTicket(models.Model):
    _inherit = "om.helpdesk.ticket"

    wahy_family_id = fields.Many2one("wahy.family", string="Family", index="btree_not_null", tracking=True,
                                     compute="_compute_wahy_family", store=True, readonly=False)
    wahy_child_id = fields.Many2one("wahy.child", string="Student", index="btree_not_null", tracking=True,
                                    domain="[('family_id', '=', wahy_family_id)]")
    wahy_subscription_id = fields.Many2one("wahy.subscription", string="Subscription", index="btree_not_null",
                                           tracking=True, domain="[('child_id', '=', wahy_child_id)]")
    wahy_session_id = fields.Many2one("wahy.session", string="Lesson", index="btree_not_null", tracking=True,
                                      domain="[('child_id', '=', wahy_child_id)]")
    wahy_teacher_id = fields.Many2one("wahy.teacher", string="Teacher", index="btree_not_null", tracking=True)

    @api.depends("partner_id")
    def _compute_wahy_family(self):
        families = self.env["wahy.family"].sudo().with_context(active_test=False)
        for ticket in self:
            partner = ticket.partner_id
            if not partner:
                continue
            family = families.search([("partner_id", "in", (partner | partner.parent_id).ids)], limit=1)
            if family:
                ticket.wahy_family_id = family

    @api.onchange("wahy_family_id")
    def _onchange_wahy_family(self):
        if self.wahy_family_id and self.partner_id != self.wahy_family_id.partner_id:
            self.partner_id = self.wahy_family_id.partner_id
        if self.wahy_child_id and self.wahy_child_id.family_id != self.wahy_family_id:
            self.wahy_child_id = False

    @api.onchange("wahy_child_id")
    def _onchange_wahy_child(self):
        if self.wahy_child_id:
            self.wahy_family_id = self.wahy_child_id.family_id
            teachers = self.wahy_child_id.active_teacher_ids
            if len(teachers) == 1 and not self.wahy_teacher_id:
                self.wahy_teacher_id = teachers
        if self.wahy_subscription_id.child_id != self.wahy_child_id:
            self.wahy_subscription_id = False
        if self.wahy_session_id.child_id != self.wahy_child_id:
            self.wahy_session_id = False

    @api.onchange("wahy_subscription_id")
    def _onchange_wahy_subscription(self):
        sub = self.wahy_subscription_id
        if sub:
            self.wahy_child_id = sub.child_id
            self.wahy_family_id = sub.child_id.family_id
            self.wahy_teacher_id = sub.teacher_id or self.wahy_teacher_id

    @api.onchange("wahy_session_id")
    def _onchange_wahy_session(self):
        lesson = self.wahy_session_id
        if lesson:
            self.wahy_child_id = lesson.child_id
            self.wahy_family_id = lesson.child_id.family_id
            self.wahy_subscription_id = lesson.subscription_id or self.wahy_subscription_id
            self.wahy_teacher_id = lesson.teacher_id or self.wahy_teacher_id


class WahyComplaintLinks(models.AbstractModel):
    """Complaint count and button for any academy record a ticket can point to."""
    _name = "wahy.complaint.links"
    _description = "Complaint Links"
    _complaint_field = None

    complaint_count = fields.Integer(compute="_compute_complaint_count", string="Complaints")

    def _compute_complaint_count(self):
        counts = dict(self.env["om.helpdesk.ticket"].sudo()._read_group(
            [(self._complaint_field, "in", self.ids)], [self._complaint_field], ["__count"])) if self.ids else {}
        for record in self:
            record.complaint_count = counts.get(record, 0)

    def _complaint_defaults(self):
        return {"default_" + self._complaint_field: self.id}

    def action_open_complaints(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": _("Complaints"), "res_model": "om.helpdesk.ticket",
            "views": [(False, "list"), (False, "form")],
            "domain": [(self._complaint_field, "=", self.id)],
            "context": self._complaint_defaults(),
        }


class WahyFamily(models.Model):
    _name = "wahy.family"
    _inherit = ["wahy.family", "wahy.complaint.links"]
    _complaint_field = "wahy_family_id"

    def _complaint_defaults(self):
        return dict(super()._complaint_defaults(), default_partner_id=self.partner_id.id)


class WahyChild(models.Model):
    _name = "wahy.child"
    _inherit = ["wahy.child", "wahy.complaint.links"]
    _complaint_field = "wahy_child_id"

    def _complaint_defaults(self):
        return dict(super()._complaint_defaults(), default_wahy_family_id=self.family_id.id,
                    default_partner_id=self.family_id.partner_id.id)


class WahySubscription(models.Model):
    _name = "wahy.subscription"
    _inherit = ["wahy.subscription", "wahy.complaint.links"]
    _complaint_field = "wahy_subscription_id"

    def _complaint_defaults(self):
        family = self.child_id.family_id
        return dict(super()._complaint_defaults(), default_wahy_child_id=self.child_id.id,
                    default_wahy_family_id=family.id, default_partner_id=family.partner_id.id,
                    default_wahy_teacher_id=self.teacher_id.id)


class WahySession(models.Model):
    _name = "wahy.session"
    _inherit = ["wahy.session", "wahy.complaint.links"]
    _complaint_field = "wahy_session_id"

    def _complaint_defaults(self):
        family = self.child_id.family_id
        return dict(super()._complaint_defaults(), default_wahy_child_id=self.child_id.id,
                    default_wahy_family_id=family.id, default_partner_id=family.partner_id.id,
                    default_wahy_subscription_id=self.subscription_id.id, default_wahy_teacher_id=self.teacher_id.id)


class WahyTeacher(models.Model):
    _name = "wahy.teacher"
    _inherit = ["wahy.teacher", "wahy.complaint.links"]
    _complaint_field = "wahy_teacher_id"
