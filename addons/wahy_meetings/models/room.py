from odoo import _, api, fields, models

from odoo.addons.wahy_management.models.common import window_action


class WahyZoomRoom(models.Model):
    _name = "wahy.zoom.room"
    _description = "Zoom Lesson Room"
    _order = "sequence, id"

    name = fields.Char(string="Room", required=True)
    zoom_user = fields.Char(string="Zoom User Email", required=True,
                            help="A licensed user in the academy's Zoom account. Each room can hold one lesson "
                                 "at a time, so add as many rooms as the most lessons that run together.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    note = fields.Char(string="Note")


class DiscussChannel(models.Model):
    """An Odoo meeting room linked to one subscription, with everything around it."""
    _inherit = "discuss.channel"

    wahy_subscription_id = fields.Many2one("wahy.subscription", string="Subscription", index="btree_not_null",
                                           readonly=True, copy=False, ondelete="set null")
    wahy_child_id = fields.Many2one(related="wahy_subscription_id.child_id", string="Student")
    wahy_family_id = fields.Many2one(related="wahy_subscription_id.child_id.family_id", string="Family")
    wahy_teacher_id = fields.Many2one(related="wahy_subscription_id.teacher_id", string="Teacher")
    wahy_session_ids = fields.One2many("wahy.session", "meeting_channel_id", string="Lessons")
    wahy_event_ids = fields.One2many("wahy.meeting.event", "channel_id", string="Join and Leave Times")
    wahy_current_session_id = fields.Many2one("wahy.session", string="Current or Next Lesson",
                                              compute="_compute_wahy_current_session")
    wahy_session_count = fields.Integer(compute="_compute_wahy_counts")
    wahy_student_link = fields.Char(string="Student's Link", compute="_compute_wahy_student_link")

    def _compute_wahy_student_link(self):
        base = (self.env["ir.config_parameter"].sudo().get_str("web.base.url") or "").rstrip("/")
        for channel in self:
            channel.wahy_student_link = base + channel.invitation_url if channel.invitation_url else False
    wahy_event_count = fields.Integer(compute="_compute_wahy_counts")

    def _compute_wahy_current_session(self):
        now = fields.Datetime.now()
        for channel in self:
            lessons = channel.sudo().wahy_session_ids.filtered(lambda s: s.state not in ("cancelled", "rescheduled"))
            running = lessons.filtered(lambda s: s.starts_at <= now <= (s.ends_at or s.starts_at))
            upcoming = lessons.filtered(lambda s: s.starts_at > now).sorted("starts_at")
            past = lessons.filtered(lambda s: s.starts_at < now).sorted("starts_at", reverse=True)
            channel.wahy_current_session_id = (running or upcoming or past)[:1]

    def _compute_wahy_counts(self):
        for channel in self:
            channel.wahy_session_count = len(channel.sudo().wahy_session_ids)
            channel.wahy_event_count = len(channel.sudo().wahy_event_ids)

    def _store_channel_fields(self, res):
        super()._store_channel_fields(res)
        if res.is_for_internal_users():
            res.attr("wahy_lesson_room", lambda channel: bool(channel.sudo().wahy_subscription_id))

    def action_wahy_open_room(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": _("Lesson Room"), "res_model": "discuss.channel",
            "res_id": self.id, "views": [(self.env.ref("wahy_meetings.view_lesson_room_form").id, "form")],
            "target": "current",
        }

    def action_wahy_open_current(self):
        self.ensure_one()
        return window_action(self.env, _("Lesson"), "wahy.session", self.wahy_current_session_id)

    def action_wahy_open_lessons(self):
        self.ensure_one()
        return window_action(self.env, _("Lessons"), "wahy.session", domain=[("meeting_channel_id", "=", self.id)])

    def action_wahy_open_events(self):
        self.ensure_one()
        return window_action(self.env, _("Join and Leave Times"), "wahy.meeting.event",
                             domain=[("channel_id", "=", self.id)])

    def action_wahy_open_subscription(self):
        self.ensure_one()
        return window_action(self.env, _("Subscription"), "wahy.subscription", self.wahy_subscription_id)

    def action_wahy_open_student(self):
        self.ensure_one()
        return window_action(self.env, _("Student"), "wahy.child", self.wahy_child_id)

    def action_wahy_open_family(self):
        self.ensure_one()
        return window_action(self.env, _("Family"), "wahy.family", self.wahy_family_id)

    def action_wahy_open_teacher(self):
        self.ensure_one()
        return window_action(self.env, _("Teacher"), "wahy.teacher", self.wahy_teacher_id)

    @api.model
    def _wahy_open_in_discuss(self, channel):
        return {"type": "ir.actions.client", "tag": "mail.action_discuss",
                "context": {"active_id": channel.id}, "params": {"active_id": channel.id}}


class WahyMeetingLinksMixin(models.AbstractModel):
    """Join and leave times reachable from the subscription, the teacher and the student."""
    _name = "wahy.meeting.links"
    _description = "Meeting Links"
    _meeting_event_field = None

    meeting_event_count = fields.Integer(compute="_compute_meeting_event_count", string="Join and Leave")

    def _compute_meeting_event_count(self):
        field = self._meeting_event_field
        counts = dict(self.env["wahy.meeting.event"].sudo()._read_group(
            [(field, "in", self.ids)], [field], ["__count"])) if self.ids else {}
        for record in self:
            record.meeting_event_count = counts.get(record, 0)

    def action_open_meeting_events(self):
        self.ensure_one()
        return window_action(self.env, _("Join and Leave Times"), "wahy.meeting.event",
                             domain=[(self._meeting_event_field, "=", self.id)])


class WahySubscriptionRoom(models.Model):
    _name = "wahy.subscription"
    _inherit = ["wahy.subscription", "wahy.meeting.links"]
    _meeting_event_field = "subscription_id"

    def action_open_meeting_room_links(self):
        self.ensure_one()
        return self.meeting_channel_id.action_wahy_open_room()


class WahyTeacherRoom(models.Model):
    _name = "wahy.teacher"
    _inherit = ["wahy.teacher", "wahy.meeting.links"]
    _meeting_event_field = "teacher_id"


class WahyChildRoom(models.Model):
    _name = "wahy.child"
    _inherit = ["wahy.child", "wahy.meeting.links"]
    _meeting_event_field = "child_id"
