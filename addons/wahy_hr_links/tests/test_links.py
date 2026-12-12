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
