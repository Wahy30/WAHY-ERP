from odoo import fields, models, tools


class WahyTeacherKpi(models.Model):
    _name = "wahy.teacher.kpi"
    _description = "Wahy Teacher Monthly KPIs"
    _auto = False
    _order = "month desc, score desc"
    _rec_name = "teacher_id"

    teacher_id = fields.Many2one("wahy.teacher", readonly=True)
    month = fields.Date(readonly=True)
    planned = fields.Integer(readonly=True, string="Planned Lessons")
    held = fields.Integer(readonly=True)
    student_absent = fields.Integer(readonly=True, string="Student Absences")
    teacher_absent = fields.Integer(readonly=True, string="Teacher Absences")
    cancelled_by_teacher = fields.Integer(readonly=True, string="Cancelled by Teacher")
    late_count = fields.Integer(readonly=True, string="Late Starts")
    late_minutes = fields.Integer(readonly=True, string="Late Minutes")
    reports_due = fields.Integer(readonly=True, string="Reports Due")
    reports_submitted = fields.Integer(readonly=True, string="Reports Written")
    reports_approved = fields.Integer(readonly=True, string="Reports Approved")
    avg_rating = fields.Float(readonly=True, string="Average Student Rating", aggregator="avg", digits=(3, 1))
    delivery_rate = fields.Float(readonly=True, string="Delivery %", aggregator="avg", digits=(5, 1))
    punctuality_rate = fields.Float(readonly=True, string="Punctuality %", aggregator="avg", digits=(5, 1))
    report_rate = fields.Float(readonly=True, string="Reports %", aggregator="avg", digits=(5, 1))
    score = fields.Float(readonly=True, string="KPI Score", aggregator="avg", digits=(5, 1))

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
            WITH lessons AS (
                SELECT s.teacher_id, s.billing_month AS month,
                       COUNT(*) FILTER (WHERE s.state <> 'rescheduled') AS planned,
                       COUNT(*) FILTER (WHERE s.state = 'held') AS held,
                       COUNT(*) FILTER (WHERE s.state = 'student_absent') AS student_absent,
                       COUNT(*) FILTER (WHERE s.state = 'teacher_absent') AS teacher_absent,
                       COUNT(*) FILTER (WHERE s.state = 'cancelled' AND s.changed_by = 'teacher') AS cancelled_by_teacher,
                       COUNT(*) FILTER (WHERE s.state = 'held' AND COALESCE(s.teacher_late_minutes, 0) > 0) AS late_count,
                       COALESCE(SUM(s.teacher_late_minutes) FILTER (WHERE s.state = 'held'), 0) AS late_minutes,
                       COUNT(DISTINCT s.subscription_id) FILTER (WHERE s.state IN ('held', 'student_absent')) AS reports_due
                  FROM wahy_session s
                 WHERE s.kind = 'lesson' AND s.billing_month IS NOT NULL
              GROUP BY s.teacher_id, s.billing_month
            ), reports AS (
                SELECT p.teacher_id, p.month,
                       COUNT(*) AS submitted,
                       COUNT(*) FILTER (WHERE p.state = 'approved') AS approved,
                       AVG(p.rating) AS avg_rating
                  FROM wahy_progress p
                 WHERE p.current IS TRUE
              GROUP BY p.teacher_id, p.month
            ), rates AS (
                SELECT l.*, COALESCE(r.submitted, 0) AS reports_submitted, COALESCE(r.approved, 0) AS reports_approved,
                       COALESCE(r.avg_rating, 0) AS avg_rating,
                       CASE WHEN l.held + l.teacher_absent + l.cancelled_by_teacher = 0 THEN 100.0
                            ELSE 100.0 * l.held / (l.held + l.teacher_absent + l.cancelled_by_teacher) END AS delivery_rate,
                       CASE WHEN l.held = 0 THEN 100.0 ELSE 100.0 * (l.held - l.late_count) / l.held END AS punctuality_rate,
                       CASE WHEN l.reports_due = 0 THEN 100.0
                            ELSE LEAST(100.0, 100.0 * COALESCE(r.submitted, 0) / l.reports_due) END AS report_rate
                  FROM lessons l
             LEFT JOIN reports r ON r.teacher_id = l.teacher_id AND r.month = l.month
            )
            SELECT (teacher_id::bigint * 100000 + EXTRACT(YEAR FROM month)::int * 12 + EXTRACT(MONTH FROM month)::int) AS id,
                   teacher_id, month, planned, held, student_absent, teacher_absent, cancelled_by_teacher,
                   late_count, late_minutes, reports_due, reports_submitted, reports_approved,
                   ROUND(avg_rating::numeric, 1) AS avg_rating,
                   ROUND(delivery_rate::numeric, 1) AS delivery_rate,
                   ROUND(punctuality_rate::numeric, 1) AS punctuality_rate,
                   ROUND(report_rate::numeric, 1) AS report_rate,
                   ROUND((delivery_rate * 0.5 + punctuality_rate * 0.25 + report_rate * 0.25)::numeric, 1) AS score
              FROM rates
            )
        """)
