class InvalidTransition(Exception):
    """A domain operation was refused because of the target's current state."""
