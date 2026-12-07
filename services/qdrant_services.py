import httpx
from qdrant_client import AsyncQdrantClient
from logging_config import get_logger
from config.settings import settings

logger = get_logger()

# REST httpx default keepalive_expiry is 5s — idle chats paid a fresh TLS handshake to us-east-1.
_QDRANT_KEEPALIVE_EXPIRY_SECONDS = 60.0
_QDRANT_HTTPX_LIMITS = httpx.Limits(
    max_connections=20,
    max_keepalive_connections=10,
    keepalive_expiry=_QDRANT_KEEPALIVE_EXPIRY_SECONDS,
)
_QDRANT_GRPC_OPTIONS = {
    "grpc.keepalive_time_ms": 30_000,
    "grpc.keepalive_timeout_ms": 10_000,
    "grpc.keepalive_permit_without_calls": 1,
    "grpc.http2.max_pings_without_data": 0,
    "grpc.http2.min_time_between_pings_ms": 10_000,
}

# Module-level Qdrant client (initialized during application startup)
qdrant_client: AsyncQdrantClient = None
_qdrant_transport: str = "rest"


def get_qdrant_transport() -> str:
    """Return the active Qdrant transport: ``grpc`` or ``rest``."""
    return _qdrant_transport


def _qdrant_client_kwargs(*, prefer_grpc: bool) -> dict:
    kwargs: dict = {
        "url": settings.QDRANT_CLUSTER_ENDPOINT,
        "api_key": settings.QDRANT_API_KEY,
        "timeout": 10,
        "prefer_grpc": prefer_grpc,
        "http2": True,
        "limits": _QDRANT_HTTPX_LIMITS,
    }
    if prefer_grpc:
        kwargs["grpc_options"] = _QDRANT_GRPC_OPTIONS
    return kwargs


async def get_qdrant_client() -> AsyncQdrantClient:
    """
    Initialize and configure the Qdrant client.
    Prefers a persistent gRPC channel (binary, HTTP/2 keep-alive). Falls back to REST
    with a long-lived httpx pool if gRPC (port 6334) is unreachable.
    Raises an exception if Qdrant is unavailable - server will not start without Qdrant.
    """
    global _qdrant_transport
    grpc_client: AsyncQdrantClient | None = None
    try:
        grpc_client = AsyncQdrantClient(**_qdrant_client_kwargs(prefer_grpc=True))
        await grpc_client.get_collections()
        _qdrant_transport = "grpc"
        logger.info(
            f"Connected to Qdrant via gRPC at {settings.QDRANT_CLUSTER_ENDPOINT} "
            f"(keepalive={_QDRANT_GRPC_OPTIONS['grpc.keepalive_time_ms']}ms)"
        )
        return grpc_client
    except Exception as grpc_error:
        logger.warning(
            f"Qdrant gRPC unavailable ({grpc_error}); falling back to REST keep-alive"
        )
        if grpc_client is not None:
            try:
                await grpc_client.close()
            except Exception:
                pass

    try:
        client = AsyncQdrantClient(**_qdrant_client_kwargs(prefer_grpc=False))
        await client.get_collections()
        _qdrant_transport = "rest"
        logger.info(
            f"Connected to Qdrant via REST at {settings.QDRANT_CLUSTER_ENDPOINT} "
            f"(keepalive={_QDRANT_KEEPALIVE_EXPIRY_SECONDS:.0f}s, http2=True)"
        )
        return client
    except Exception as e:
        logger.error(f"Failed to connect to Qdrant at {settings.QDRANT_CLUSTER_ENDPOINT}: {e}")
        raise


async def initialize_qdrant_client():
    """
    Initialize the Qdrant client connection.
    This should be called during application startup.
    Raises an exception if Qdrant is unavailable - server will not start without Qdrant.
    
    Raises:
        RuntimeError: If unable to connect to Qdrant server
    """
    global qdrant_client
    try:
        qdrant_client = await get_qdrant_client()
        # logger.info("Qdrant client initialized successfully.")
    except Exception as e:
        logger.error(f"Failed to initialize Qdrant connection. Server cannot start without Qdrant.")
        raise RuntimeError(f"Qdrant connection failed: {e}. Server requires Qdrant to be running.") from e


async def close_qdrant_client():
    """
    Close the Qdrant client connection.
    This should be called during application shutdown.
    """
    global qdrant_client, _qdrant_transport
    if qdrant_client is not None:
        try:
            await qdrant_client.close()
            logger.info("Qdrant client connection closed.")
        except Exception as e:
            logger.warning(f"Error closing Qdrant client: {e}")
        finally:
            qdrant_client = None
            _qdrant_transport = "rest"


def get_qdrant_client_instance() -> AsyncQdrantClient:
    """
    Get the initialized Qdrant client instance.
    
    Returns:
        AsyncQdrantClient: Qdrant client instance for async operations
        
    Raises:
        RuntimeError: If Qdrant client is not initialized
    """
    if qdrant_client is None:
        raise RuntimeError("Qdrant client is not initialized. Call initialize_qdrant_client() first.")
    
    return qdrant_client

