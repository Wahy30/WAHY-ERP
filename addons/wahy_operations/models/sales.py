from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


CONTACT_FIELDS = {
    "name": "name", "email": "email", "phone": "phone",
    "country_id": "country_id", "timezone": "tz",
}
CUSTOMER_GROUPS = (
    "base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,"
    "wahy_core.group_wahy_sales,wahy_core.group_wahy_coordination"
)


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
    _description = "Wahy Customer"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name, id"

    partner_id = fields.Many2one("res.partner", string="Odoo Contact", required=True, ondelete="restrict", copy=False,
                                 domain="[('type', '=', 'contact')]")
    owns_partner = fields.Boolean(readonly=True, copy=False)
    name = fields.Char(related="partner_id.name", required=True, store=True, precompute=True, readonly=False, copy=True)
    email = fields.Char(related="partner_id.email", store=True, readonly=False, copy=True)
    phone = fields.Char(related="partner_id.phone", store=True, readonly=False, copy=True)
    country_id = fields.Many2one(related="partner_id.country_id", store=True, readonly=False, copy=True)
    timezone = fields.Selection(related="partner_id.tz", store=True, readonly=False, copy=True)
    active = fields.Boolean(default=True, tracking=True)
    legacy_ref = fields.Char(string="Legacy Reference", copy=False, index=True)
    language = fields.Selection([("ar", "Arabic"), ("en", "English")])
    owner_id = fields.Many2one("res.users", domain=[("share", "=", False)], tracking=True)
    stage = fields.Selection(PIPELINE_STAGES, default="new_conversation", required=True, tracking=True)
    closure_reason = fields.Selection(CLOSURE_REASONS["lost"] + CLOSURE_REASONS["disqualified"], tracking=True)
    marketing_opt_out = fields.Boolean(tracking=True)
    contact_opt_out = fields.Boolean(tracking=True)
    child_ids = fields.One2many("wahy.child", "family_id")
    notes = fields.Text()

    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy family reference must be unique.")

    _unique_partner = models.Constraint(
        "UNIQUE(partner_id)", "This Odoo Contact already has a Wahy customer profile."
    )

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        defaults = self.default_get(["partner_id", *CONTACT_FIELDS])
        contacts = self.env["res.partner"]
        prepared = []
        new_contact_values = []
        new_profiles = []
        for values in vals_list:
            vals = dict(values)
            data = {field: vals.pop(field, defaults.get(field)) for field in CONTACT_FIELDS}
            partner_id = vals.get("partner_id", defaults.get("partner_id"))
            vals["owns_partner"] = not bool(partner_id)
            if partner_id:
                partner = contacts.browse(partner_id).exists()
                partner.check_access("read")
                if not partner or not partner.active or partner.type != "contact" or not partner.name:
                    raise ValidationError(_("Choose an active Odoo Contact with a name."))
                vals["partner_id"] = partner.id
            else:
                if not (data["name"] or "").strip():
                    raise ValidationError(_("Enter a customer name or select an Odoo Contact."))
                new_profiles.append(vals)
                new_contact_values.append({
                    "type": "contact",
                    **{target: data[field] or False for field, target in CONTACT_FIELDS.items()},
                })
            prepared.append(vals)
        if new_contact_values:
            # Sales can create a customer within its Wahy permissions. The native
            # Contacts permission is still required to edit separately owned contacts.
            new_contacts = contacts.sudo().with_context({}).create(new_contact_values)
            for vals, partner in zip(new_profiles, new_contacts, strict=True):
                vals["partner_id"] = partner.id
        contact_defaults = {f"default_{field}" for field in CONTACT_FIELDS}
        clean_context = {key: value for key, value in self.env.context.items() if key not in contact_defaults}
        return super(WahyFamily, self.with_context(clean_context)).create(prepared)

    def write(self, vals):
        self.check_access("write")
        vals = dict(vals)
        if "owns_partner" in vals:
            raise AccessError(_("The customer contact ownership is maintained by Wahy."))
        if "partner_id" in vals:
            if any(customer.partner_id.id != vals["partner_id"] for customer in self):
                raise ValidationError(_("The Odoo Contact cannot be replaced on an existing customer."))
            vals.pop("partner_id")
        contact_vals = {target: vals.pop(field) for field, target in CONTACT_FIELDS.items() if field in vals}
        if contact_vals:
            linked = self.filtered(lambda customer: not customer.owns_partner).partner_id
            linked.write(contact_vals)
            (self.partner_id - linked).sudo().with_context({}).write(contact_vals)
        result = super().write(vals)
        if {"active", "contact_opt_out"}.intersection(vals):
            self.sudo().filtered(lambda customer: not customer.active or customer.contact_opt_out)._cancel_pending_contact_mail()
        return result

    def _cancel_pending_contact_mail(self):
        if not self:
            return
        mails = self.env["wahy.progress"].sudo().search([
            ("subscription_id.family_id", "in", self.ids),
            ("delivery_mail_id.state", "=", "outgoing"),
        ]).delivery_mail_id
        mails.write({"state": "cancel"})
        self.env["wahy.trial.email"]._cancel_pending([("trial_id.family_id", "in", self.ids)])

    def action_enroll_self(self):
        self.ensure_one()
        self.check_access("write")
        if not self.active or not self.partner_id.active:
            raise ValidationError(_("Activate the customer and their Odoo Contact before enrolling them."))
        students = self.env["wahy.child"].with_context(active_test=False)
        student = students.search([("family_id", "=", self.id), ("is_self_paying", "=", True)], limit=1)
        if not student:
            student = students.create({"family_id": self.id, "is_self_paying": True})
        return {
            "type": "ir.actions.act_window", "name": _("Student"),
            "res_model": students._name, "views": [(False, "form")], "res_id": student.id,
        }

    def _contact_is_blocked(self, kind, value):
        self.ensure_one()
        return (not self.active or not self.partner_id.active or self.contact_opt_out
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
    family_id = fields.Many2one("wahy.family", string="Paying Customer", required=True, ondelete="restrict", index=True)
    is_self_paying = fields.Boolean(string="Customer Is the Student", readonly=True, copy=False)
    student_partner_id = fields.Many2one("res.partner", string="Student Contact", compute="_compute_student_partner",
                                         groups=CUSTOMER_GROUPS)
    active = fields.Boolean(default=True)
    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    birth_date = fields.Date()
    notes = fields.Text()

    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy student reference must be unique.")


    _single_self_student = models.UniqueIndex(
        "(family_id) WHERE is_self_paying IS TRUE", "This customer is already enrolled as a student."
    )

    @api.depends("is_self_paying", "family_id.partner_id")
    def _compute_student_partner(self):
        for student in self:
            student.student_partner_id = student.family_id.partner_id if student.is_self_paying else False

    @api.model_create_multi
    def create(self, vals_list):
        defaults = self.default_get(["family_id", "is_self_paying"])
        prepared = [dict(values) for values in vals_list]
        for vals in prepared:
            if vals.get("is_self_paying", defaults.get("is_self_paying")):
                customer = self.env["wahy.family"].browse(vals.get("family_id", defaults.get("family_id")))
                customer.check_access("write")
                if not customer or not customer.active or not customer.partner_id.active:
                    raise ValidationError(_("Choose an active paying customer for self-enrollment."))
                vals["name"] = customer.name
        return super().create(prepared)

    def write(self, vals):
        self.check_access("write")
        if "is_self_paying" in vals and any(student.is_self_paying != vals["is_self_paying"] for student in self):
            raise ValidationError(_("Enroll the customer from the customer profile to create their own student record."))
        own = self.filtered("is_self_paying")
        if "name" in vals and any(student.name != vals["name"] for student in own):
            raise ValidationError(_("Change this student's name on their Odoo Contact."))
        if "family_id" in vals:
            changing = self.filtered(lambda student: student.family_id.id != vals["family_id"])
            if changing & own or changing._has_academic_activity():
                raise ValidationError(_("The paying customer cannot change after self-enrollment or recorded activity."))
        return super().write(vals)

    def _has_academic_activity(self):
        if not self:
            return False
        domain = [("child_id", "in", self.ids)]
        return any(self.env[model].sudo().search_count(domain, limit=1)
                   for model in ("wahy.subscription", "wahy.session"))

    def _sync_contact_name(self):
        for student in self.filtered("is_self_paying"):
            super(WahyChild, student).write({"name": student.family_id.name})


class WahyFollowup(models.Model):
    _name = "wahy.followup"
    _description = "Wahy Follow-up Task"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "due_date, id"

    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy reference must be unique.")

    name = fields.Char(required=True, tracking=True)
    scope = fields.Selection(
        [("family", "Customer"), ("teacher", "Teacher"), ("system", "Academy")],
        required=True, default="family",
    )
    family_id = fields.Many2one("wahy.family", string="Customer", ondelete="restrict", index=True)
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
    family_id = fields.Many2one("wahy.family", string="Customer", required=True, ondelete="restrict", index=True)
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
