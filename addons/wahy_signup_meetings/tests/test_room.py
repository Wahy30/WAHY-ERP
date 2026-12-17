from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestRoomTimes(TransactionCase):
    def test_lessons_tab_shows_the_family_time(self):
        arch = self.env["discuss.channel"].get_view(
            self.env.ref("wahy_meetings.view_lesson_room_form").id, "form")["arch"]
        self.assertIn('name="family_when"', arch)
        self.assertIn("الميعاد بتوقيتك", arch)
