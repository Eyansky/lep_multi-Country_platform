from datetime import date

from records.models import BeneficiaryRecord

Status = BeneficiaryRecord.Status


def entries(active=0, pending=0, rejected=0, registered=date(2026, 1, 1)):
    """(status, date) pairs for the given number of records in each status."""
    return [
        (status, registered)
        for status, total in (
            (Status.ACTIVE, active),
            (Status.PENDING, pending),
            (Status.REJECTED, rejected),
        )
        for _ in range(total)
    ]
