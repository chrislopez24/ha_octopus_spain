"""Serve authenticated Octopus invoice attachments without exposing signed URLs."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from aiohttp import ClientError, ClientTimeout, web
from yarl import URL

from homeassistant.components.http import KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.exceptions import HomeAssistantError, Unauthorized

from .api import OctopusSpainError
from .const import DOMAIN
from .services import check_read_access, runtime_data_for_invoice_hash

INVOICE_DOWNLOAD_PATH = f"/api/{DOMAIN}/invoice/{{invoice_id_hash}}"
PDF_SIGNATURE = b"%PDF-"
MAX_PDF_BYTES = 10 * 1024 * 1024
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


class OctopusSpainInvoiceDownloadView(HomeAssistantView):
    """Download PDFs only for invoices belonging to a readable sensor."""

    url = INVOICE_DOWNLOAD_PATH
    name = f"api:{DOMAIN}:invoice"
    requires_auth = True

    async def get(self, request: web.Request, invoice_id_hash: str) -> web.StreamResponse:
        """Stream a bounded PDF through the authenticated Home Assistant route."""

        hass = request.app[KEY_HASS]
        if not re.fullmatch(r"[a-f0-9]{12}", invoice_id_hash):
            raise web.HTTPNotFound()
        try:
            runtime = runtime_data_for_invoice_hash(hass, invoice_id_hash)
        except HomeAssistantError:
            raise web.HTTPNotFound(reason="Invoice not found") from None
        try:
            check_read_access(hass, runtime, request[KEY_HASS_USER], "invoices")
        except Unauthorized:
            raise web.HTTPForbidden() from None

        invoice = _invoice_by_hash(runtime.coordinator.data.invoices, invoice_id_hash)
        headers = {
            "Content-Disposition": f'attachment; filename="{_invoice_filename(invoice, invoice_id_hash)}"',
            "Cache-Control": "private, no-store",
            "Content-Type": "application/pdf",
            "X-Content-Type-Options": "nosniff",
        }
        try:
            document = await runtime.client.async_get_invoice_document(invoice_id_hash)
            async with runtime.client.session.get(
                URL(document.url, encoded=True),
                allow_redirects=False,
                timeout=ClientTimeout(total=30),
                auto_decompress=False,
                headers={"Accept-Encoding": "identity"},
            ) as response:
                size = response.content_length
                if response.status != 200 or (size is not None and size > MAX_PDF_BYTES):
                    raise OctopusSpainError("Invoice unavailable or too large")
                signature = await response.content.readexactly(len(PDF_SIGNATURE))
                if signature != PDF_SIGNATURE:
                    raise OctopusSpainError("Invoice is not a PDF")
                if size is None:
                    # Check chunked responses against the cap before committing a 200.
                    body = bytearray(signature)
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        if len(body) + len(chunk) > MAX_PDF_BYTES:
                            raise OctopusSpainError("Invoice too large")
                        body.extend(chunk)
                    return web.Response(headers=headers, body=body)

                download = web.StreamResponse(headers=headers)
                download.content_length = size
                await download.prepare(request)
                await download.write(signature)
                async for chunk in response.content.iter_chunked(64 * 1024):
                    await download.write(chunk)
                await download.write_eof()
                return download
        except (ClientError, OctopusSpainError, TimeoutError, asyncio.IncompleteReadError):
            # Client exceptions can include the signed URL.
            raise web.HTTPBadGateway(reason="Invoice document is not available") from None


def _invoice_by_hash(invoices: list[dict[str, Any]], invoice_id_hash: str) -> dict[str, Any]:
    """Find a redacted invoice by its stable hash."""

    return next(
        (invoice for invoice in invoices if invoice.get("invoice_id_hash") == invoice_id_hash),
        {},
    )


def _invoice_filename(invoice: dict[str, Any], invoice_id_hash: str) -> str:
    """Return a browser-safe invoice PDF filename."""

    label = invoice.get("period_label") or invoice.get("label") or invoice_id_hash
    filename = _SAFE_FILENAME.sub("_", f"octopus_spain_factura_{label}").strip("._-")
    return f"{filename or 'octopus_spain_factura'}.pdf"
