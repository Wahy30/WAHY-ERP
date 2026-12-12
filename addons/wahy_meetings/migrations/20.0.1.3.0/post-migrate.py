from odoo import SUPERUSER_ID, api, fields


def migrate(cr, version):
    """Lesson rooms open straight into the call, and every upcoming lesson of a subscription uses its room."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    rooms = env["discuss.channel"].search([("wahy_subscription_id", "!=", False)])
    rooms.write({"default_display_mode": "video_full_screen"})
    Session = env["wahy.session"]
    for room in rooms:
        lessons = Session.search([
            ("subscription_id", "=", room.wahy_subscription_id.id), ("meeting_ref", "=", False),
            ("kind", "=", "lesson"), ("state", "in", ("scheduled", "booked")),
            ("starts_at", ">=", fields.Datetime.now()),
        ])
        for lesson in lessons:
            lesson._wahy_use_room(room)
        env["wahy.session"].search([("meeting_channel_id", "=", room.id)]).write({"join_url": room.wahy_student_link})
