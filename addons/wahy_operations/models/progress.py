from markupsafe import Markup

from odoo import _, api, fields, models, tools
from odoo.exceptions import AccessError, UserError


class WahyProgress(models.Model):
    _name = "wahy.progress"
    _description = "Wahy Progress Report"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "month desc, id desc"

    name = fields.Char(required=True)
    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy reference must be unique.")

    subscription_id = fields.Many2one("wahy.subscription", required=True, ondelete="restrict", index=True)
    child_id = fields.Many2one(related="subscription_id.child_id", store=True, index=True)
    teacher_id = fields.Many2one("wahy.teacher", required=True, index=True, ondelete="restrict")
    teacher_user_id = fields.Many2one(related="teacher_id.user_id", store=True, index=True, groups=False)
    current = fields.Boolean(default=True, required=True, copy=False)
    version = fields.Integer(default=1, required=True, copy=False)
    supersedes_id = fields.Many2one("wahy.progress", ondelete="restrict", copy=False)
    correction_reason = fields.Text(copy=False)
    legacy_delivery_state = fields.Selection([("sent", "Sent"), ("failed", "Failed")], copy=False,
                                             readonly=True, groups="base.group_system")
    delivery_mail_id = fields.Many2one("mail.mail", readonly=True, copy=False, ondelete="restrict", index=True, groups="base.group_system")
    delivery_state = fields.Selection(
        [("not_sent", "Not Sent"), ("queued", "Queued"), ("sent", "Sent"), ("failed", "Failed")],
        compute="_compute_delivery_state",
    )
    month = fields.Date(required=True, help="Use the first day of the reporting month.")
    rating = fields.Integer(required=True, default=3)
    memorized_from = fields.Char()
    memorized_to = fields.Char()
    surah_completed = fields.Boolean()
    teacher_notes = fields.Text()
    support_points = fields.Text()
    next_month_plan = fields.Text()
    state = fields.Selection([("draft", "Draft"), ("approved", "Approved")], required=True, default="draft", tracking=True)

    _valid_rating = models.Constraint("CHECK(rating BETWEEN 1 AND 5)", "A rating must be between one and five.")
    _month_start = models.Constraint("CHECK(EXTRACT(DAY FROM month) = 1)", "Use the first day of the reporting month.")
    _unique_month = models.Constraint(
        "UNIQUE(subscription_id, month, version)", "This report revision already exists."
    )
    _current_month = models.UniqueIndex(
        "(subscription_id, month) WHERE current IS TRUE", "A report already exists for this subscription and month."
    )

    _teacher_editable = {
        "memorized_from", "memorized_to", "rating", "surah_completed",
        "teacher_notes", "support_points", "next_month_plan",
    }
    _workflow_fields = {
        "teacher_id", "teacher_user_id", "current", "version", "supersedes_id", "correction_reason",
        "delivery_mail_id", "legacy_delivery_state", "state",
    }

    @api.model_create_multi
    def create(self, vals_list):
        if "default_teacher_user_id" in self.env.context:
            raise AccessError(_("Teacher access is derived from the linked teacher."))
        vals_list = [dict(vals) for vals in vals_list]
        for vals in vals_list:
            if self._workflow_fields.intersection(vals):
                raise AccessError(_("Use the report workflow to set its status and revision."))
            subscription = self.env["wahy.subscription"].browse(vals.get("subscription_id") or self.env.context.get("default_subscription_id"))
            subscription.check_access("read")
            vals.update(teacher_id=subscription.teacher_id.id, state="draft", current=True, version=1,
                        supersedes_id=False, correction_reason=False)
        # Keep workflow defaults out of RPC context without writing a field that
        # only technical administrators can access.
        workflow_defaults = {f"default_{field}" for field in self._workflow_fields}
        context = {key: value for key, value in self.env.context.items() if key not in workflow_defaults}
        return super(WahyProgress, self.with_context(context)).create(vals_list)

    def write(self, vals):
        if self._workflow_fields.intersection(vals):
            raise AccessError(_("Use the report workflow to set its status and revision."))
        if any(report.state != "draft" or not report.current for report in self):
            raise UserError(_("Approved and replaced progress reports cannot be edited."))
        if "subscription_id" in vals and any(report.subscription_id.id != vals["subscription_id"] for report in self):
            raise UserError(_("Start a new report to use a different subscription."))
        if not self.env.su and not self.env["wahy.subscription"]._wahy_staff_can_edit() and set(vals) - self._teacher_editable:
            raise AccessError(_("Teachers can edit only the content of their own draft reports."))
        return super().write(vals)

    def _check_review_access(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env["wahy.subscription"]._wahy_staff_can_edit():
            raise AccessError(_("Only academy staff can review or deliver progress reports."))

    def _open_form(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": _("Progress Report"),
            "res_model": self._name, "views": [(False, "form")], "res_id": self.id,
        }

    def action_approve(self):
        self._check_review_access()
        if self.state != "draft" or not self.current:
            raise UserError(_("Only the current draft can be approved."))
        return super().write({"state": "approved"})

    def action_open_correction(self):
        self._check_review_access()
        return {
            "type": "ir.actions.act_window", "name": _("Correct Progress Report"),
            "res_model": "wahy.progress.correction", "views": [(False, "form")],
            "context": {"default_report_id": self.id}, "target": "new",
        }

    def _create_correction(self, reason):
        self._check_review_access()
        if self.state != "approved" or not self.current or not reason.strip():
            raise UserError(_("Enter a reason to correct the current approved report."))
        if self.delivery_state == "queued":
            raise UserError(_("Wait for the pending email before correcting this report."))
        revision = {field: self[field] for field in self._teacher_editable}
        revision.update(name=self.name, subscription_id=self.subscription_id.id, month=self.month,
                        teacher_id=self.teacher_id.id, version=self.version + 1,
                        supersedes_id=self.id, correction_reason=reason.strip(), state="draft", current=True)
        super().write({"current": False})
        self.flush_recordset(["current"])
        return super().create(revision)

    @api.model
    def _import_legacy_revision(self, vals):
        if not self.env.su:
            raise AccessError(_("Legacy report revisions can only be restored by the database operator."))
        return super().create(vals)

    @api.depends("delivery_mail_id.state", "legacy_delivery_state")
    def _compute_delivery_state(self):
        for report in self:
            state = report.sudo().delivery_mail_id.state
            report.delivery_state = {
                "outgoing": "queued", "sent": "sent", "exception": "failed", "cancel": "failed",
            }.get(state, report.sudo().legacy_delivery_state or "not_sent")

    def action_queue_email(self):
        self._check_review_access()
        if self.state != "approved" or not self.current:
            raise UserError(_("Only the current approved report can be sent."))
        family = self.subscription_id.family_id
        address = tools.email_normalize(family.email or "", strict=True)
        if not address or family._contact_is_blocked("email", address):
            raise UserError(_("An active family with a valid email and permission to contact is required."))
        if self.delivery_state in ("queued", "sent"):
            raise UserError(_("This report has already been queued or sent."))
        report = self.with_context(lang="ar_001" if family.language == "ar" else "en_US")
        translate = report.env._
        body = Markup("<p>%s</p>") % translate(
            "Progress report for %(student)s • %(month)s",
            student=report.child_id.name, month=report.month.strftime("%Y-%m"),
        )
        for label, value in (
            (translate("Rating"), report.rating),
            (translate("Memorized From"), report.memorized_from),
            (translate("Memorized To"), report.memorized_to),
            (translate("Surah Completed"), translate("Yes") if report.surah_completed else translate("No")),
            (translate("Support Points"), report.support_points),
            (translate("Next Month Plan"), report.next_month_plan),
        ):
            if value:
                body += Markup("<p><strong>%s</strong><br/>%s</p>") % (label, value)
        if not self.env.company.email_formatted:
            raise UserError(_("Set the academy's sender email in Odoo before sending reports."))
        mail = self.env["mail.mail"].sudo().with_context({}).create({
            "subject": translate("Academy Progress Report"),
            "email_from": self.env.company.email_formatted,
            "email_to": address,
            "body_html": body,
            "auto_delete": False,
        })
        super(WahyProgress, self.sudo().with_context({})).write({"delivery_mail_id": mail.id})
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo()._trigger()
        return True


class WahyProgressCorrection(models.TransientModel):
    _name = "wahy.progress.correction"
    _description = "Wahy Progress Report Correction"

    report_id = fields.Many2one("wahy.progress", required=True, ondelete="cascade")
    reason = fields.Text(required=True)

    def action_create_revision(self):
        self.ensure_one()
        return self.report_id._create_correction(self.reason)._open_form()
