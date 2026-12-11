from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestFamilyBilling(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.currency_id = cls.env.ref("base.USD")
        cls.family = cls.env["wahy.family"].create({"name": "Synthetic billing family"})
        cls.teacher = cls.env["wahy.teacher"].create({"name": "Synthetic billing teacher"})
        cls.biller = new_test_user(
            cls.env, login="wahy_test_biller",
            groups="wahy_core.group_wahy_owner,account.group_account_invoice",
        )

    def _subscription(self, name, package_key="30_12", family=None, **changes):
        family = family or self.family
        package = self.env.ref("wahy_billing.package_" + package_key)
        student = self.env["wahy.child"].create({"name": name, "family_id": family.id})
        package.product_id.write({
            "taxes_id": [],
            "property_account_income_id": self.company_data["default_account_revenue"].id,
        })
        return self.env["wahy.subscription"].create({
            "name": name,
            "child_id": student.id,
            "teacher_id": self.teacher.id,
            "start_date": "2026-01-01",
            "duration_minutes": str(package.duration_minutes),
            "lessons_per_week": package.lessons_per_week,
            "billing_package_id": package.id,
            "billing_company_id": self.company.id,
            **changes,
        })

    def _draft(self, subscription, month="2026-12-11"):
        wizard = self.env["wahy.family.invoice.wizard"].with_user(self.biller).create({
            "subscription_id": subscription.id,
            "billing_month": month,
        })
        return self.env["account.move"].browse(wizard.action_create_draft()["res_id"])

    def test_seeded_catalog_matches_price_sheet(self):
        packages = self.env["wahy.billing.package"].search([])
        expected = {
            30: [32, 48, 64, 70],
            45: [48, 72, 84, 105],
            60: [64, 84, 112, 140],
        }
        self.assertEqual(len(packages), 12)
        for package in packages:
            self.assertEqual(package.price, expected[package.duration_minutes][package.lessons_per_week - 2])
            self.assertEqual(package.lessons_per_month, 4 * package.lessons_per_week)
            self.assertEqual(package.product_id.type, "service")
            self.assertEqual(package.currency_id.name, "USD")

    def test_consolidation_and_month_deduplication(self):
        first = self._subscription("Synthetic student A")
        second = self._subscription("Synthetic student B", "45_16")
        other = self.env["wahy.family"].create({"name": "Second synthetic family"})
        self._subscription("Unrelated student", family=other)
        self._subscription("Future student", start_date="2027-01-01")
        self._subscription("Paused student", state="paused", pause_return_date="2027-01-01")
        archived = self._subscription("Archived student")
        archived.child_id.active = False
        invoice = self._draft(first)
        self.assertEqual(invoice.state, "draft")
        self.assertEqual(invoice.partner_id, self.family.partner_id)
        self.assertEqual(invoice.currency_id.name, "USD")
        self.assertEqual(invoice.amount_untaxed, 132)
        self.assertEqual(invoice.invoice_line_ids.wahy_subscription_id, first | second)
        self.assertEqual(invoice.invoice_line_ids.mapped("quantity"), [1, 1])
        self.assertIn("Synthetic student A", " ".join(invoice.invoice_line_ids.mapped("name")))
        actor_invoice = invoice.with_user(self.biller)
        self.assertEqual(actor_invoice.wahy_subscription_count, 2)
        action = actor_invoice.action_open_wahy_subscriptions()
        self.assertEqual(set(action["domain"][0][2]), set((first | second).ids))
        for line in actor_invoice.invoice_line_ids:
            self.assertTrue(line.wahy_subscription_can_open)
            self.assertEqual(line.action_open_wahy_subscription()["res_id"], line.wahy_subscription_id.id)
        self.assertEqual(self._draft(second, "2026-12-25"), invoice)
        self.assertEqual(len(invoice.invoice_line_ids), 2)
        actor_subscriptions = (first | second).with_user(self.biller)
        for subscription in actor_subscriptions:
            self.assertEqual(subscription.billing_invoice_count, 1)
            self.assertEqual(subscription.action_open_billing_invoices()["res_id"], invoice.id)

        next_invoice = self._draft(first, "2027-01-01")
        self.assertNotEqual(next_invoice, invoice)
        for subscription in actor_subscriptions:
            self.assertEqual(subscription.billing_invoice_count, 2)
            action = subscription.action_open_billing_invoices()
            self.assertFalse(action["res_id"])
            self.assertEqual(action["views"][0][1], "list")
            self.assertEqual(set(action["domain"][0][2]), set((invoice | next_invoice).ids))

        academy_only = new_test_user(
            self.env, login="wahy_billing_academy_only", groups="wahy_core.group_wahy_owner",
        )
        restricted = first.with_user(academy_only)
        self.assertEqual(restricted.billing_invoice_count, 0)
        with self.assertRaises(AccessError):
            restricted.action_open_billing_invoices()

    def test_late_sibling_added_to_existing_draft(self):
        first = self._subscription("Synthetic first registration")
        invoice = self._draft(first)
        second = self._subscription("Synthetic later registration", "60_20")
        self.assertEqual(self._draft(second), invoice)
        self.assertEqual(invoice.amount_untaxed, 188)
        self.assertEqual(len(invoice.invoice_line_ids), 2)

    def test_accounting_without_academy_access_cannot_open_subscription(self):
        subscription = self._subscription("Synthetic private subscription")
        invoice = self._draft(subscription)
        accountant = new_test_user(
            self.env, login="wahy_billing_accounting_only", groups="account.group_account_invoice",
        )
        restricted = invoice.with_user(accountant)
        self.assertEqual(restricted.wahy_subscription_count, 0)
        line = restricted.invoice_line_ids
        self.assertFalse(line.wahy_subscription_can_open)
        with self.assertRaises(AccessError):
            restricted.action_open_wahy_subscriptions()
        with self.assertRaises(AccessError):
            line.action_open_wahy_subscription()

    def test_package_and_product_names_follow_language(self):
        from odoo.addons.wahy_billing.packages import translate_monthly_packages

        self.env["res.lang"]._activate_lang("ar_001")
        translate_monthly_packages(self.env(su=True))
        for package in self.env["wahy.billing.package"].search([]):
            minutes = package.duration_minutes
            classes = package.lessons_per_month
            for lang, name in [
                ("en_US", f"Monthly Package – {minutes} minutes – {classes} classes"),
                ("ar_001", f"باقة شهرية – {minutes} دقيقة – {classes} حصة"),
            ]:
                localized = package.with_context(lang=lang)
                self.assertEqual(localized.name, name)
                self.assertEqual(localized.product_id.name, name)

    def test_requires_accounting_permission_and_consistent_package(self):
        subscription = self._subscription("Synthetic wrong schedule", lessons_per_week=2)
        owner = new_test_user(self.env, login="wahy_billing_no_account", groups="wahy_core.group_wahy_owner")
        with self.assertRaises(AccessError):
            subscription.with_user(owner).action_open_family_invoice_wizard()
        with self.assertRaisesRegex(UserError, "differs from its selected package"):
            self._draft(subscription)
