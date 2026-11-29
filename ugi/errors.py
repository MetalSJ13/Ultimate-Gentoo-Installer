class UgiError(Exception):
    """An error with a message meant for the user (no traceback)."""


class CommandError(UgiError):
    def __init__(self, display: str, returncode: int):
        self.display = display
        self.returncode = returncode
        super().__init__(f"Command failed (exit {returncode}): {display}")
