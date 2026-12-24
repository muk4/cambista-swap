import logging

OWN_LOG = "cambista"


def show_own_log() -> None:
    log = logging.getLogger(OWN_LOG)
    log.setLevel(logging.INFO)

    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
        log.addHandler(handler)
