"""Shared validity rules for preview, publication and renewal."""

import re
from datetime import timedelta
from typing import Literal

Period = Literal['default', '1', '2', '3', '5', 'never']
SENSITIVE = re.compile(
    r'\b(?:rates?|fees?|interest|charges?|commission|penalties|penalty|apr|aer|'
    r'tariffs?|surcharges?|discounts?|promotions?|offers? valid|valid until|expires?|'
    r'per annum|installments?|instalments?|lkr|rs\s*\.?)\b'
    r'|%|පොලී|පොලිය|ගාස්තු|දඩ මුදල්|வட்டி|கட்டணம்',
    re.IGNORECASE,
)


class ReviewError(ValueError):
    """A safe, actionable message for an administrator."""

    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def extracted(text):
    # The website's page loader begins every document with a spurious percentage.
    return re.sub(r'(?im)^\s*0%\s*Skip to main content\s*', '', text, count=1).strip()


def sensitive(doc, category, text):
    labels = f'{doc["category"]} {category}'.replace('_', ' ')
    return 'fixed deposit' in labels or bool(SENSITIVE.search(f'{labels} {doc["title"]} {text}'))


def expiry(settings, now, restricted, period='default', explicit=None):
    if explicit is not None and period != 'default':
        raise ReviewError('Choose a duration or a date, not both.')
    if period == 'never' and not restricted:
        return None
    try:
        maximum = now.replace(year=now.year + 5)
    except ValueError:  # Leap day
        maximum = now.replace(year=now.year + 5, day=28)
    if restricted:
        maximum = now + timedelta(days=settings.knowledge_sensitive_days)
    if explicit is not None:
        if explicit <= now:
            raise ReviewError('Choose a future expiry date.')
        if explicit > maximum:
            limit = f'{settings.knowledge_sensitive_days} days' if restricted else '5 years'
            raise ReviewError(f'Expiry exceeds {limit}. Choose automatic expiry.')
        return explicit
    if restricted:
        return maximum
    if period == 'default':
        return now + timedelta(days=settings.knowledge_expiry_days)
    year = now.year + int(period)
    try:
        return now.replace(year=year)
    except ValueError:
        return now.replace(year=year, day=28)
