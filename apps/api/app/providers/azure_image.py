import base64

import httpx

from app.core.config import Settings


class ImageRateLimited(Exception):
    pass


class ImageGenerationFailed(Exception):
    pass


class ImageGenerationTimedOut(ImageGenerationFailed):
    pass


async def generate_image(
    settings: Settings, prompt: str, size: str, quality: str, output_format: str,
    background: str = "auto",
) -> bytes:
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                settings.azure_image_endpoint,
                headers={"api-key": settings.azure_image_api_key},
                json={
                    "model": settings.azure_image_deployment,
                    "prompt": prompt,
                    "size": size,
                    "quality": quality,
                    "output_format": output_format,
                    **({"background": background} if background != "auto" else {}),
                    **({"output_compression": 85} if output_format == "jpeg" else {}),
                },
            )
        if response.status_code == 429:
            raise ImageRateLimited
        response.raise_for_status()
        data = base64.b64decode(response.json()["data"][0]["b64_json"], validate=True)
    except httpx.TimeoutException:
        raise ImageGenerationTimedOut from None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, IndexError, TypeError):
        raise ImageGenerationFailed from None
    signature = b"\xff\xd8\xff" if output_format == "jpeg" else b"\x89PNG\r\n\x1a\n"
    if not data.startswith(signature):
        raise ImageGenerationFailed
    return data
