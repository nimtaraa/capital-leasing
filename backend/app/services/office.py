from datetime import datetime, time
from zoneinfo import ZoneInfo

from app.core.config import Settings


class OfficeService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def status(self, now: datetime | None = None) -> dict:
        now = (now or datetime.now(ZoneInfo('Asia/Colombo'))).astimezone(ZoneInfo('Asia/Colombo'))
        if not self.settings.office_open:
            return {'configured': False, 'is_open': None, 'timezone': 'Asia/Colombo'}
        weekdays = {int(day.strip()) for day in self.settings.office_weekdays.split(',')}
        holidays = {value.strip() for value in self.settings.office_holidays.split(',')}
        opening = time.fromisoformat(self.settings.office_open)
        closing = time.fromisoformat(self.settings.office_close)
        return {
            'configured': True,
            'is_open': (now.weekday() in weekdays and now.date().isoformat() not in holidays
                        and opening <= now.time() < closing),
            'timezone': 'Asia/Colombo',
        }
