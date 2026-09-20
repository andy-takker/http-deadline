from http_deadline.domains.entities import FailureKind


class AttemptFailure(Exception):
    """A single adapter call did not produce a fully read response.

    Raised by the HTTP adapter for transport errors, per-attempt timeouts and
    payload limits. Never raised for an HTTP status: statuses are returned and
    classified by the retry policy.
    """

    def __init__(
        self,
        kind: FailureKind,
        detail: str,
        *,
        status: int | None = None,
    ) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail
        self.status = status


class HarnessError(Exception):
    """The experiment itself broke: server, recorder or a scenario gate."""
