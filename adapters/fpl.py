import time
import httpx
from typing import Any

BASE_URL = "https://fantasy.premierleague.com/api"

class FPLAdapter:
    def __init__(self, cache_ttl: int = 900):
        self.cache_ttl = cache_ttl  # 15 minutes default
        self._cache: dict[str, tuple[float, Any]] = {}

    async def _get(self, path: str, ttl: int | None = None) -> Any:
        # Ensure trailing slash so FPL API doesn't 301 redirect
        if not path.endswith("/"):
            path = f"{path}/"
        url = f"{BASE_URL}/{path}"

        now = time.time()
        max_age = self.cache_ttl if ttl is None else ttl
        if url in self._cache:
            ts, data = self._cache[url]
            if now - ts < max_age:
                return data

        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            self._cache[url] = (now, data)
            return data

    async def get_bootstrap(self) -> dict[str, Any]:
        return await self._get("bootstrap-static/", ttl=1800)

    async def get_league_standings(self, league_id: int) -> dict[str, Any]:
        return await self._get(f"leagues-classic/{league_id}/standings/", ttl=300)

    async def get_entry_summary(self, entry_id: int) -> dict[str, Any]:
        return await self._get(f"entry/{entry_id}/", ttl=300)

    async def get_entry_history(self, entry_id: int) -> dict[str, Any]:
        return await self._get(f"entry/{entry_id}/history/", ttl=300)

    async def get_entry_transfers(self, entry_id: int) -> list[dict[str, Any]]:
        return await self._get(f"entry/{entry_id}/transfers/", ttl=300)

    async def get_entry_picks(self, entry_id: int, gw: int) -> dict[str, Any]:
        return await self._get(f"entry/{entry_id}/event/{gw}/picks/", ttl=300)
