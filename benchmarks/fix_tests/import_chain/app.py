"""Main app — imports from broken modules."""
from utils import format_name, parse_config
from db import get_user, save_user


def greet_user(user_id: int) -> str:
    user = get_user(user_id)
    if not user:
        return "User not found"
    return f"Hello, {format_name(user['first_name'], user['last_name'])}!"


def update_user_settings(user_id: int, raw_config: str) -> dict:
    config = parse_config(raw_config)
    user = get_user(user_id)
    if not user:
        return {"error": "not found"}
    user["settings"] = config
    save_user(user)
    return user
