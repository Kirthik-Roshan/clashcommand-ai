from collections.abc import AsyncIterator
from dataclasses import dataclass
from io import BytesIO

from fastapi import HTTPException, Request
from PIL import Image, UnidentifiedImageError
from pydantic import TypeAdapter, ValidationError
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from .contracts.runs import RunRequest

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_METADATA_BYTES = 16 * 1024
IMAGE_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG"}
request_adapter = TypeAdapter(RunRequest)


@dataclass(frozen=True)
class Screenshot:
    content: bytes
    media_type: str


@dataclass(frozen=True)
class RunSubmission:
    request: RunRequest
    screenshot: Screenshot | None = None


class BodyTooLarge(MultiPartException):
    pass


async def _bounded_body(request: Request, limit: int) -> AsyncIterator[bytes]:
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise BodyTooLarge("The request exceeds the upload limit.")
        yield chunk


def _parse_metadata(raw: str | bytes | bytearray) -> RunRequest:
    try:
        return request_adapter.validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(
            include_url=False, include_context=False, include_input=False,
        )) from None


async def read_screenshot(request: Request) -> Screenshot:
    media_type = request.headers.get("content-type", "").split(";", maxsplit=1)[0].strip().lower()
    if media_type not in IMAGE_FORMATS:
        raise HTTPException(status_code=415, detail={
            "code": "UNSUPPORTED_IMAGE_TYPE", "message": "Upload a PNG or JPEG screenshot.",
        })
    content = bytearray()
    try:
        async for chunk in _bounded_body(request, MAX_IMAGE_BYTES):
            content.extend(chunk)
    except BodyTooLarge:
        raise HTTPException(status_code=413, detail={
            "code": "UPLOAD_TOO_LARGE", "message": "The image exceeds 5 MiB.",
        }) from None
    return Screenshot(bytes(content), media_type)


async def parse_submission(request: Request) -> RunSubmission:
    media_type = request.headers.get("content-type", "").split(";", maxsplit=1)[0].strip().lower()
    try:
        if media_type == "application/json":
            raw = bytearray()
            async for chunk in _bounded_body(request, MAX_METADATA_BYTES):
                raw.extend(chunk)
            return RunSubmission(request=_parse_metadata(raw))
        if media_type == "multipart/form-data":
            return await _parse_upload(request)
    except BodyTooLarge as exc:
        raise HTTPException(status_code=413, detail={"code": "UPLOAD_TOO_LARGE", "message": str(exc)}) from None

    raise HTTPException(status_code=415, detail={
        "code": "UNSUPPORTED_CONTENT_TYPE", "message": "Use JSON or multipart form data.",
    })


async def _parse_upload(request: Request) -> RunSubmission:
    parser = MultiPartParser(
        request.headers, _bounded_body(request, MAX_IMAGE_BYTES + 2 * MAX_METADATA_BYTES),
        max_files=1, max_fields=1, max_part_size=MAX_METADATA_BYTES,
    )
    try:
        form = await parser.parse()
    except BodyTooLarge:
        raise
    except (MultiPartException, MultipartParseError):
        raise HTTPException(status_code=422, detail={
            "code": "INVALID_MULTIPART", "message": "Send request metadata and one image.",
        }) from None

    try:
        metadata = form.get("request")
        image = form.get("image")
        if not isinstance(metadata, str) or not isinstance(image, UploadFile):
            raise HTTPException(status_code=422, detail={
                "code": "IMAGE_REQUIRED", "message": "Send request metadata and one image.",
            })
        run = _parse_metadata(metadata)
        if run.kind != "battle" or run.mode != "gemini":
            raise HTTPException(status_code=422, detail={
                "code": "INVALID_UPLOAD_MODE", "message": "Screenshot uploads require battle kind and gemini mode.",
            })
        contents = await image.read(MAX_IMAGE_BYTES + 1)
        if len(contents) > MAX_IMAGE_BYTES:
            raise BodyTooLarge("The image exceeds 5 MiB.")
        media_type = image.content_type or ""
        return RunSubmission(request=run, screenshot=Screenshot(contents, media_type))
    finally:
        await form.close()


def check_screenshot(screenshot: Screenshot) -> None:
    expected = IMAGE_FORMATS.get(screenshot.media_type)
    if expected is None:
        raise HTTPException(status_code=415, detail={
            "code": "UNSUPPORTED_IMAGE_TYPE", "message": "Upload a PNG or JPEG screenshot.",
        })
    try:
        with Image.open(BytesIO(screenshot.content), formats=[expected]) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise Image.DecompressionBombError
            image.load()
    except Image.DecompressionBombError:
        raise HTTPException(status_code=413, detail={
            "code": "IMAGE_TOO_LARGE", "message": "Use a screenshot of at most 16 megapixels.",
        }) from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise HTTPException(status_code=422, detail={
            "code": "INVALID_IMAGE", "message": "The screenshot could not be decoded as its declared image format.",
        }) from None
