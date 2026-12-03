"""Run the durable notification worker independently of FastAPI."""

import argparse
import logging
import os
import time

from sqlalchemy.exc import OperationalError, TimeoutError

from app.config import load_settings
from app.data.database import create_engine_from_settings, create_session_factory
from app.integrations.resend import Resend
from app.logging import configure_logging
from app.services.notifications import ConfirmationWorker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", help="Process one specific due notification and exit.")
    args = parser.parse_args()
    configure_logging()
    key, sender = os.getenv("RESEND_API_KEY"), os.getenv("RESEND_FROM")
    if not key or not sender:
        raise SystemExit("Set RESEND_API_KEY and RESEND_FROM for the email worker.")
    engine = create_engine_from_settings(load_settings())
    worker = ConfirmationWorker(create_session_factory(engine), Resend(key), sender)
    try:
        if args.job:
            if not worker.run_once(args.job):
                raise SystemExit("The selected job is absent, terminal, or not yet due.")
            return
        while True:
            try:
                if worker.run_once():
                    continue
            except (OperationalError, TimeoutError):
                logging.getLogger("bestapp.worker").warning("worker_database_unavailable")
            time.sleep(1)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
