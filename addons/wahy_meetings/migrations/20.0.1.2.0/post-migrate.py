def migrate(cr, version):
    """Link existing Odoo meeting rooms to their subscription."""
    cr.execute("""
        UPDATE discuss_channel c SET wahy_subscription_id = s.id
          FROM wahy_subscription s
         WHERE s.meeting_channel_id = c.id AND c.wahy_subscription_id IS NULL
    """)
