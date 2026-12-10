# Academy operations setup

## Customers and students

Open **Sales and Customers → Customers**. Enter a name and contact details to create a native Odoo Contact, or select an existing **Odoo Contact**. You can also open a person in Contacts and use **Wahy Customer** to open or create their Wahy profile.

- For a customer studying themselves, choose **Enroll Customer as Student** from the customer profile. Their student record references the same Odoo Contact.
- For a customer paying for other students, add the students on the **Students** tab. Each student has a separate academic record and the same paying Contact. A customer can study themselves and pay for other students.
- The **Paying Contact** on a subscription comes from the student’s customer profile. Existing Contacts keep their native Odoo editing permissions.

On upgrade, each existing Wahy family record gets a native Contact using its existing contact details. Student and subscription references stay in place. The upgrade avoids merging existing Contacts using names, email, or phone as identity. Accounting, billing and invoices are outside this addon.

## Teacher access

Create an internal Odoo login with the **Teacher** Academy role. In Education → Teachers, an owner, manager or administrator can link it from **Teacher Login**. A login maps to one teacher. The teacher's Education entry opens **My Sessions**, **My Students**, and **My Progress Reports**. Teachers can record attendance once their own session starts and prepare their own monthly draft from a subscription. Approvals, corrections and delivery require an academy reviewer. An approved version is locked. A correction preserves the preceding version and its send history.

## Email and trial reminders

Set the company sender address and configure the outbound mail server in Odoo. After approval, **Queue Family Email** sends the family-facing progress fields through the native email queue. Delivery status reflects the mail record. A private teacher note is omitted from the email. Archiving the family, recording its contact opt-out or changing its email cancels pending progress and trial emails.

The trial cron creates internal follow-up tasks for the assigned staff member at 24 hours and one hour before a booked trial. A second cron queues family emails only when the Odoo process has `WAHY_TRIAL_EMAIL_ENABLED=1`. It requires the family's valid email, contact permission, language and time zone. The quiet window runs from 21:00 to 08:00 in the family's time zone. A shifted reminder expires if the trial starts first. The mail queue rechecks the booking, consent and send window before dispatch.

## Respond.io

Install the optional `wahy_respondio` addon from Apps, or run `odoo -d DATABASE -i wahy_respondio --stop-after-init` in the repository's Odoo environment. Supply these values to the Odoo **process environment** from the hosting secret store.

- `WAHY_RESPONDIO_WEBHOOK_SECRET` enables the signed `POST /wahy/respondio/webhook` endpoint. Route its HTTPS hostname to the intended database. One Respond.io workspace should send to each database. The webhook records messages for a unique active family with a matching primary E.164 phone. Unknown or ambiguous matches are skipped.
- `WAHY_RESPONDIO_API_TOKEN`, `WAHY_RESPONDIO_WHATSAPP_CHANNEL_ID`, and `WAHY_RESPONDIO_SEND_ENABLED=1` together enable outgoing WhatsApp replies. In Conversations, save an outgoing WhatsApp draft and choose **Queue WhatsApp Message**. Sending requires a recent verified inbound WhatsApp message from the same number, an open 24-hour window, and permission to contact. The dispatch job rechecks those conditions. Review **Delivery Unconfirmed** in the provider inbox before deciding whether to send again.

Provider states distinguish a queued reply, provider acceptance, an explicit rejection, and an unconfirmed attempt. The addon supports one-to-one text replies. Bulk broadcasts, provider templates and lifecycle synchronization remain pending.

## Rehearse legacy data import

Use a private, read-only SQLite snapshot of the migrated D1 schema and an isolated copy of the Odoo database. The importer runs inside the Odoo shell. It reads operational families, students, teachers, availability, subscriptions, schedules, sessions, progress versions, follow-up tasks, conversations, and active legacy communication suppressions.

Example with the repository's local Compose configuration:

```sh
docker compose run --rm -T \
  -v /absolute/private/directory:/legacy:ro \
  -e WAHY_LEGACY_DB=/legacy/legacy.sqlite \
  odoo odoo shell -d wahy_dev --log-handler=odoo.sql_db:CRITICAL < scripts/import_legacy.py
```

The default run rolls back and reports counts. Review any skipped records and resolve booking conflicts before applying. Pass `-e WAHY_LEGACY_APPLY=1` on the reviewed run to commit all records together. Repeat imports recognize the legacy references and preserve changes made to existing Odoo records. Run against a single reviewed snapshot and keep the import logs private.

- You can pass `WAHY_LEGACY_USER_MAP` as an in-container file path. Its JSON maps legacy user IDs to existing Odoo login names. Mapped teacher logins must already have the Teacher role. Without a mapping, imported tasks and families may need manual assignment.
- When the source has active communication suppressions, pass `WAHY_LEGACY_SUPPRESSION_MODE=plain` for a source that used unkeyed hashes or `hmac` for a keyed source. For keyed data, inject the original base64 pepper as `WAHY_LEGACY_SUPPRESSION_PEPPER` into the importer and the running Odoo service. Only the fingerprint and existing suppression hashes are stored. Sending is blocked when a required pepper is unavailable or mismatched.
- The import maps the primary phone and selected operational fields. Secondary contacts, legacy login credentials, advertising history, and financial data are outside this import. Imported paid or active pipeline stages are labelled as previously enrolled.
