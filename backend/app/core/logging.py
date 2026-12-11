import logging


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    # Avoid logging provider request URLs or headers.
    logging.getLogger('httpx').setLevel(logging.WARNING)
