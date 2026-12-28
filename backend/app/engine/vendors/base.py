from collections.abc import Sequence

from ...models import OrderLine
from ..issues import Issue


class VendorWorkflow:
    """One vendor category. Override check() to add that vendor's rules."""

    key: str
    # False until the Orders Team has confirmed the vendor's rules. Shown in Configuration.
    rules_confirmed = False

    def check(self, lines: Sequence[OrderLine]) -> list[Issue]:
        """Rules for minimum quantity, imprint, charges, lead time and so on."""
        return []
