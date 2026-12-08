from datetime import date, datetime

import pytest

from salik.calendar import make_calendar
from salik.config import DUBAI_TZ


@pytest.fixture
def cal():
    """Synthetic calendar: Ramadan 2030-01-07..2030-01-20, holiday Sun 2030-01-27."""
    return make_calendar(
        ramadan=[(date(2030, 1, 7), date(2030, 1, 20))],
        holidays=[date(2030, 1, 27)],
    )


def dubai(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=DUBAI_TZ)
