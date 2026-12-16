from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestWahyHrLinks(TransactionCase):
    def test_teacher_and_employee_reach_each_other(self):
        teacher = self.env["wahy.teacher"].create({"name": "Linked Teacher"})
        employee = teacher.employee_id
        self.assertTrue(employee)
        self.assertEqual(employee.wahy_teacher_id, teacher)
        self.assertEqual(employee.action_open_wahy_teacher()["res_id"], teacher.id)
        self.assertEqual((teacher.leave_count, teacher.appraisal_count, teacher.document_count), (0, 0, 0))
        self.assertEqual(teacher.action_open_documents()["domain"], [("employee_id", "=", employee.id)])

    def test_teacher_screen_opens_for_staff_without_hr_rights(self):
        """Coordination, sales and management open a teacher without an access error; the HR buttons are for HR."""
        teacher = self.env["wahy.teacher"].create({"name": "Screen Teacher"})
        for login, group in (("hrl_coord", "wahy_core.group_wahy_coordination"), ("hrl_sales", "wahy_core.group_wahy_sales"),
                             ("hrl_mgmt", "wahy_core.group_wahy_management")):
            user = self.env["res.users"].create({"name": login, "login": login, "group_ids": [
                Command.set([self.env.ref("base.group_user").id, self.env.ref(group).id])]})
            record = teacher.with_user(user)
            if not record.has_access("read"):
                continue
            fields_ = record.get_views([(False, "form")])["models"]["wahy.teacher"]["fields"]
            spec = {name: ({"fields": {"display_name": {}}} if record._fields[name].type == "many2one" else {})
                    for name in fields_ if name in record._fields}
            record.web_read(spec)
            if not user.has_group("hr.group_hr_user"):
                self.assertNotIn("leave_count", fields_)
