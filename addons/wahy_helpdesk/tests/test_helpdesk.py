from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestWahyHelpdesk(TransactionCase):
    def test_ticket_from_lesson_links_everything(self):
        family = self.env["wahy.family"].create({"name": "Complaint family"})
        child = self.env["wahy.child"].create({"name": "Complaint student", "family_id": family.id})
        teacher = self.env["wahy.teacher"].create({"name": "Complaint teacher"})
        sub = self.env["wahy.subscription"].create({
            "name": "Plan", "child_id": child.id, "teacher_id": teacher.id, "start_date": "2026-01-01",
            "timezone": "UTC"})
        lesson = self.env["wahy.session"].create({
            "name": "Lesson", "kind": "lesson", "subscription_id": sub.id, "child_id": child.id,
            "teacher_id": teacher.id, "duration_minutes": 30, "starts_at": "2026-01-05 09:00:00"})
        action = lesson.action_open_complaints()
        form = Form(self.env["om.helpdesk.ticket"].with_context(action["context"]))
        form.name = "Teacher came late"
        ticket = form.save()
        self.assertEqual((ticket.wahy_family_id, ticket.wahy_child_id, ticket.wahy_subscription_id,
                          ticket.wahy_teacher_id), (family, child, sub, teacher))
        for record in (family, child, sub, lesson, teacher):
            record.invalidate_recordset(["complaint_count"])
            self.assertEqual(record.complaint_count, 1)
