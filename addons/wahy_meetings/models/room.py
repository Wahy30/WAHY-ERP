from odoo import fields, models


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
