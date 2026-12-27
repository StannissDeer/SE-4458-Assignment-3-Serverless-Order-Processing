"""Business errors shared by all Lambda functions.

Step Functions sees the Python class name as the error name, so the names below
are what the Retry and Catch blocks in the ASL files refer to. Renaming a class
here means renaming it there too.
"""


class InsufficientStockError(Exception):
    """Not enough stock when reserving. Catch -> reject."""


class InventoryConflictError(Exception):
    """Another transaction touched the same items at the same moment. Retry."""


class TemporaryPaymentError(Exception):
    """The payment provider is temporarily unavailable. Retry."""


class PermanentPaymentError(Exception):
    """The payment was declined. Catch -> release stock and reject."""


class ConfirmationError(Exception):
    """The order could not be confirmed. Retry, then Catch -> refund."""


class NotificationError(Exception):
    """The notification failed. Catch -> record it, the order stays confirmed."""
