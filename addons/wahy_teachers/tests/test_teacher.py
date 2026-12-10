import logging

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged

_logger = logging.getLogger(__name__)


@tagged("post_install", "-at_install")
class TestWahyTeacher(TransactionCase):
    def test_create_edit_archive_and_views(self):
        teachers = self.env["wahy.teacher"]
        teacher = teachers.create({"name": "Synthetic teacher", "max_weekly_minutes": 120})
        teacher.write({"max_weekly_minutes": 180})
        self.assertEqual(teacher.max_weekly_minutes, 180)
        self.assertEqual(teachers.search([("id", "=", teacher.id)]), teacher)
        self.assertTrue(teacher.message_ids)
        for name in ("list", "form", "search"):
            view = self.env.ref("wahy_teachers.view_wahy_teacher_" + name)
            self.assertEqual(view.model, "wahy.teacher")
        teacher.active = False
        self.assertFalse(teachers.search([("id", "=", teacher.id)]))
        self.assertEqual(teachers.with_context(active_test=False).search([("id", "=", teacher.id)]), teacher)
        _logger.info("WAHY_NATIVE_TEACHER_CRUD_OK")

    def test_reject_negative_limit(self):
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env["wahy.teacher"].create({"name": "Invalid synthetic teacher", "max_weekly_minutes": -1})
        _logger.info("WAHY_NATIVE_TEACHER_VALIDATION_OK")

    def test_public_user_denied(self):
        teachers = self.env["wahy.teacher"].with_user(self.env.ref("base.public_user"))
        with self.assertRaises(AccessError):
            teachers.search([])
        _logger.info("WAHY_NATIVE_TEACHER_ACCESS_OK")

    def test_role_access_boundary(self):
        """Real ORM checks, not visibility-only assertions."""
        teachers = self.env["wahy.teacher"]
        sample = teachers.create({"name": "Role test teacher", "max_weekly_minutes": 60})
        users = self.env["res.users"].with_context(no_reset_password=True)
        for role in ("owner", "management", "accountant", "marketing", "sales", "coordination", "teacher"):
            with self.subTest(role=role):
                group = self.env.ref("wahy_core.group_wahy_" + role)
                user = users.create({
                    "name": "Synthetic " + role,
                    "login": "wahy-role-test-" + role,
                    "group_ids": [(6, 0, [group.id])],
                })
                self.assertTrue(user.has_group("wahy_core.group_wahy_staff"))
                self.assertTrue(user.has_group("base.group_user"))
                self.assertFalse(user.has_group("base.group_system"))
                self.assertFalse(user.has_group("base.group_erp_manager"))
                scoped = teachers.with_user(user)
                if role in ("owner", "management"):
                    self.assertEqual(scoped.browse(sample.id).name, "Role test teacher")
                    record = scoped.create({"name": "Synthetic " + role})
                    record.write({"max_weekly_minutes": 90})
                    self.assertEqual(record.max_weekly_minutes, 90)
                    with self.assertRaises(AccessError), self.env.cr.savepoint():
                        record.unlink()
                else:
                    if "wahy.session" in self.env and role in ("sales", "coordination"):
                        self.assertIn(sample.id, scoped.search([("id", "=", sample.id)]).ids)
                        self.assertEqual(scoped.browse(sample.id).read(["name"])[0]["name"], sample.name)
                    else:
                        with self.assertRaises(AccessError), self.env.cr.savepoint():
                            scoped.search([])
                        with self.assertRaises(AccessError), self.env.cr.savepoint():
                            scoped.browse(sample.id).read(["name"])
                    with self.assertRaises(AccessError), self.env.cr.savepoint():
                        scoped.create({"name": "Unauthorized"})
                    with self.assertRaises(AccessError), self.env.cr.savepoint():
                        scoped.browse(sample.id).write({"max_weekly_minutes": 999})
        self.assertEqual(sample.max_weekly_minutes, 60)
        _logger.info("WAHY_ROLE_BOUNDARY_OK")
