"""Buttons that link Wahy records to each other.

Every link reads an existing field, so nothing is stored twice. To add a
link: a count field computed with ``_wahy_count`` and an ``action_wahy_*``
method that calls ``_wahy_open``, then a button in views/links.xml.
"""
from odoo import api, fields, models, _
from odoo.addons.wahy_management.models.common import window_action

SALES_GROUPS = ("base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,"
                "wahy_core.group_wahy_sales")
SUBJECT_GROUPS = ("base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,"
                  "wahy_core.group_wahy_coordination")


class WahyLinkMixin(models.AbstractModel):
    _name = "wahy.link.mixin"
    _description = "Wahy record links"

    def _wahy_count(self, model, field, domain=()):
        """Count records of ``model`` whose ``field`` points at each record."""
        counts = dict.fromkeys(self.ids, 0)
        if self.ids and self.env[model].has_access("read"):
            groups = self.env[model]._read_group([(field, "in", self.ids)] + list(domain), [field], ["__count"])
            for record, count in groups:
                counts[record.id] = count
        return counts

    def _wahy_open(self, name, model, field, domain=(), context=None, views=("list", "form")):
        self.ensure_one()
        return window_action(self.env, name, model, domain=[(field, "=", self.id)] + list(domain),
                             context=context or {}, views=views)


class WahySubject(models.Model):
    _name = "wahy.subject"
    _inherit = ["wahy.subject", "wahy.link.mixin"]

    wahy_subscription_count = fields.Integer(compute="_compute_wahy_links", groups=SUBJECT_GROUPS)
    wahy_lesson_count = fields.Integer(compute="_compute_wahy_links", groups=SUBJECT_GROUPS)
    wahy_trial_count = fields.Integer(compute="_compute_wahy_links", groups=SUBJECT_GROUPS)
    wahy_teacher_count = fields.Integer(compute="_compute_wahy_links", groups=SUBJECT_GROUPS)
    wahy_request_count = fields.Integer(compute="_compute_wahy_links", groups=SALES_GROUPS)
    wahy_signup_count = fields.Integer(compute="_compute_wahy_links", groups=SALES_GROUPS)

    def _compute_wahy_links(self):
        subs = self._wahy_count("wahy.subscription", "subject_id")
        lessons = self._wahy_count("wahy.session", "subject_id", [("kind", "=", "lesson")])
        trials = self._wahy_count("wahy.session", "subject_id", [("kind", "=", "trial")])
        requests = self._wahy_count("wahy.agent.booking.request", "subject_id")
        signups = self._wahy_count("wahy.signup.student", "subject_id")
        teachers = dict.fromkeys(self.ids, 0)
        if self.ids and self.env["wahy.teacher"].has_access("read"):
            for subject_ids, count in self.env["wahy.teacher"]._read_group(
                    [("subject_ids", "in", self.ids)], ["subject_ids"], ["__count"]):
                if subject_ids.id in teachers:
                    teachers[subject_ids.id] = count
        for subject in self:
            subject.wahy_subscription_count = subs.get(subject.id, 0)
            subject.wahy_lesson_count = lessons.get(subject.id, 0)
            subject.wahy_trial_count = trials.get(subject.id, 0)
            subject.wahy_request_count = requests.get(subject.id, 0)
            subject.wahy_signup_count = signups.get(subject.id, 0)
            subject.wahy_teacher_count = teachers.get(subject.id, 0)

    def action_wahy_subscriptions(self):
        return self._wahy_open(_("Subscriptions"), "wahy.subscription", "subject_id",
                               context={"default_subject_id": self.id})

    def action_wahy_lessons(self):
        return self._wahy_open(_("Lessons"), "wahy.session", "subject_id", [("kind", "=", "lesson")],
                               context={"create": False}, views=("list", "calendar", "form"))

    def action_wahy_trials(self):
        return self._wahy_open(_("Trials"), "wahy.session", "subject_id", [("kind", "=", "trial")],
                               context={"create": False}, views=("list", "calendar", "form"))

    def action_wahy_teachers(self):
        return self._wahy_open(_("Teachers"), "wahy.teacher", "subject_ids", context={"create": False})

    def action_wahy_requests(self):
        return self._wahy_open(_("Trial Requests"), "wahy.agent.booking.request", "subject_id",
                               context={"create": False})

    def action_wahy_signups(self):
        signups = self.env["wahy.signup.student"].search([("subject_id", "=", self.id)]).signup_id
        return window_action(self.env, _("Registrations"), "wahy.signup",
                             domain=[("id", "in", signups.ids)], context={"create": False})


class WahyBillingPackage(models.Model):
    _name = "wahy.billing.package"
    _inherit = ["wahy.billing.package", "wahy.link.mixin"]

    wahy_subscription_count = fields.Integer(compute="_compute_wahy_links")
    # Invoices use the package's service product and its price. A new package gets its own service product,
    # and the price typed here is kept on that product, so the price has one home.
    product_id = fields.Many2one(required=False)
    wahy_list_price = fields.Float(string="Monthly price", compute="_compute_wahy_list_price",
                                   inverse="_inverse_wahy_list_price")

    @api.depends("product_id.list_price")
    def _compute_wahy_list_price(self):
        for package in self:
            package.wahy_list_price = package.product_id.list_price

    def _inverse_wahy_list_price(self):
        self.check_access("write")
        for package in self:
            if package.product_id:
                package.product_id.sudo().list_price = package.wahy_list_price

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("product_id"):
                vals["product_id"] = self.env["product.product"].sudo().create({
                    "name": vals.get("name") or _("Package"), "type": "service", "sale_ok": True,
                    "list_price": vals.get("wahy_list_price") or 0.0}).id
        return super().create(vals_list)

    def _compute_wahy_links(self):
        subs = self._wahy_count("wahy.subscription", "billing_package_id")
        for package in self:
            package.wahy_subscription_count = subs.get(package.id, 0)

    def action_wahy_subscriptions(self):
        return self._wahy_open(_("Subscriptions"), "wahy.subscription", "billing_package_id",
                               context={"create": False})


class WahySession(models.Model):
    _inherit = "wahy.session"

    wahy_request_ids = fields.One2many("wahy.agent.booking.request", "session_id", string="Trial requests")
    subject_id = fields.Many2one(
        "wahy.subject", string="Subject", compute="_compute_subject_id", store=True, readonly=False, index=True,
        help="A lesson reads it from its subscription. A trial takes it from the trial request it was booked "
             "from; an older trial with no request can have it set by hand.")

    @api.depends("subscription_id.subject_id", "wahy_request_ids.subject_id")
    def _compute_subject_id(self):
        for session in self:
            if session.subscription_id:
                session.subject_id = session.subscription_id.subject_id
            elif session.sudo().wahy_request_ids.subject_id:
                session.subject_id = session.sudo().wahy_request_ids.subject_id[:1]
            else:
                session.subject_id = session.subject_id

    def action_wahy_requests(self):
        self.ensure_one()
        return window_action(self.env, _("Trial Requests"), "wahy.agent.booking.request",
                             domain=[("session_id", "=", self.id)], context={"create": False})


class WahyFamily(models.Model):
    _name = "wahy.family"
    _inherit = ["wahy.family", "wahy.link.mixin"]

    wahy_trial_count = fields.Integer(compute="_compute_wahy_links")
    wahy_request_count = fields.Integer(compute="_compute_wahy_links", groups=SALES_GROUPS)
    wahy_signup_count = fields.Integer(compute="_compute_wahy_links", groups=SALES_GROUPS)

    def _compute_wahy_links(self):
        trials = self._wahy_count("wahy.session", "family_id", [("kind", "=", "trial")])
        requests = self._wahy_count("wahy.agent.booking.request", "family_id")
        signups = self._wahy_count("wahy.signup", "family_id")
        for family in self:
            family.wahy_trial_count = trials.get(family.id, 0)
            family.wahy_request_count = requests.get(family.id, 0)
            family.wahy_signup_count = signups.get(family.id, 0)

    def action_wahy_trials(self):
        return self._wahy_open(_("Trials"), "wahy.session", "family_id", [("kind", "=", "trial")],
                               context={"create": False}, views=("list", "calendar", "form"))

    def action_wahy_requests(self):
        return self._wahy_open(_("Trial Requests"), "wahy.agent.booking.request", "family_id",
                               context={"create": False})

    def action_wahy_signups(self):
        return self._wahy_open(_("Registrations"), "wahy.signup", "family_id", context={"create": False})


class WahyChild(models.Model):
    _name = "wahy.child"
    _inherit = ["wahy.child", "wahy.link.mixin"]

    wahy_trial_count = fields.Integer(compute="_compute_wahy_links")
    wahy_request_count = fields.Integer(compute="_compute_wahy_links", groups=SALES_GROUPS)
    wahy_signup_count = fields.Integer(compute="_compute_wahy_links", groups=SALES_GROUPS)

    def _compute_wahy_links(self):
        trials = self._wahy_count("wahy.session", "child_id", [("kind", "=", "trial")])
        requests = self._wahy_count("wahy.agent.booking.request", "child_id")
        lines = self._wahy_count("wahy.signup.student", "child_id")
        for child in self:
            child.wahy_trial_count = trials.get(child.id, 0)
            child.wahy_request_count = requests.get(child.id, 0)
            child.wahy_signup_count = lines.get(child.id, 0)

    def action_wahy_trials(self):
        return self._wahy_open(_("Trials"), "wahy.session", "child_id", [("kind", "=", "trial")],
                               context={"create": False}, views=("list", "calendar", "form"))

    def action_wahy_requests(self):
        return self._wahy_open(_("Trial Requests"), "wahy.agent.booking.request", "child_id",
                               context={"create": False})

    def action_wahy_signups(self):
        self.ensure_one()
        signups = self.env["wahy.signup.student"].search([("child_id", "=", self.id)]).signup_id
        return window_action(self.env, _("Registrations"), "wahy.signup",
                             domain=[("id", "in", signups.ids)], context={"create": False})


class WahyTeacher(models.Model):
    _name = "wahy.teacher"
    _inherit = ["wahy.teacher", "wahy.link.mixin"]

    wahy_trial_count = fields.Integer(compute="_compute_wahy_links")
    wahy_request_count = fields.Integer(compute="_compute_wahy_links", groups=SALES_GROUPS)

    def _compute_wahy_links(self):
        trials = self._wahy_count("wahy.session", "teacher_id", [("kind", "=", "trial")])
        requests = self._wahy_count("wahy.agent.booking.request", "teacher_id")
        for teacher in self:
            teacher.wahy_trial_count = trials.get(teacher.id, 0)
            teacher.wahy_request_count = requests.get(teacher.id, 0)

    def action_wahy_trials(self):
        return self._wahy_open(_("Trials"), "wahy.session", "teacher_id", [("kind", "=", "trial")],
                               context={"create": False}, views=("list", "calendar", "form"))

    def action_wahy_requests(self):
        return self._wahy_open(_("Trial Requests"), "wahy.agent.booking.request", "teacher_id",
                               context={"create": False})


class WahySignup(models.Model):
    _inherit = "wahy.signup"

    wahy_request_count = fields.Integer(compute="_compute_wahy_links")
    wahy_trial_count = fields.Integer(compute="_compute_wahy_links")

    @api.depends("student_ids.request_id", "student_ids.request_id.session_id")
    def _compute_wahy_links(self):
        for signup in self:
            requests = signup.student_ids.request_id
            signup.wahy_request_count = len(requests)
            signup.wahy_trial_count = len(requests.session_id)

    def action_wahy_family(self):
        self.ensure_one()
        return window_action(self.env, _("Family"), "wahy.family", records=self.family_id)

    def action_wahy_requests(self):
        self.ensure_one()
        return window_action(self.env, _("Trial Requests"), "wahy.agent.booking.request",
                             domain=[("id", "in", self.student_ids.request_id.ids)], context={"create": False})

    def action_wahy_trials(self):
        self.ensure_one()
        return window_action(self.env, _("Trials"), "wahy.session",
                             domain=[("id", "in", self.student_ids.request_id.session_id.ids)],
                             context={"create": False})


class WahyBookingRequest(models.Model):
    _inherit = "wahy.agent.booking.request"

    def action_wahy_session(self):
        self.ensure_one()
        return window_action(self.env, _("Trial"), "wahy.session", records=self.session_id)

    def action_wahy_family(self):
        self.ensure_one()
        return window_action(self.env, _("Family"), "wahy.family", records=self.family_id)

    def action_wahy_child(self):
        self.ensure_one()
        return window_action(self.env, _("Student"), "wahy.child", records=self.child_id)
