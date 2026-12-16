{
    "name": "Wahy Inbox: AI agents with roles",
    "summary": "Reception, sales and after-sales agents that route and hand a chat to each other by the family's "
               "state, draft replies from the records through the Wahy AI Hub, and suggest free trial times",
    "author": "Wahy Academy",
    "version": "20.0.1.11.0",
    "category": "Education",
    "depends": ["wahy_inbox_plus", "wahy_ai_hub", "mail"],
    "data": ["security/agents.xml", "security/ir.access.csv", "data/roles.xml", "views/roles.xml", "views/knowledge.xml", "views/context_log.xml",
             "data/analysis.xml", "views/analysis.xml", "views/examples.xml", "data/examples.xml", "data/checks.xml",
             "data/agent_users.xml", "views/booking_request.xml"],
    "assets": {"web.assets_backend": ["wahy_inbox_agents/static/src/*"]},
    "post_init_hook": "post_init_hook",
    "license": "Other proprietary",
    "installable": True,
}
