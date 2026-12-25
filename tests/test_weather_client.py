import unittest
import httpx

from weather_client import NotFoundError, WeatherClient, WeatherError

FORECAST_URL = "https://api.weather.gov/gridpoints/AKQ/45,76/forecast"


def make_client(handler, **options):
    return WeatherClient(
        "(test-app, test@example.com)",
        transport=httpx.MockTransport(handler),
        sleep=lambda seconds: None,
        **options,
    )


class ForecastTests(unittest.TestCase):
    def test_follows_the_url_from_points(self):
        seen = []

        def handler(request):
            seen.append(request)
            if request.url.path.startswith("/points/"):
                return httpx.Response(200, json={"properties": {"forecast": FORECAST_URL}})
            return httpx.Response(200, json={"properties": {"periods": [{"name": "Tonight"}]}})

        periods = make_client(handler).get_forecast(37.54071, -77.436)

        self.assertEqual(periods, [{"name": "Tonight"}])
        self.assertEqual(seen[0].url.path, "/points/37.5407,-77.4360")
        self.assertEqual(str(seen[1].url), FORECAST_URL)
        self.assertEqual(seen[0].headers["User-Agent"], "(test-app, test@example.com)")

    def test_refuses_a_forecast_url_on_another_host(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={"properties": {"forecast": "https://evil.example/x"}})

        with self.assertRaisesRegex(WeatherError, "unexpected host"):
            make_client(handler).get_forecast(37.5, -77.4)
        self.assertEqual(len(calls), 1)

    def test_looks_up_a_location_only_once(self):
        paths = []

        def handler(request):
            paths.append(request.url.path)
            if request.url.path.startswith("/points/"):
                return httpx.Response(200, json={"properties": {"forecast": FORECAST_URL}})
            return httpx.Response(200, json={"properties": {"periods": []}})

        client = make_client(handler)
        client.get_forecast(37.5407, -77.4360)
        client.get_forecast(37.5407, -77.4360)

        lookups = [path for path in paths if path.startswith("/points/")]
        self.assertEqual(len(lookups), 1)
        self.assertEqual(len(paths), 3)  # one lookup, two fresh forecasts

    def test_looks_up_a_location_again_after_a_day(self):
        now = 0
        lookups = []

        def handler(request):
            if request.url.path.startswith("/points/"):
                lookups.append(request)
                return httpx.Response(200, json={"properties": {"forecast": FORECAST_URL}})
            return httpx.Response(200, json={"properties": {"periods": []}})

        client = make_client(handler, clock=lambda: now)
        client.get_forecast(37.5407, -77.4360)
        now = 24 * 60 * 60 + 1
        client.get_forecast(37.5407, -77.4360)

        self.assertEqual(len(lookups), 2)


class AlertTests(unittest.TestCase):
    def test_sends_state_and_returns_properties(self):
        def handler(request):
            self.assertEqual(request.url.params["area"], "VA")
            return httpx.Response(
                200, json={"features": [{"properties": {"event": "Flood Warning"}}]}
            )

        alerts = make_client(handler).get_active_alerts("va")
        self.assertEqual(alerts, [{"event": "Flood Warning"}])


class RetryTests(unittest.TestCase):
    def test_retries_temporary_errors(self):
        for status in (429, 503):
            with self.subTest(status=status):
                replies = [httpx.Response(status), httpx.Response(200, json={"features": []})]
                client = make_client(lambda request: replies.pop(0))
                self.assertEqual(client.get_active_alerts("VA"), [])
                self.assertEqual(replies, [])

    def test_gives_up_after_three_attempts(self):
        calls = []

        def handler(request):
            calls.append(request)
            raise httpx.ConnectTimeout("too slow")

        with self.assertRaises(WeatherError):
            make_client(handler).get_active_alerts("VA")
        self.assertEqual(len(calls), 3)

    def test_does_not_retry_permanent_errors(self):
        for status, error in ((404, NotFoundError), (400, WeatherError)):
            with self.subTest(status=status):
                calls = []

                def handler(request):
                    calls.append(request)
                    return httpx.Response(status)

                with self.assertRaises(error):
                    make_client(handler).get_forecast(37.5, -77.4)
                self.assertEqual(len(calls), 1)


class InputTests(unittest.TestCase):
    def test_rejects_bad_input_before_calling(self):
        def handler(request):
            self.fail("should not have called the API")

        client = make_client(handler)
        with self.assertRaises(ValueError):
            client.get_forecast(200, 0)
        with self.assertRaises(ValueError):
            client.get_active_alerts("Virginia")

    def test_user_agent_is_required(self):
        with self.assertRaises(ValueError):
            WeatherClient("")


if __name__ == "__main__":
    unittest.main()
