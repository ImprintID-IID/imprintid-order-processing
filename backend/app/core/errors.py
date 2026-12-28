class AppError(Exception):
    """An expected problem with a message that is safe to show to the employee."""

    def __init__(self, status: int, code: str, message: str, *, headers: dict[str, str] | None = None, **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra
        self.headers = headers or {}


def not_found(what: str = "record") -> AppError:
    return AppError(404, "not_found", f"This {what} doesn’t exist, or you don’t have access to it.")


def invalid(message: str, code: str = "invalid", **extra) -> AppError:
    return AppError(422, code, message, **extra)


def conflict(message: str, code: str = "conflict", **extra) -> AppError:
    return AppError(409, code, message, **extra)
