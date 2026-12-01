def post_init_hook(env):
    env['approval.category']._ensure_equipment_categories()
