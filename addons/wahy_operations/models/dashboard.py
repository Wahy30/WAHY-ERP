from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .education import _local_week_bounds


PIPELINE_LABELS = {
    "new_conversation": "محادثة جديدة", "qualified": "عميل مناسب", "trial_booked": "تجربة محجوزة",
    "trial_attended": "حضر التجربة", "offer_sent": "عرض مرسل", "subscribed_unpaid": "مشترك بانتظار الدفع",
    "legacy_enrolled": "ملتحق سابقًا", "lost": "لم يستمر", "disqualified": "غير مناسب",
}
TRIAL_LABELS = {
    "booked": "محجوزة", "attended": "حضر", "no_show": "لم يحضر",
    "cancelled": "ملغاة", "rescheduled": "أعيدت جدولتها",
}
LESSON_LABELS = {
    "scheduled": "مجدولة", "held": "انعقدت", "student_absent": "غياب الطالب",
    "teacher_absent": "غياب المدرس", "cancelled": "ملغاة", "rescheduled": "أعيدت جدولتها",
}


def _item(label, value, model, domain, *, unit="count", **details):
    return {"label": label, "value": value, "model": model, "domain": domain, "unit": unit, **details}


def _midnight(day, zone):
    return zone.localize(datetime.combine(day, time.min), is_dst=False).astimezone(pytz.UTC).replace(tzinfo=None)


def _between(field, start, end):
    return [(field, ">=", start.isoformat(sep=" ") if isinstance(start, datetime) else start.isoformat()),
            (field, "<", end.isoformat(sep=" ") if isinstance(end, datetime) else end.isoformat())]


class WahyFamily(models.Model):
    _inherit = "wahy.family"

    @api.model
    def dashboard_snapshot(self, date_from=None, date_to=None, teacher_id=None):
        self.check_access("read")
        today = fields.Date.context_today(self)
        try:
            start = fields.Date.to_date(date_from) if date_from else today - timedelta(days=29)
            last = fields.Date.to_date(date_to) if date_to else today
            if (not start or not last or start > last or (last - start).days > 365
                    or start < today - relativedelta(years=10) or last > today + relativedelta(years=1)):
                raise ValueError
        except (ValueError, TypeError, OverflowError) as error:
            raise ValidationError("اختار فترة صحيحة لا تتجاوز سنة.") from error
        end = last + timedelta(days=1)
        timezone = self.env.context.get("tz") or self.env.user.tz or "Africa/Cairo"
        zone = pytz.timezone(timezone if timezone in pytz.all_timezones_set else "Africa/Cairo")
        now = fields.Datetime.now()
        education = self.env.user.has_groups(
            "base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,wahy_core.group_wahy_coordination"
        )
        teacher_model = self.env["wahy.teacher"]
        teachers = teacher_model.search([("active", "=", True)], order="name, id", limit=200) if education and teacher_model.has_access("read") else teacher_model
        if teacher_id and (type(teacher_id) is not int or teacher_id not in teachers.ids):
            raise ValidationError("المدرس المحدد غير متاح.")
        scope = [("teacher_id", "=", teacher_id)] if teacher_id else []
        periods = {
            "selected": _between("starts_at", _midnight(start, zone), _midnight(end, zone)),
            "previous": _between("starts_at", _midnight(start - (end - start), zone), _midnight(start, zone)),
        }
        family_metrics = [
            self._dashboard_count("العملاء النشطون", "wahy.family", [("active", "=", True)], note="الحالة الحالية"),
            self._dashboard_count("عملاء جدد", "wahy.family",
                                  _between("create_date", _midnight(start, zone), _midnight(end, zone)),
                                  previous=_between("create_date", _midnight(start - (end - start), zone), _midnight(start, zone))),
        ]
        pipeline = self._dashboard_bars("wahy.family", [("active", "=", True)], "stage", PIPELINE_LABELS)
        trials = self._dashboard_bars("wahy.session", periods["selected"] + scope + [("kind", "=", "trial")], "state", TRIAL_LABELS)
        alerts, tasks, paused = self._dashboard_alerts(today, now, scope, education)
        operations = self._dashboard_operations(start, end, today, zone, now, scope, periods, teachers, teacher_id) if education else None
        return {
            "start": start.isoformat(), "end": last.isoformat(), "today": today.isoformat(),
            "timezone": zone.zone, "teachers": teachers.read(["display_name"]), "teacher_id": teacher_id or False,
            "family_metrics": [item for item in family_metrics if item], "pipeline": pipeline,
            "trials": trials, "alerts": alerts, "tasks": tasks, "paused": paused,
            "operations": operations, "finance": self._dashboard_finance(start, end, today),
            "can_open_health": self.env["wahy.health"].has_access("read"),
        }

    def _dashboard_count(self, label, model, domain, *, note="", previous=None):
        records = self.env[model]
        if not records.has_access("read"):
            return None
        comparison = records.search_count(previous) if previous is not None else None
        return _item(label, records.search_count(domain), model, domain, note=note, previous=comparison)

    def _dashboard_bars(self, model, domain, group_field, labels):
        records = self.env[model]
        if not records.has_access("read"):
            return []
        counts = dict(records._read_group(domain, [group_field], ["__count"]))
        return [_item(label, counts.get(key, 0), model, domain + [(group_field, "=", key)])
                for key, label in labels.items()]

    def _dashboard_alerts(self, today, now, scope, education):
        due_tasks = [("state", "=", "open"), ("due_date", "<", fields.Date.to_string(today))]
        open_tasks = [("state", "=", "open")]
        paused = scope + [("state", "=", "paused")]
        due_paused = paused + [("pause_return_date", "<=", fields.Date.to_string(today))]
        upcoming = scope + [("kind", "=", "trial"), ("state", "=", "booked")] + _between(
            "starts_at", now, now + timedelta(days=7)
        )
        definitions = [
            ("مهام متأخرة", "wahy.followup", due_tasks),
            ("تجارب خلال 7 أيام", "wahy.session", upcoming),
        ]
        if education:
            definitions += [
                ("اشتراكات موعد رجوعها وصل", "wahy.subscription", due_paused),
                ("حصص فات موعدها دون تسجيل", "wahy.session",
                 scope + [("kind", "=", "lesson"), ("state", "=", "scheduled"), ("ends_at", "<=", fields.Datetime.to_string(now))]),
                ("تقارير بانتظار الاعتماد", "wahy.progress", scope + [("current", "=", True), ("state", "=", "draft")]),
            ]
        alerts = [item for label, model, domain in definitions
                  if (item := self._dashboard_count(label, model, domain))]
        tasks = self.env["wahy.followup"]
        subscriptions = self.env["wahy.subscription"]
        task_data = (_item("المتابعات المفتوحة", tasks.search_count(open_tasks), tasks._name, open_tasks,
                           rows=tasks.search_read(open_tasks, ["name", "due_date", "assignee_id"],
                                                 limit=6, order="due_date asc, id"))
                     if tasks.has_access("read") else None)
        pause_data = (_item("الاشتراكات الموقوفة مؤقتًا", subscriptions.search_count(paused), subscriptions._name, paused,
                            rows=subscriptions.search_read(paused, ["name", "pause_return_date", "teacher_id"],
                                                           limit=6, order="pause_return_date asc, id"))
                      if education and subscriptions.has_access("read") else None)
        return alerts, task_data, pause_data

    def _dashboard_operations(self, start, end, today, zone, now, scope, periods, teachers, teacher_id):
        sessions = self.env["wahy.session"]
        subscriptions = self.env["wahy.subscription"]
        lesson = scope + [("kind", "=", "lesson")]
        held = lesson + [("state", "=", "held")]
        attended = scope + [("kind", "=", "trial"), ("state", "=", "attended")]
        launches = [("start_date", "<=", fields.Date.to_string(today)),
                    "|", ("end_date", "=", False), ("end_date", ">", fields.Date.to_string(today))]
        items = [
            self._dashboard_count("الطلاب النشطون", "wahy.child", [("active", "=", True)], note="كل الأكاديمية") if not teacher_id else None,
            self._dashboard_count("اشتراكات نشطة اليوم", "wahy.subscription", scope + [("state", "=", "active")] + launches),
            self._dashboard_count("اشتراكات جديدة", "wahy.subscription", scope + _between("start_date", start, end),
                                  previous=scope + _between("start_date", start - (end - start), start)),
            self._dashboard_count("اشتراكات توقفت", "wahy.subscription", scope + [("state", "=", "stopped")] + _between("end_date", start, end)),
            self._dashboard_count("حصص انعقدت", "wahy.session", held + periods["selected"], previous=held + periods["previous"]),
        ]
        if sessions.has_access("read"):
            domain = held + periods["selected"]
            minutes = sessions._read_group(domain, [], ["duration_minutes:sum"])[0][0] or 0
            items.append(_item("ساعات التدريس الفعلية", minutes / 60, sessions._name, domain, unit="hours"))
            counts = dict(sessions._read_group(lesson + periods["selected"], ["state"], ["__count"]))
            attendance_domain = lesson + periods["selected"] + [("state", "in", ("held", "student_absent"))]
            marked = counts.get("held", 0) + counts.get("student_absent", 0)
            items.append(_item("نسبة حضور الطلاب", 100 * counts.get("held", 0) / marked if marked else None,
                               sessions._name, attendance_domain, unit="percent", note="الحصص المنعقدة ÷ (الحضور والغياب المسجّل للطالب)"))
        calendar = self._dashboard_activity(start, end, zone, scope)
        return {
            "metrics": [item for item in items if item],
            "attendance": self._dashboard_bars(sessions._name, lesson + periods["selected"], "state", LESSON_LABELS),
            "calendar": calendar,
            "conversion": self._dashboard_conversion(attended + periods["selected"], end, today, zone, scope),
            "capacity": self._dashboard_capacity(teachers.filtered(lambda teacher: not teacher_id or teacher.id == teacher_id), now),
        }

    def _dashboard_activity(self, start, end, zone, scope):
        sessions = self.env["wahy.session"]
        if not sessions.has_access("read"):
            return []
        interval = max(1, ((end - start).days + 6) // 7)
        results = []
        cursor = start
        while cursor < end:
            until = min(cursor + timedelta(days=interval), end)
            domain = scope + [("state", "not in", ("cancelled", "rescheduled"))] + _between(
                "starts_at", _midnight(cursor, zone), _midnight(until, zone)
            )
            counts = dict(sessions._read_group(domain, ["kind"], ["__count"]))
            results.append({
                "date": cursor.isoformat(), "lessons": counts.get("lesson", 0), "trials": counts.get("trial", 0),
                "link": _item("الحصص والتجارب في الفترة", sum(counts.values()), sessions._name, domain),
            })
            cursor = until
        return results

    def _dashboard_conversion(self, domain, end, today, zone, scope):
        sessions = self.env["wahy.session"]
        subscriptions = self.env["wahy.subscription"]
        if not sessions.has_access("read") or not subscriptions.has_access("read"):
            return None
        attended = {student.id: pytz.UTC.localize(starts).astimezone(zone).date() for student, starts in
                    sessions._read_group(domain, ["child_id"], ["starts_at:min"]) if student and starts}
        first_subscriptions = subscriptions._read_group(
            [("child_id", "in", list(attended))] + scope, ["child_id"], ["start_date:min"]
        ) if attended else []
        converted = {student.id for student, first in first_subscriptions
                     if student and first and attended[student.id] <= first <= min(today, end - timedelta(days=1))}
        matching = subscriptions.search([("child_id", "in", list(converted))] + scope + [
            ("start_date", "<=", fields.Date.to_string(min(today, end - timedelta(days=1))))
        ]) if converted else subscriptions
        initial = dict((student.id, first) for student, first in first_subscriptions)
        matching = matching.filtered(lambda sub: sub.start_date == initial[sub.child_id.id])
        return {
            "attended": _item("طلاب حضروا تجربة", len(attended), sessions._name, domain),
            "converted": _item("بدأوا أول اشتراك", len(converted), subscriptions._name, [("id", "in", matching.ids)]),
            "rate": round(len(converted) * 100 / len(attended), 1) if len(attended) >= 20 else None,
            "small_sample": 0 < len(attended) < 20,
        }

    def _dashboard_capacity(self, teachers, now):
        sessions = self.env["wahy.session"]
        if not teachers or not sessions.has_access("read"):
            return []
        bounds = {teacher.id: _local_week_bounds(now, pytz.timezone(teacher.timezone or "Africa/Cairo")) for teacher in teachers}
        counted = [("state", "not in", ("cancelled", "rescheduled"))]
        week_rows = sessions.search_fetch(counted + [
            ("teacher_id", "in", teachers.ids),
            ("starts_at", "<", fields.Datetime.to_string(max(end for _, end in bounds.values()))),
            ("ends_at", ">", fields.Datetime.to_string(min(start for start, _ in bounds.values()))),
        ], ["teacher_id", "starts_at", "ends_at"])
        used = defaultdict(float)
        for row in week_rows:
            start, end = bounds[row.teacher_id.id]
            used[row.teacher_id.id] += max(0, (min(end, row.ends_at) - max(start, row.starts_at)).total_seconds()) / 60
        ranked = sorted(teachers, key=lambda teacher: (-used[teacher.id], teacher.id))[:8]
        return [_item(teacher.display_name, round(used[teacher.id] / 60, 2), sessions._name, counted + [
            ("teacher_id", "=", teacher.id), ("starts_at", "<", fields.Datetime.to_string(bounds[teacher.id][1])),
            ("ends_at", ">", fields.Datetime.to_string(bounds[teacher.id][0])),
        ], unit="hours", limit=teacher.max_weekly_minutes / 60, teacher_id=teacher.id) for teacher in ranked]

    def _dashboard_finance(self, start, end, today):
        if "account.move" not in self.env or not self.env["account.move"].has_access("read"):
            return None
        moves = self.env["account.move"]
        partners = self.with_context(active_test=False).search_fetch([], ["partner_id"]).partner_id
        academy_scope = [("company_id", "=", self.env.company.id), ("partner_id", "in", partners.ids)]
        posted = academy_scope + [("state", "=", "posted")]
        sales = posted + [("move_type", "in", ("out_invoice", "out_refund"))]
        period = sales + _between("invoice_date", start, end)
        unpaid = posted + [("move_type", "=", "out_invoice"), ("amount_residual", ">", 0)]
        overdue = unpaid + [("invoice_date_due", "<", fields.Date.to_string(today))]
        billing_end = min(end, today + timedelta(days=1))
        trend_start = (billing_end - timedelta(days=1)).replace(day=1) - relativedelta(months=11)
        trend_domain = sales + _between("invoice_date", trend_start, billing_end)
        values = defaultdict(list)

        def totals(records, domain, field):
            return {currency: amount or 0 for currency, amount in records._read_group(
                domain, ["currency_id"], [field + ":sum"]
            ) if currency}

        def currency_totals(label, records, domain, field):
            for currency, amount in totals(records, domain, field).items():
                values[currency].append(_item(label, amount, records._name, domain + [("currency_id", "=", currency.id)],
                                              unit="money", currency=currency.name))

        net = defaultdict(float)
        for currency, move_type, total in moves._read_group(period, ["currency_id", "move_type"], ["amount_total:sum"]):
            if currency:
                net[currency] += (total or 0) * (-1 if move_type == "out_refund" else 1)
        for currency, amount in net.items():
            values[currency].append(_item("صافي الفوترة المرحّلة", amount, moves._name,
                                          period + [("currency_id", "=", currency.id)], unit="money", currency=currency.name))
        currency_totals("أرصدة الفواتير المفتوحة", moves, unpaid, "amount_residual")
        currency_totals("أرصدة متأخرة", moves, overdue, "amount_residual")
        payments_available = "account.payment" in self.env and self.env["account.payment"].has_access("read")
        if payments_available:
            payments = self.env["account.payment"]
            paid = academy_scope + [("state", "in", ("paid", "reconciled")), ("partner_type", "=", "customer"),
                                   ("move_id.state", "=", "posted")] + _between("date", start, end)
            currency_totals("مقبوضات العملاء المسجّلة", payments, paid + [("payment_type", "=", "inbound")], "amount")
            currency_totals("مردودات العملاء المسجّلة", payments, paid + [("payment_type", "=", "outbound")], "amount")
        trend = defaultdict(lambda: defaultdict(float))
        for month, currency, move_type, amount in moves._read_group(
            trend_domain, ["invoice_date:month", "currency_id", "move_type"], ["amount_total:sum"]
        ):
            if currency and month:
                trend[currency][fields.Date.to_date(month)] += (amount or 0) * (-1 if move_type == "out_refund" else 1)
        result = []
        for currency in sorted(set(values) | set(trend), key=lambda record: record.name):
            months = []
            for offset in range(12):
                month = trend_start + relativedelta(months=offset)
                domain = sales + [("currency_id", "=", currency.id)] + _between(
                    "invoice_date", month, min(month + relativedelta(months=1), billing_end)
                )
                months.append({"date": month.isoformat(), "link": _item("فواتير وإشعارات الشهر",
                               trend[currency].get(month, 0), moves._name, domain, unit="money", currency=currency.name)})
            currency_overdue = overdue + [("currency_id", "=", currency.id)]
            aging = []
            for label, days_min, days_max in (
                ("1–30 يوم", 1, 30), ("31–60 يوم", 31, 60), ("61–90 يوم", 61, 90), ("أكثر من 90 يوم", 91, None),
            ):
                band = currency_overdue + [("invoice_date_due", "<=", fields.Date.to_string(today - timedelta(days=days_min)))]
                if days_max:
                    band += [("invoice_date_due", ">=", fields.Date.to_string(today - timedelta(days=days_max)))]
                amount = moves._read_group(band, [], ["amount_residual:sum"])[0][0] or 0
                aging.append(_item(label, amount, moves._name, band, unit="money", currency=currency.name))
            result.append({"currency": currency.name, "metrics": values[currency], "months": months, "aging": aging})
        return {"company": self.env.company.display_name, "currencies": result, "payments_available": payments_available}
