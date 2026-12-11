from dataclasses import dataclass


@dataclass(frozen=True)
class Lease:
    reference: str
    balance_minor_units: int
    currency: str = 'LKR'
    demo: bool = True
