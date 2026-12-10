from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


PIPELINE_STAGES = [
    ("new_conversation", "New Conversation"),
    ("qualified", "Qualified"),
    ("trial_booked", "Trial Booked"),
    ("trial_attended", "Trial Attended"),
    ("offer_sent", "Offer Sent"),
    ("subscribed_unpaid", "Subscribed, Awaiting Payment"),
    ("legacy_enrolled", "Previously Enrolled (Imported)"),
    ("lost", "Lost"),
    ("disqualified", "Disqualified"),
]
CLOSURE_REASONS = {
    "lost": [
        ("price", "Price"), ("schedule", "Schedule"), ("not_serious", "Not Serious"),
        ("competitor", "Competitor"), ("no_response", "No Response"),
        ("unsupported_request", "Unsupported Request"), ("other", "Other"),
    ],
    "disqualified": [
        ("out_of_market", "Out of Market"), ("ad_message_only", "Ad Message Only"),
        ("not_a_customer", "Not a Customer"), ("abusive_spam", "Abuse or Spam"),
    ],
}


class WahyFamily(models.Model):
    _name = "wahy.family"
    _description = "Wahy Family"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name, id"

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    legacy_ref = fields.Char(string="Legacy Reference", copy=False, index=True)
    email = fields.Char()
    phone = fields.Char()
    country_id = fields.Many2one("res.country")
    timezone = fields.Selection(selection="_get_contact_timezones")

    @api.model
    def _get_contact_timezones(self):
        return self.env["res.partner"]._fields["tz"]._description_selection(self.env)
    language = fields.Selection([("ar", "Arabic"), ("en", "English")])
    owner_id = fields.Many2one("res.users", domain=[("share", "=", False)], tracking=True)
    stage = fields.Selection(PIPELINE_STAGES, default="new_conversation", required=True, tracking=True)
    closure_reason = fields.Selection(CLOSURE_REASONS["lost"] + CLOSURE_REASONS["disqualified"], tracking=True)
    marketing_opt_out = fields.Boolean(tracking=True)
    contact_opt_out = fields.Boolean(tracking=True)
    child_ids = fields.One2many("wahy.child", "family_id")
    notes = fields.Text()

    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy family reference must be unique.")

    def write(self, vals):
        delivery_fields = {"active", "email", "contact_opt_out"}
        if not delivery_fields.intersection(vals):
            return super().write(vals)
        families = self.sudo()
        old_addresses = {family.id: family.email for family in families}
        result = super().write(vals)
        changed = families.filtered(lambda family: (
            not family.active or family.contact_opt_out or family.email != old_addresses[family.id]
        ))
        mails = self.env["wahy.progress"].sudo().search([
            ("subscription_id.family_id", "in", changed.ids),
            ("delivery_mail_id.state", "=", "outgoing"),
        ]).delivery_mail_id
        mails.write({"state": "cancel"})
        self.env["wahy.trial.email"]._cancel_pending([("trial_id.family_id", "in", changed.ids)])
        return result

    def _contact_is_blocked(self, kind, value):
        self.ensure_one()
        return (not self.active or self.contact_opt_out
                or self.env["wahy.contact.suppression"]._is_blocked(kind, value))

    @api.constrains("stage", "closure_reason")
    def _check_closure_reason(self):
        for family in self:
            allowed_reasons = dict(CLOSURE_REASONS.get(family.stage, []))
            if allowed_reasons and family.closure_reason not in allowed_reasons:
                raise ValidationError(_("Choose a closure reason for the selected sales stage."))
            if not allowed_reasons and family.closure_reason:
                raise ValidationError(_("Clear the closure reason when reopening the family."))


class WahyChild(models.Model):
    _name = "wahy.child"
    _description = "Wahy Student"
    _order = "name, id"

    name = fields.Char(required=True)
    family_id = fields.Many2one("wahy.family", required=True, ondelete="restrict", index=True)
    active = fields.Boolean(default=True)
    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    birth_date = fields.Date()
    notes = fields.Text()

    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy student reference must be unique.")


class WahyFollowup(models.Model):
    _name = "wahy.followup"
    _description = "Wahy Follow-up Task"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "due_date, id"

    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy reference must be unique.")

    name = fields.Char(required=True, tracking=True)
    scope = fields.Selection(
        [("family", "Family"), ("teacher", "Teacher"), ("system", "Academy")],
        required=True, default="family",
    )
    family_id = fields.Many2one("wahy.family", ondelete="restrict", index=True)
    teacher_id = fields.Many2one("wahy.teacher", ondelete="restrict", index=True)
    assignee_id = fields.Many2one("res.users", domain=[("share", "=", False)], tracking=True)
    due_date = fields.Date(tracking=True)
    state = fields.Selection(
        [("open", "Open"), ("done", "Done"), ("cancelled", "Cancelled")],
        required=True, default="open", tracking=True,
    )
    description = fields.Text()

    _scope_target = models.Constraint(
        """CHECK(
            (scope = 'family' AND family_id IS NOT NULL AND teacher_id IS NULL)
            OR (scope = 'teacher' AND teacher_id IS NOT NULL AND family_id IS NULL)
            OR (scope = 'system' AND family_id IS NULL AND teacher_id IS NULL)
        )""",
        "Select a family or teacher matching the task scope.",
    )


class WahyConversation(models.Model):
    _name = "wahy.conversation"
    _description = "Wahy Conversation"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "occurred_at desc, id desc"

    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy reference must be unique.")

    name = fields.Char(required=True)
    family_id = fields.Many2one("wahy.family", required=True, ondelete="restrict", index=True)
    occurred_at = fields.Datetime(required=True, default=fields.Datetime.now)
    channel = fields.Selection(
        [("whatsapp", "WhatsApp"), ("instagram", "Instagram"), ("messenger", "Messenger"), ("other", "Other")],
        required=True, default="whatsapp",
    )
    direction = fields.Selection([("in", "Incoming"), ("out", "Outgoing")], required=True)
    body = fields.Text(required=True)


class WahyBroadcast(models.Model):
    _name = "wahy.broadcast"
    _description = "Wahy Broadcast Draft"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(required=True, tracking=True)
    stage = fields.Selection(PIPELINE_STAGES, string="Audience Sales Stage", required=True, tracking=True)
    body = fields.Text(string="Draft Message", required=True, tracking=False)
    recipient_count = fields.Integer(compute="_compute_recipient_count")
    active = fields.Boolean(default=True, tracking=True)

    def _recipient_domain(self):
        self.ensure_one()
        return [("stage", "=", self.stage), ("phone", "!=", False), ("marketing_opt_out", "=", False), ("contact_opt_out", "=", False)]

    @api.depends("stage")
    def _compute_recipient_count(self):
        families = self.env["wahy.family"]
        for draft in self:
            draft.recipient_count = families.search_count(draft._recipient_domain()) if draft.stage else 0

    def action_preview_audience(self):
        self.ensure_one()
        self.check_access("read")
        return {
            "type": "ir.actions.act_window",
            "name": _("Draft Audience"),
            "res_model": "wahy.family",
            "views": [(False, "list"), (False, "form")],
            "domain": self._recipient_domain(),
            "context": {"create": False},
        }
