from odoo.exceptions import UserError


MONTHLY_PRICES = {
    30: (32, 48, 64, 70),
    45: (48, 72, 84, 105),
    60: (64, 84, 112, 140),
}


def post_init_hook(env):
    products = env["product.product"].with_context(active_test=False)
    package_model = env["wahy.billing.package"]
    metadata = env["ir.model.data"]
    usd = env.ref("base.USD")
    for minutes, prices in MONTHLY_PRICES.items():
        for weekly, price in enumerate(prices, 2):
            monthly = weekly * 4
            code = f"WAHY-{minutes}M-{monthly}C"
            name = _english_name(minutes, monthly)
            product = products.search([("default_code", "=", code)], limit=2)
            if product and (len(product) != 1 or product.type != "service" or not product.active
                            or not product.sale_ok or product.list_price != price):
                raise UserError(env._("Review the existing package product %(code)s before installation.", code=code))
            if not product:
                product = products.create({
                    "name": name, "default_code": code, "type": "service",
                    "list_price": price, "sale_ok": True, "purchase_ok": False,
                })
            package = package_model.create({
                "name": name, "product_id": product.id, "duration_minutes": minutes,
                "lessons_per_week": weekly, "lessons_per_month": monthly, "currency_id": usd.id,
            })
            metadata.create({
                "module": "wahy_billing", "name": f"package_{minutes}_{monthly}",
                "model": package._name, "res_id": package.id, "noupdate": True,
            })

    translate_monthly_packages(env)


def _english_name(minutes, monthly):
    return f"Monthly Package – {minutes} minutes – {monthly} classes"


def translate_monthly_packages(env):
    arabic_codes = [code for code, _ in env["res.lang"].get_installed() if code.split("_")[0] == "ar"]
    for minutes, prices in MONTHLY_PRICES.items():
        for weekly in range(2, 2 + len(prices)):
            monthly = weekly * 4
            package = env.ref(f"wahy_billing.package_{minutes}_{monthly}", raise_if_not_found=False)
            if not package or package.product_id.default_code != f"WAHY-{minutes}M-{monthly}C":
                continue
            arabic = f"باقة شهرية – {minutes} دقيقة – {monthly} حصة"
            names = {"en_US": _english_name(minutes, monthly), **dict.fromkeys(arabic_codes, arabic)}
            package.update_field_translations("name", names)
            package.product_id.product_tmpl_id.update_field_translations("name", names)
