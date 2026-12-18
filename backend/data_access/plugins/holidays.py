"""
Public holidays plugin (data access tier).

The first plugin in Nexus that calls a live external service rather than
reading a fixture. It uses Nager.Date, a free public-holiday API that
needs no key and no OAuth, which makes it a genuine external integration
that a reviewer can run without obtaining credentials.

Why this one. The other four plugins target services whose APIs require
OAuth and restricted scopes, so demonstrating them end to end needs
accounts we cannot ship. A holiday feed proves the part that was actually
in question: that the ServicePlugin interface accommodates a real HTTP
client, with timeouts, failures and response parsing, and that the tiers
above it cannot tell the difference.

It is also useful rather than decorative. Knowing a public holiday falls
inside the week changes what "what is due this week" means.
"""

import json
import urllib.error
import urllib.request
from datetime import date, datetime

from .base import PluginError, Priority, ServiceKind, ServicePlugin, WorkItem

API_URL = "https://date.nager.at/api/v3/PublicHolidays/{year}/{country}"
DEFAULT_COUNTRY = "US"
TIMEOUT_SECONDS = 6


class HolidaysPlugin(ServicePlugin):
    """Public holidays for the configured country.

    Unlike the fixture-backed plugins this one performs network I/O, so it
    carries the failure handling a live integration needs: a timeout, a
    narrow set of caught exceptions, and PluginError on the way out so the
    application tier can drop this source and still answer from the rest.

    A request can span two calendar years, so the window is expanded to
    every year it touches and the results are merged.
    """

    def __init__(self, country: str = DEFAULT_COUNTRY) -> None:
        self.country = country

    @property
    def name(self) -> str:
        return "holidays"

    @property
    def kind(self) -> ServiceKind:
        return ServiceKind.CALENDAR

    @property
    def display_name(self) -> str:
        return "Public Holidays"

    @property
    def requires_auth(self) -> bool:
        # Nager.Date is open; no credential to store or refresh.
        return False

    def _fetch_year(self, year: int) -> list[dict]:
        """Request one year of holidays. Raises PluginError on failure."""
        url = API_URL.format(year=year, country=self.country)
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raise PluginError(self.name, f"service returned {error.code}") from error
        except urllib.error.URLError as error:
            raise PluginError(self.name, f"service unreachable ({error.reason})") from error
        except (TimeoutError, OSError) as error:
            raise PluginError(self.name, f"request failed ({error})") from error
        except json.JSONDecodeError as error:
            raise PluginError(self.name, "service returned malformed JSON") from error

    def fetch_items(self, start: date, end: date, limit: int = 50) -> list[WorkItem]:
        """Return holidays falling between start and end, inclusive."""
        items: list[WorkItem] = []

        for year in range(start.year, end.year + 1):
            for record in self._fetch_year(year):
                raw_date = record.get("date")
                if not raw_date:
                    continue
                try:
                    holiday_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
                except ValueError:
                    # One malformed record should not discard the rest.
                    continue

                if not (start <= holiday_date <= end):
                    continue

                items.append(
                    WorkItem(
                        item_id=f"{self.country}-{raw_date}",
                        source=self.name,
                        title=record.get("localName") or record.get("name") or "Public holiday",
                        due=holiday_date,
                        priority=Priority.LOW,
                        url=None,
                        extra={
                            "country": self.country,
                            "national": record.get("global", True),
                            "english_name": record.get("name"),
                        },
                    )
                )

        return items[:limit]
