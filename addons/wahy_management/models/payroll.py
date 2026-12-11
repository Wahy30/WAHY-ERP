from odoo import fields, models, tools


class WahyTeacherPayroll(models.Model):
    _name = "wahy.teacher.payroll"
    _description = "Wahy Teacher Monthly Payroll Statement"
    _auto = False
    _order = "month desc, teacher_id"
    _rec_name = "teacher_id"

    teacher_id = fields.Many2one("wahy.teacher", readonly=True)
    month = fields.Date(readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    paid_lessons = fields.Integer(readonly=True, string="Paid Lessons",
                                  help="Held lessons plus lessons the student missed.")
    paid_hours = fields.Float(readonly=True, string="Paid Hours", aggregator="sum")
    hourly_rate = fields.Monetary(readonly=True, aggregator="avg")
    pay_basis = fields.Selection([("hourly", "Per Teaching Hour"), ("monthly", "Fixed Monthly Wage")], readonly=True)
    gross_amount = fields.Monetary(readonly=True, string="Base Pay")
    additions = fields.Monetary(readonly=True)
    deductions = fields.Monetary(readonly=True)
    net_amount = fields.Monetary(readonly=True, string="Net Pay")
    to_review_count = fields.Integer(readonly=True, string="Adjustments to Review")

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        gross = ("ROUND(CASE WHEN t.pay_basis = 'monthly' THEN COALESCE(v.wage, 0) "
                 "ELSE COALESCE(l.paid_minutes, 0) / 60.0 * COALESCE(t.hourly_rate, 0) END, 2)")
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
            WITH lessons AS (
                SELECT s.teacher_id, s.billing_month AS month,
                       COUNT(*) FILTER (WHERE s.state IN ('held', 'student_absent')) AS paid_lessons,
                       COALESCE(SUM(s.duration_minutes) FILTER (WHERE s.state IN ('held', 'student_absent')), 0) AS paid_minutes
                  FROM wahy_session s
                 WHERE s.kind = 'lesson' AND s.billing_month IS NOT NULL
              GROUP BY s.teacher_id, s.billing_month
            ), adjustments AS (
                SELECT a.teacher_id, a.month,
                       COALESCE(SUM(a.amount) FILTER (WHERE a.state = 'confirmed' AND a.kind = 'addition'), 0) AS additions,
                       COALESCE(SUM(a.amount) FILTER (WHERE a.state = 'confirmed' AND a.kind = 'deduction'), 0) AS deductions,
                       COUNT(*) FILTER (WHERE a.state = 'draft') AS to_review_count
                  FROM wahy_teacher_adjustment a
              GROUP BY a.teacher_id, a.month
            ), keys AS (
                SELECT teacher_id, month FROM lessons
                 UNION
                SELECT teacher_id, month FROM adjustments
            )
            SELECT (k.teacher_id::bigint * 100000 + EXTRACT(YEAR FROM k.month)::int * 12 + EXTRACT(MONTH FROM k.month)::int) AS id,
                   k.teacher_id, k.month,
                   COALESCE(c.currency_id, (SELECT currency_id FROM res_company ORDER BY id LIMIT 1)) AS currency_id,
                   COALESCE(l.paid_lessons, 0) AS paid_lessons,
                   ROUND(COALESCE(l.paid_minutes, 0) / 60.0, 2) AS paid_hours,
                   CASE WHEN t.pay_basis = 'monthly' THEN 0 ELSE COALESCE(t.hourly_rate, 0) END AS hourly_rate,
                   t.pay_basis AS pay_basis,
                   {gross} AS gross_amount,
                   COALESCE(a.additions, 0) AS additions,
                   COALESCE(a.deductions, 0) AS deductions,
                   {gross} + COALESCE(a.additions, 0) - COALESCE(a.deductions, 0) AS net_amount,
                   COALESCE(a.to_review_count, 0) AS to_review_count
              FROM keys k
              JOIN wahy_teacher t ON t.id = k.teacher_id
         LEFT JOIN res_company c ON c.id = t.company_id
         LEFT JOIN hr_employee e ON e.id = t.employee_id
         LEFT JOIN hr_version v ON v.id = e.current_version_id
         LEFT JOIN lessons l ON l.teacher_id = k.teacher_id AND l.month = k.month
         LEFT JOIN adjustments a ON a.teacher_id = k.teacher_id AND a.month = k.month
            )
        """)
