import os
import random
import time

import httpx

BASE_URL = "https://api.weather.gov"
RETRY_STATUSES = {429, 500, 502, 503, 504}
LOCATION_CACHE_SECONDS = 24 * 60 * 60


class WeatherError(Exception):
    """The weather service could not give us a usable answer."""


class NotFoundError(WeatherError):
    """The weather service has no data for this request (404)."""


class WeatherClient:
    def __init__(self, user_agent, *, transport=None, max_attempts=3, sleep=time.sleep, clock=time.monotonic):
        if not user_agent:
            raise ValueError("NWS requires a User-Agent that identifies your app")
        self._max_attempts = max_attempts
        self._sleep = sleep
        self._clock = clock
        self._forecast_urls = {}  # location -> (forecast URL, time it expires)
        self._http = httpx.Client(
            base_url=BASE_URL,
            headers={"User-Agent": user_agent, "Accept": "application/geo+json"},
            timeout=httpx.Timeout(10.0, connect=5.0),
            transport=transport,  # tests pass a fake one here
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self._http.close()

    def get_forecast(self, latitude, longitude):
        if not -90 <= latitude <= 90:
            raise ValueError("latitude must be between -90 and 90")
        if not -180 <= longitude <= 180:
            raise ValueError("longitude must be between -180 and 180")
        forecast = self._get(self._forecast_url(f"{latitude:.4f},{longitude:.4f}"))
        return self._require(forecast, "periods")

    def _forecast_url(self, location):
        """Look up a location's forecast URL, remembering it for a day."""
        url, expires = self._forecast_urls.get(location, (None, 0))
        if url is None or self._clock() >= expires:
            url = self._require(self._get(f"/points/{location}"), "forecast")
            self._forecast_urls[location] = (url, self._clock() + LOCATION_CACHE_SECONDS)
        return url

    def get_active_alerts(self, state):
        """Return active alerts for a two-letter state code, such as VA."""
        state = state.strip().upper()
        if not (len(state) == 2 and state.isascii() and state.isalpha()):
            raise ValueError("state must be a two-letter code")

        data = self._get("/alerts/active", params={"area": state})
        try:
            return [feature["properties"] for feature in data["features"]]
        except (KeyError, TypeError) as exc:
            raise WeatherError("Unexpected alerts response") from exc

    def _get(self, url, params=None):
        """GET with retries. Safe to retry because GET changes nothing."""
        target = self._http.base_url.join(url)
        if (target.scheme, target.host, target.port) != ("https", "api.weather.gov", None):
            raise WeatherError("Refusing to call an unexpected host")

        for attempt in range(1, self._max_attempts + 1):
            try:
                response = self._http.get(target, params=params)
            except httpx.TransportError as exc:
                if attempt == self._max_attempts:
                    raise WeatherError("Could not reach the weather service") from exc
            else:
                if response.status_code == 404:
                    raise NotFoundError("No weather data for that request")
                if response.is_success:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise WeatherError("Response was not valid JSON") from exc
                if (
                    response.status_code not in RETRY_STATUSES
                    or attempt == self._max_attempts
                ):
                    raise WeatherError(f"Weather service returned {response.status_code}")

            # Wait about 1s, 2s, 4s... The random part stops clients retrying in sync.
            self._sleep(2 ** (attempt - 1) + random.random())

        raise ValueError("max_attempts must be at least 1")

    @staticmethod
    def _require(data, key):
        try:
            return data["properties"][key]
        except (KeyError, TypeError) as exc:
            raise WeatherError(f"Response was missing '{key}'") from exc


if __name__ == "__main__":
    with WeatherClient(os.environ.get("NWS_USER_AGENT")) as client:
        print("Richmond, VA forecast")
        for period in client.get_forecast(37.5407, -77.4360)[:3]:
            print(f"  {period['name']}: {period['shortForecast']}, "
                  f"{period['temperature']}{period['temperatureUnit']}")

        alerts = client.get_active_alerts("VA")
        print(f"\nActive Virginia alerts: {len(alerts)}")
        for alert in alerts[:5]:
            print(f"  [{alert['severity']}] {alert['event']}: {alert['areaDesc']}")
