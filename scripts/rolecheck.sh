#!/bin/bash
# Read-only check: opens the main forms as a coordinator, a sales user and a manager
# on staging and reports any field a role can't read. Uses a temporary user and rolls
# everything back, so nothing is saved.
cd /opt/wahy-erp/deploy/staging || exit 1
docker compose exec -T odoo /entrypoint.sh odoo shell -d wahy_staging --no-http --log-level=warn > /tmp/rolecheck.log 2>&1 <<'PY'
from odoo import Command
roles = {
    "coordination": "wahy_core.group_wahy_coordination",
    "sales": "wahy_core.group_wahy_sales",
    "management": "wahy_core.group_wahy_management",
}
models = ["wahy.teacher", "wahy.family", "wahy.child", "wahy.session", "wahy.subject",
          "wahy.billing.package", "wahy.signup", "wahy.agent.booking.request"]
base = env.ref("base.group_user")
for role, xid in roles.items():
    group = env.ref(xid, raise_if_not_found=False)
    if not group:
        print("ROLE", role, "group not found")
        continue
    user = env["res.users"].create({"name": "Check " + role, "login": "rolecheck_" + role,
                                    "group_ids": [Command.set([base.id, group.id])]})
    print("ROLE", role)
    for model in models:
        if model not in env:
            continue
        Model = env[model].with_user(user)
        if not Model.has_access("read"):
            print("NO", role, model, "(no access to this screen, as designed)")
            continue
        for kind in (["lesson", "trial"] if model == "wahy.session" else [None]):
            domain = [("kind", "=", kind)] if kind else []
            rec = Model.search(domain, limit=1)
            label = model + (" " + kind if kind else "")
            if not rec:
                print("NO", role, label, "(no record visible)")
                continue
            try:
                fields = rec.get_views([(False, "form")])["models"][model]["fields"]
                spec = {}
                for name in fields:
                    if name not in rec._fields:
                        continue
                    spec[name] = {"fields": {"display_name": {}}} if rec._fields[name].type == "many2one" else {}
                try:
                    rec.web_read(spec)
                    print("OK", role, label)
                except Exception as exc:
                    bad = []
                    for name, sub in spec.items():
                        try:
                            rec.invalidate_recordset()
                            rec.web_read({name: sub})
                        except Exception as one:
                            bad.append(name)
                    print("ERR", role, label, type(exc).__name__)
                    print("FIELD", role, label, ", ".join(bad))
            except Exception as exc:
                print("ERR", role, label, type(exc).__name__, str(exc)[:160])
            env.invalidate_all()
env.cr.rollback()
print("DONE nothing was saved")
PY
grep -E '^(ROLE|OK|NO|ERR|FIELD|DONE)' /tmp/rolecheck.log || { echo "!! the check did not run; last lines:"; tail -15 /tmp/rolecheck.log; }
