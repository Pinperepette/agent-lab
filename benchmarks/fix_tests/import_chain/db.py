"""Fake database — has bugs."""

_USERS = {
    1: {"id": 1, "first_name": "Alice", "last_name": "Smith", "settings": {}},
    2: {"id": 2, "first_name": "Bob", "last_name": None, "settings": {}},  # BUG: last_name is None
    3: {"id": 3, "first_name": None, "last_name": "Johnson", "settings": {}},  # BUG: first_name is None
}


def get_user(user_id: int) -> dict:
    return _USERS.get(user_id)  # Returns None for missing users


def save_user(user: dict) -> None:
    _USERS[user["id"]] = user
