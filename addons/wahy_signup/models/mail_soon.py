"""Every email Wahy queues goes out within seconds, not at the next hourly run of Odoo's mail queue.

The queue itself stays: the page that made the email never waits for the mail server, and a failed send is tried
again on the queue's own schedule. This only asks Odoo's own mail job to run once now, right after the transaction
that made the email is committed. It holds for every email in the database, Wahy's or Odoo's.
"""
from odoo import api, models

FLAG = "wahy_signup.mail_soon"


class MailMail(models.Model):
    _inherit = "mail.mail"

    @api.model_create_multi
    def create(self, vals_list):
        mails = super().create(vals_list)
        if mails.filtered(lambda m: m.state == "outgoing") and not self.env.cr.precommit.data.get(FLAG):
            # Once per transaction is enough: the job sends everything that is waiting.
            self.env.cr.precommit.data[FLAG] = True
            cron = self.env.ref("mail.ir_cron_mail_scheduler_action", raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger()
        return mails
