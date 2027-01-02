"""Entry point for Dova-Manager, the account/API-key management endpoint.

Run with ``python -m dova.manager.main``. Opens the Connect Accounts dialog
over a small root window; sessions persist in the OS keyring (or the gitignored
``manager_sessions.json`` fallback).
"""

import logging
import sys

from dova.config import MANAGER_OAUTH_CONFIG_PATH, MANAGER_SESSIONS_PATH
from dova.logging_setup import configure_logging
from dova.manager.keys import SessionStore
from dova.manager.login import AccountManager

logger = logging.getLogger("dova.manager.main")


def main() -> None:
    """Launch the Dova-Manager window."""
    configure_logging()
    logger.info("Starting Dova-Manager on %s", sys.platform)
    try:
        import tkinter as tk  # noqa: PLC0415 - availability is checked here so a missing tkinter exits cleanly instead of crashing

        from dova.manager.ui.dialog import AccountsDialog  # noqa: PLC0415 - lazy UI import keeps the tkinter-free import of dova.manager working
    except ImportError:
        logger.warning("tkinter is not available; Dova-Manager is a UI tool and cannot start.")
        sys.exit(1)
    if SessionStore().backend_name == "local_file":
        logger.warning(
            "keyring is not installed; sessions will be stored in %s with Base64 file fallback.",
            MANAGER_SESSIONS_PATH,
        )

    root = tk.Tk()
    root.title("Dova-Manager")
    root.geometry("360x90")
    root.configure(bg="#18181b")
    manager = AccountManager(config_path=MANAGER_OAUTH_CONFIG_PATH)
    AccountsDialog(root, manager=manager)

    try:
        root.mainloop()
    except KeyboardInterrupt:
        logger.warning("Keyboard interrupt received; closing Dova-Manager")
    logger.info("Dova-Manager stopped")


if __name__ == "__main__":
    main()
