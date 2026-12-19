class ApplicationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class CheckerFailure(Exception):
    def __init__(self, code: str, *, retryable: bool) -> None:
        self.code = code
        self.retryable = retryable
        super().__init__(code)


def is_retryable_http_status(status: int) -> bool:
    return status in (408, 429) or 500 <= status < 600
