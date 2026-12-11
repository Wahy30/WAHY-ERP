from odoo.tests import TransactionCase, tagged

from odoo.addons.wahy_management.models.people_links import link_existing_people


@tagged("post_install", "-at_install")
class TestPeopleLinks(TransactionCase):
    def test_new_teacher_gets_employee_and_contact(self):
        teacher = self.env["wahy.teacher"].create({"name": "Teacher Link", "email": "link@example.com"})
        self.assertTrue(teacher.employee_id)
        self.assertEqual(teacher.partner_id, teacher.employee_id.work_contact_id)
        self.assertEqual(teacher.partner_id.email, "link@example.com")
        teacher.name = "Teacher Renamed"
        self.assertEqual(teacher.employee_id.name, "Teacher Renamed")
        self.assertEqual(teacher.partner_id.name, "Teacher Renamed")

    def test_existing_employee_is_reused_by_email(self):
        employee = self.env["hr.employee"].create({"name": "Old Record", "work_email": "same@example.com"})
        teacher = self.env["wahy.teacher"].create({"name": "Same Person", "email": "same@example.com"})
        self.assertEqual(teacher.employee_id, employee)

    def test_family_contact_and_student_contact(self):
        family = self.env["wahy.family"].create({"name": "Link Family"})
        self.assertGreater(family.partner_id.customer_rank, 0)
        student = self.env["wahy.child"].create({"name": "Link Kid", "family_id": family.id})
        self.assertEqual(student.contact_id.parent_id, family.partner_id)
        other = self.env["wahy.family"].create({"name": "Other Family"})
        card = student.contact_id
        student.family_id = other
        self.assertEqual(student.contact_id, card)
        self.assertEqual(card.parent_id, other.partner_id)

    def test_staff_user_gets_employee_and_link_step_is_repeatable(self):
        plain = self.env["res.users"].create({"name": "No Role", "login": "no_role_link"})
        self.assertFalse(plain.employee_ids)
        user = self.env["res.users"].create({
            "name": "Coordinator Link", "login": "coord_link",
            "group_ids": [(4, self.env.ref("wahy_core.group_wahy_coordination").id)],
        })
        self.assertEqual(len(user.employee_ids), 1)
        employee = user.employee_ids
        user.write({"group_ids": [(3, self.env.ref("wahy_core.group_wahy_coordination").id)]})
        self.assertFalse(employee.active)
        user.write({"group_ids": [(4, self.env.ref("wahy_core.group_wahy_coordination").id)]})
        self.assertTrue(employee.active)
        self.assertEqual(user.with_context(active_test=False).employee_ids, employee)
        teachers = self.env["wahy.teacher"].with_context(wahy_skip_people_links=True).create(
            [{"name": "Old Teacher"}])
        self.assertFalse(teachers.employee_id)
        link_existing_people(self.env)
        employee = teachers.employee_id
        link_existing_people(self.env)
        self.assertTrue(employee)
        self.assertEqual(teachers.employee_id, employee)
        self.assertEqual(len(user.employee_ids), 1)

    def test_duplicate_phone_is_rejected_and_history_is_protected(self):
        from odoo.exceptions import UserError, ValidationError
        self.env["wahy.family"].create({"name": "Phone One", "phone": "+20 100 555 1234"})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env["wahy.family"].create({"name": "Phone Two", "phone": "01005551234"})
        family = self.env["wahy.family"].create({"name": "With Kid"})
        self.env["wahy.child"].create({"name": "Kid", "family_id": family.id})
        with self.assertRaises(UserError), self.env.cr.savepoint():
            family.unlink()
