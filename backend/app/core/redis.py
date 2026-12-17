"""Optional Redis client (legacy: Redis is optional; callers fall back to in-memory behaviour when absent)."""

from redis.asyncio import Redis

from app.config import Settings


def build_redis(settings: Settings) -> Redis | None:
    if settings.REDIS_URL is not None:
        return Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True)
    if settings.REDIS_HOST:
        return Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            username=settings.REDIS_USERNAME,
            password=settings.REDIS_PASSWORD.get_secret_value() if settings.REDIS_PASSWORD else None,
            decode_responses=True,
        )
    return None
