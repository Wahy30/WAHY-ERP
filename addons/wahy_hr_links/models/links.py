from odoo import _, fields, models

from odoo.addons.wahy_management.models.common import window_action


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    wahy_teacher_id = fields.Many2one("wahy.teacher", string="Teacher Profile", compute="_compute_wahy_teacher")

    def _compute_wahy_teacher(self):
        teachers = self.env["wahy.teacher"].sudo().with_context(active_test=False).search(
            [("employee_id", "in", self.ids)])
        by_employee = {teacher.employee_id.id: teacher for teacher in teachers}
        for employee in self:
            employee.wahy_teacher_id = by_employee.get(employee.id, False)

    def action_open_wahy_teacher(self):
        self.ensure_one()
        return window_action(self.env, _("Teacher"), "wahy.teacher", self.wahy_teacher_id)


class WahyTeacher(models.Model):
    _inherit = "wahy.teacher"

    leave_count = fields.Integer(compute="_compute_hr_counts", string="Time Off")
    appraisal_count = fields.Integer(compute="_compute_hr_counts", string="Appraisals")
    document_count = fields.Integer(compute="_compute_hr_counts", string="Documents")

    def _hr_count(self, model):
        # The teacher's employee is HR data; read it as the system so the counts never stop a screen from opening.
        employees = self.sudo().employee_id
        return dict(self.env[model].sudo()._read_group(
            [("employee_id", "in", employees.ids)], ["employee_id"], ["__count"])) if employees else {}

    def _compute_hr_counts(self):
        leaves = self._hr_count("hr.leave")
        appraisals = self._hr_count("hr.appraisal")
        documents = self._hr_count("hr.employee.document")
        for teacher in self:
            employee = teacher.sudo().employee_id
            teacher.leave_count = leaves.get(employee, 0)
            teacher.appraisal_count = appraisals.get(employee, 0)
            teacher.document_count = documents.get(employee, 0)

    def _hr_action(self, name, model):
        self.ensure_one()
        return window_action(self.env, name, model, domain=[("employee_id", "=", self.employee_id.id)],
                             context={"default_employee_id": self.employee_id.id})

    def action_open_leaves(self):
        return self._hr_action(_("Time Off"), "hr.leave")

    def action_open_appraisals(self):
        return self._hr_action(_("Appraisals"), "hr.appraisal")

    def action_open_documents(self):
        return self._hr_action(_("Documents"), "hr.employee.document")
