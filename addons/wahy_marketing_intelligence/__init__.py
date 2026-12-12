from . import controllers, models, services, wizard


def post_init_hook(env):
    """Give every existing customer an attribution row (most start as unknown source)."""
    env["wahy.family"].sudo()._mi_recompute_all()
