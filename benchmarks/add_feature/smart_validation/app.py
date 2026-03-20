"""User creation — no validation implemented yet."""


def create_user(email, age):
    """Create a new user.

    No validation. Accepts anything.
    """
    return {"email": email, "age": age}
