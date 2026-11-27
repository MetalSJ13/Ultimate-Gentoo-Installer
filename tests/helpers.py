import logging

from ugi import log


def quiet_logging() -> None:
    log.setup(None, quiet_output=True)
    for h in logging.getLogger("ugi").handlers:
        h.setLevel(logging.CRITICAL + 1)
