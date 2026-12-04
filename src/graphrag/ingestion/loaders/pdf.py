"""PDF loader. Extracts the text layer with pdfplumber and falls back to OCR on
the rendered page image for pages that are really scans.

"Is this a scan?" is a threshold, not a boolean: scanned pages routinely carry a
few characters of text layer (a page number, a scanner header), so testing for an
empty string silently skips OCR on the whole document and ingests a stack of page
labels as if it were the content. See `ocr.min_text_chars`.

OCR runs several pages at once. Each page is one vision-model call that spends
nearly all its time waiting on the network, so a 50-page scan done page by page
is 50 round trips end to end. Rendering stays on this thread — PDFium, which
pdfplumber renders through, is not thread-safe — and only the OCR calls fan out.
"""

from __future__ import annotations

import io
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path

from graphrag.core.logging import get_logger
from graphrag.core.types import Document
from graphrag.ingestion.loaders.base import Loader
from graphrag.ocr.base import OCREngine

log = get_logger(__name__)


class PDFLoader(Loader):
    suffixes = (".pdf",)

    def __init__(
        self,
        ocr: OCREngine | None = None,
        min_text_chars: int = 100,
        ocr_concurrency: int = 1,
    ) -> None:
        self._ocr = ocr
        self._min_text_chars = min_text_chars
        self._workers = max(1, int(ocr_concurrency))

    def load(self, path: Path) -> Document:
        import pdfplumber

        pages: list[str] = []
        ocred = 0
        # page index -> its OCR call. Never more than `_workers` at once: each
        # one holds a rendered page image, and a long scan rendered ahead of the
        # workers would sit in memory waiting for them.
        pending: dict[int, Future[str]] = {}

        def settle(done) -> None:
            nonlocal ocred
            for index in [i for i, f in pending.items() if f in done]:
                scanned = pending.pop(index).result()
                # Keep whatever read more of the page. OCR returns "" when it
                # fails, and a page label beats nothing.
                if len(scanned.strip()) > len(pages[index].strip()):
                    pages[index] = scanned
                    ocred += 1

        with (
            pdfplumber.open(path) as pdf,
            ThreadPoolExecutor(
                max_workers=self._workers, thread_name_prefix="pdf-ocr"
            ) as pool,
        ):
            for i, page in enumerate(pdf.pages):
                text = page.extract_text() or ""
                pages.append(text)
                if self._ocr is None or len(text.strip()) >= self._min_text_chars:
                    continue
                image = self._render_page(page, i)
                if image is None:
                    continue
                if len(pending) >= self._workers:
                    settle(wait(pending.values(), return_when=FIRST_COMPLETED).done)
                pending[i] = pool.submit(self._ocr_image, image, i)
            settle(wait(pending.values()).done)

        content = "\n\n".join(pages)
        if ocred:
            log.info("pdf_ocr_pages", source=str(path), ocred=ocred, pages=len(pages))
        return Document(
            source=str(path),
            content=content,
            metadata={"type": "pdf", "pages": len(pages), "ocr_pages": ocred},
        )

    def _render_page(self, page, index: int) -> bytes | None:
        """The page as PNG bytes, or None when it cannot be rendered."""
        try:
            image = page.to_image(resolution=200).original
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue()
        except Exception as exc:  # rendering needs poppler; degrade gracefully
            log.warning("pdf_ocr_failed", page=index, error=str(exc))
            return None

    def _ocr_image(self, image: bytes, index: int) -> str:
        """Runs on a pool thread. Never raises: one unreadable page must not
        fail the document, so it reads as an empty page and keeps its label."""
        try:
            return self._ocr.extract_text(image, "image/png")
        except Exception as exc:
            log.warning("pdf_ocr_failed", page=index, error=str(exc))
            return ""
