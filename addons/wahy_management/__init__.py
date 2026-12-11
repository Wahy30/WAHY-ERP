from . import models
from . import wizard


def post_init_hook(env):
    models.people_links.link_existing_people(env)
