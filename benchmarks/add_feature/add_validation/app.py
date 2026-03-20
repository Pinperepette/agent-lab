"""Simple user registration — needs input validation added."""


def register_user(name: str, email: str, age: int) -> dict:
    """Register a new user.

    TODO: No validation at all. Needs:
    - name: non-empty, 2-50 chars, no special chars
    - email: valid format
    - age: 13-120
    Should raise ValueError with clear message on invalid input.
    """
    return {
        "name": name,
        "email": email,
        "age": age,
        "status": "active",
    }


def update_email(user: dict, new_email: str) -> dict:
    """Update user email.

    TODO: needs email validation.
    """
    user["email"] = new_email
    return user
