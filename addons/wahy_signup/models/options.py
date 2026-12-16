"""Choices the form offers, kept in Odoo so the academy can change them without a release.

- Reading levels: their own small list (nothing in the system held them before).
- How families heard of us: Odoo's own marketing sources (utm.source), flagged for the form.
- Subjects: the existing wahy.subject list, with a switch for whether new families can pick it.
"""
from odoo import fields, models


class ReadingLevel(models.Model):
    _name = "wahy.reading.level"
    _description = "Reading level offered on the sign-up form"
    _order = "sequence, id"

    name = fields.Char(string="Name shown", required=True, translate=True)
    code = fields.Char(string="Code", required=True, help="Kept on old registrations; don't change it once used.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    subject_ids = fields.Many2many("wahy.subject", "wahy_reading_level_subject_rel", "level_id", "subject_id",
                                   string="Subjects",
                                   help="The form shows this level only for these subjects. Empty: every subject.")

    def wahy_fits(self, subject):
        """True when this level may be picked for ``subject``."""
        self.ensure_one()
        return not self.subject_ids or subject in self.subject_ids

    _code_unique = models.Constraint("UNIQUE(code)", "This reading level code is already used.")


class UtmSource(models.Model):
    _inherit = "utm.source"

    wahy_signup_visible = fields.Boolean(string="On the sign-up form",
                                         help="Offer it under 'How did you hear about us?'.")
    wahy_signup_sequence = fields.Integer(string="Order on the form", default=10)
    wahy_signup_detail = fields.Boolean(string="Ask where exactly",
                                        help="Show a box for the family to say more, like for 'Other'.")


class Subject(models.Model):
    _inherit = "wahy.subject"

    wahy_signup_visible = fields.Boolean(string="On the sign-up form", default=True,
                                         help="New families can choose it. Turning it off keeps it on existing "
                                              "students and lessons.")
    wahy_signup_memorized_label = fields.Char(
        string="Ask what's memorised", translate=True,
        help="The question the form asks about what the student has memorised, like 'Already memorised "
             "(optional)'. Empty: the form doesn't ask it for this subject.")
    wahy_signup_memorized_hint = fields.Char(string="Example in the box", translate=True,
                                             help="Grey example text inside the box, like 'e.g. Juz Amma'.")
