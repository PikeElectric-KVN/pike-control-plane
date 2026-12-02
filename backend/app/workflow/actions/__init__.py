class ActionError(RuntimeError):
    """Raised by an action handler to signal failure while preserving partial logs.

    Handlers that build up step-by-step log output before failing should raise this
    instead of a plain RuntimeError so the engine can persist the log_lines they
    accumulated (the resolved recipient, subject, attachments, etc.). Without this
    those diagnostic logs are lost when the exception propagates.
    """

    def __init__(self, message: str, logs: str | None = None):
        super().__init__(message)
        self.logs = logs
