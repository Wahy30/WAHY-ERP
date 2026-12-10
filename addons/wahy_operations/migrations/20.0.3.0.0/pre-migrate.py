from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    # Attach Contacts before Odoo initializes the required relation and its stored related fields.
    cr.execute("ALTER TABLE wahy_family ADD COLUMN IF NOT EXISTS partner_id integer")
    cr.execute("ALTER TABLE wahy_family ADD COLUMN IF NOT EXISTS owns_partner boolean")
    contacts = api.Environment(cr, SUPERUSER_ID, {})["res.partner"]
    last_id = 0
    while True:
        cr.execute(
            """
            SELECT id, name, email, phone, country_id, timezone
              FROM wahy_family
             WHERE partner_id IS NULL AND id > %s
             ORDER BY id
             LIMIT 500
            """,
            [last_id],
        )
        rows = cr.fetchall()
        if not rows:
            break
        partners = contacts.create([
            {
                "name": name, "email": email, "phone": phone,
                "country_id": country_id, "tz": tz, "type": "contact",
            }
            for _id, name, email, phone, country_id, tz in rows
        ])
        cr.execute(
            """
            UPDATE wahy_family AS customer
               SET partner_id = pairs.partner_id, owns_partner = TRUE
              FROM unnest(%s::integer[], %s::integer[]) AS pairs(customer_id, partner_id)
             WHERE customer.id = pairs.customer_id
            """,
            [[row[0] for row in rows], partners.ids],
        )
        last_id = rows[-1][0]
