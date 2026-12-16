"""Locust load test targeting the redirect hot path and URL creation endpoint."""

import os
import random

from locust import HttpUser, between, task


class UrlShortenerUser(HttpUser):
    """Simulates realistic read-heavy traffic (10:1 redirect-to-create ratio)."""

    wait_time = between(0.05, 0.25)

    def on_start(self) -> None:
        """Seed one short URL per virtual user to exercise cached redirects."""
        self.api_key = os.getenv("LOAD_TEST_API_KEY", "dev-local-api-key-1234567890")
        self.short_codes: list[str] = []

        resp = self.client.post(
            "/api/v1/urls",
            headers={"X-API-Key": self.api_key},
            json={"original_url": "https://example.com/load-test-target"},
            name="/api/v1/urls [seed]",
        )
        if resp.status_code == 201:
            self.short_codes.append(resp.json()["short_code"])

    @task(10)
    def redirect_hot_path(self) -> None:
        """Exercise GET /{short_code} without following external redirects."""
        if not self.short_codes:
            return
        code = random.choice(self.short_codes)  # noqa: S311
        with self.client.get(
            f"/{code}",
            allow_redirects=False,
            name="/{short_code} [redirect]",
            catch_response=True,
        ) as response:
            if response.status_code in (301, 302):
                response.success()
            else:
                response.failure(f"Unexpected status {response.status_code}")

    @task(1)
    def create_short_url(self) -> None:
        """Exercise authenticated link creation."""
        suffix = random.randint(1, 1_000_000)  # noqa: S311
        with self.client.post(
            "/api/v1/urls",
            headers={"X-API-Key": self.api_key},
            json={"original_url": f"https://example.com/items/{suffix}"},
            name="/api/v1/urls [create]",
            catch_response=True,
        ) as response:
            if response.status_code == 201:
                self.short_codes.append(response.json()["short_code"])
                response.success()
            elif response.status_code == 429:
                # Rate limit responses are expected under high write concurrency.
                response.success()
            else:
                response.failure(f"Unexpected status {response.status_code}")
