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
