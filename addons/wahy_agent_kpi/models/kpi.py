from collections import defaultdict
from datetime import timedelta

from odoo import api, fields, models

PARAM_WINDOW = "wahy_agent_kpi.attribution_days"
PERIOD_DAYS = 30
# Same definition as the marketing customer journey (wahy_marketing_intelligence): a family is qualified when
# its sales stage reached "qualified" or later, or it already has a trial or a subscription.
QUALIFIED_STAGES = ("qualified", "trial_booked", "trial_attended", "offer_sent", "subscribed_unpaid", "legacy_enrolled")
AUTO_RUNS = ("sent", "held", "recheck_held", "handoff_human", "booking_request", "booking_problem", "booking_auto")

CHAT_METRICS = [
    ("chat_qualified_30d", "أسر مؤهلة كلّمتنا واتساب (آخر 30 يوم)"),
    ("chat_trial_bookings_30d", "حجوزات تجربة بعد محادثة واتساب (آخر 30 يوم)"),
    ("chat_trial_attendance_30d", "حضور التجارب اللي جت من الشات (آخر 30 يوم) %"),
    ("chat_paid_subs_30d", "اشتراكات أول فاتورة ليها اتدفعت بعد محادثة (آخر 30 يوم)"),
    ("chat_revenue_30d", "إيراد أول فاتورة للاشتراكات اللي جت من الشات (آخر 30 يوم)"),
    ("agent_handoff_rate_30d", "نسبة تحويل المساعد لموظف (آخر 30 يوم) %"),
    ("agent_held_rate_30d", "نسبة ردود المساعد اللي اتحجزت للمراجعة (آخر 30 يوم) %"),
    ("agent_accuracy_30d", "مسودات المساعد اللي الموظف بعتها من غير تعديل (آخر 30 يوم) %"),
]


class Kpi(models.Model):
    _inherit = "wahy.decision.kpi"

    metric = fields.Selection(selection_add=CHAT_METRICS, ondelete={m: "cascade" for m, _ in CHAT_METRICS})

    # Helpers ------------------------------------------------------------------------------------------
    def _wahy_window(self):
        days = self.env["ir.config_parameter"].sudo().get_int(PARAM_WINDOW, 30)
        return timedelta(days=days if days > 0 else 30)

    def _wahy_chats(self, family_ids, until):
        """Each family's incoming WhatsApp messages (times only), up to the given moment."""
        found = defaultdict(list)
        if not family_ids:
            return found
        rows = self.env["wahy.conversation"].sudo().search_read(
            [("family_id", "in", list(family_ids)), ("direction", "=", "in"), ("channel", "=", "whatsapp"),
             ("occurred_at", "<=", until)], ["family_id", "occurred_at"])
        for r in rows:
            found[r["family_id"][0]].append(r["occurred_at"])
        return found

    @staticmethod
    def _wahy_chat_before(chats, family_id, moment, window):
        """True when the family wrote on WhatsApp within the attribution window before the moment."""
        return any(moment - window <= at <= moment for at in chats.get(family_id, ()))

    def _wahy_first_paid(self, since, now):
        """(subscription, amount, paid_on) for subscriptions whose first posted invoice is paid, paid in the period."""
        Line = self.env["account.move.line"].sudo()
        lines = Line.search([("wahy_subscription_id", "!=", False), ("move_id.state", "=", "posted"),
                             ("move_id.move_type", "=", "out_invoice")])
        first = {}
        for line in lines:
            sub, move = line.wahy_subscription_id, line.move_id
            key = (move.invoice_date or move.date, move.id)
            if sub.id not in first or key < first[sub.id][0]:
                first[sub.id] = (key, move)
        result = []
        for sub_id, (_, move) in first.items():
            if move.payment_state not in ("paid", "in_payment"):
                continue
            receivable = move.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable")
            dates = receivable.matched_credit_ids.mapped("max_date")
            paid_on = max(dates) if dates else (move.invoice_date or move.date)
            if not since.date() <= paid_on <= now.date():
                continue
            sub_lines = move.invoice_line_ids.filtered(lambda l, s=sub_id: l.wahy_subscription_id.id == s)
            result.append((self.env["wahy.subscription"].sudo().browse(sub_id), -sum(sub_lines.mapped("balance")),
                           paid_on))
        return result

    # Measures -----------------------------------------------------------------------------------------
    def _measure(self):
        if self.metric not in dict(CHAT_METRICS):
            return super()._measure()
        env, now = self.env, fields.Datetime.now()
        since, window = now - timedelta(days=PERIOD_DAYS), self._wahy_window()
        Session = env["wahy.session"].sudo()
        Log = env["wahy.agent.context.log"].sudo()

        if self.metric == "chat_qualified_30d":
            rows = env["wahy.conversation"].sudo().search_read(
                [("direction", "=", "in"), ("channel", "=", "whatsapp"), ("occurred_at", ">=", since),
                 ("family_id", "!=", False)], ["family_id"])
            families = env["wahy.family"].sudo().browse({r["family_id"][0] for r in rows})
            with_trial = set(Session.search([("kind", "=", "trial"), ("family_id", "in", families.ids)]).mapped("family_id").ids)
            with_sub = set(env["wahy.subscription"].sudo().search([("family_id", "in", families.ids)]).mapped("family_id").ids)
            return float(len([f for f in families if f.stage in QUALIFIED_STAGES or f.id in with_trial or f.id in with_sub]))

        if self.metric in ("chat_trial_bookings_30d", "chat_trial_attendance_30d"):
            if self.metric == "chat_trial_bookings_30d":
                trials = Session.search([("kind", "=", "trial"), ("create_date", ">=", since)])
            else:
                trials = Session.search([("kind", "=", "trial"), ("starts_at", ">=", since), ("starts_at", "<=", now),
                                         ("state", "in", ("attended", "no_show"))])
            chats = self._wahy_chats(trials.mapped("family_id").ids, now)
            from_chat = trials.filtered(lambda t: self._wahy_chat_before(chats, t.family_id.id, t.create_date, window))
            if self.metric == "chat_trial_bookings_30d":
                return float(len(from_chat))
            if not from_chat:
                return 0.0
            return 100.0 * len(from_chat.filtered(lambda t: t.state == "attended")) / len(from_chat)

        if self.metric in ("chat_paid_subs_30d", "chat_revenue_30d"):
            paid = self._wahy_first_paid(since, now)
            chats = self._wahy_chats({sub.family_id.id for sub, _, _ in paid}, now)
            counted = [(sub, amount) for sub, amount, _ in paid
                       if self._wahy_chat_before(chats, sub.family_id.id, sub.create_date, window)]
            if self.metric == "chat_paid_subs_30d":
                return float(len(counted))
            return float(sum(amount for _, amount in counted))

        if self.metric in ("agent_handoff_rate_30d", "agent_held_rate_30d"):
            runs = Log.search([("create_date", ">=", since), ("outcome", "in", AUTO_RUNS)])
            if not runs:
                return 0.0
            wanted = ("handoff_human",) if self.metric == "agent_handoff_rate_30d" else ("held", "recheck_held")
            return 100.0 * len(runs.filtered(lambda r: r.outcome in wanted)) / len(runs)

        if self.metric == "agent_accuracy_30d":
            decided = Log.search([("staff_at", ">=", since), ("staff_result", "!=", False)])
            if not decided:
                return 0.0
            return 100.0 * len(decided.filtered(lambda r: r.staff_result == "sent_as_is")) / len(decided)
        return 0.0


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    wahy_agent_kpi_attribution_days = fields.Integer(
        string="مدة نسبة الاشتراك للمحادثة (يوم)", config_parameter=PARAM_WINDOW, default=30)

    @api.constrains("wahy_agent_kpi_attribution_days")
    def _check_wahy_attribution(self):
        for s in self:
            if not 1 <= s.wahy_agent_kpi_attribution_days <= 365:
                from odoo.exceptions import ValidationError
                raise ValidationError("المدة لازم تكون من يوم لحد 365 يوم")
