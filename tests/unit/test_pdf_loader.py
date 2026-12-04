"""Deciding when a PDF page is really a scan.

The trap: scanned pages usually carry a few characters of text layer (a page
number, a scanner header). Testing for an *empty* string skips OCR on those and
ingests the page labels as though they were the document.
"""

import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from graphrag.ingestion.loaders.pdf import PDFLoader


class _FakePage:
    def __init__(self, text: str) -> None:
        self._text = text

    def extract_text(self) -> str:
        return self._text


class _FakeOCR:
    """Stands in for the vision LLM; returns the page's 'real' scanned content."""

    def __init__(self, result: str = "The actual scanned body text of the page.") -> None:
        self.result = result
        self.calls = 0

    def extract_text(self, data: bytes, mime: str) -> str:
        self.calls += 1
        return self.result


def _load(pages, ocr, min_text_chars=100, ocr_concurrency=1):
    """Drive PDFLoader over fake pages.

    pdfplumber is stubbed via sys.modules rather than patched, so these run
    without the (heavy) real dependency installed. Page rendering is stubbed too
    — what's under test is the decision to OCR, not the rasterizer. The stub
    "image" is the page index, so a fake OCR can tell pages apart.
    """
    fake = MagicMock()
    fake.open.return_value.__enter__.return_value.pages = [_FakePage(t) for t in pages]
    loader = PDFLoader(
        ocr=ocr, min_text_chars=min_text_chars, ocr_concurrency=ocr_concurrency
    )

    def render(self, page, i):
        return str(i).encode()

    with (
        patch.dict(sys.modules, {"pdfplumber": fake}),
        patch.object(PDFLoader, "_render_page", render),
    ):
        return loader.load(Path("scan.pdf"))


def test_page_label_only_page_is_ocred():
    # The real-world case: pdfplumber returns "01\n100_11 Page 1" for a scan.
    ocr = _FakeOCR()
    doc = _load(["01\n100_11 Page 1"], ocr)
    assert ocr.calls == 1, "a page with only a label must still be treated as a scan"
    assert "actual scanned body" in doc.content
    assert doc.metadata["ocr_pages"] == 1


def test_real_text_page_is_not_ocred():
    ocr = _FakeOCR()
    doc = _load(["x" * 500], ocr)
    assert ocr.calls == 0, "a page with a real text layer must not pay for OCR"
    assert doc.metadata["ocr_pages"] == 0


def test_empty_page_is_ocred():
    ocr = _FakeOCR()
    _load([""], ocr)
    assert ocr.calls == 1


def test_failed_ocr_does_not_destroy_the_existing_text():
    # OCR returns "" when it fails; a page label beats nothing.
    ocr = _FakeOCR(result="")
    doc = _load(["01\n100_11 Page 1"], ocr)
    assert "100_11 Page 1" in doc.content
    assert doc.metadata["ocr_pages"] == 0


def test_threshold_zero_restores_empty_only_behaviour():
    ocr = _FakeOCR()
    _load(["01\n100_11 Page 1"], ocr, min_text_chars=0)
    assert ocr.calls == 0


def test_no_ocr_engine_configured_still_loads():
    doc = _load(["01\nPage 1"], None)
    assert "Page 1" in doc.content


def test_mixed_document_only_ocrs_the_scanned_pages():
    ocr = _FakeOCR()
    doc = _load(["y" * 400, "02\nPage 2", "z" * 300], ocr)
    assert ocr.calls == 1
    assert doc.metadata["pages"] == 3
    assert doc.metadata["ocr_pages"] == 1


# ── several pages at once ──────────────────────────────────────────────────
# A scan used to cost one full vision-model round trip per page, end to end.

PAGE_BREAK = "\n\n"  # how PDFLoader joins pages


class _PerPageOCR:
    """Answers with the page's index, after a delay chosen per page, and
    records how many calls were ever in flight together."""

    def __init__(self, delays=None, barrier=None):
        self._delays = delays or {}
        self._barrier = barrier
        self._lock = threading.Lock()
        self._live = 0
        self.peak = 0

    def extract_text(self, data: bytes, mime: str) -> str:
        page = int(data)
        with self._lock:
            self._live += 1
            self.peak = max(self.peak, self._live)
        try:
            if self._barrier is not None:
                self._barrier.wait()
            time.sleep(self._delays.get(page, 0))
            return f"scanned body text of page {page}"
        finally:
            with self._lock:
                self._live -= 1


def test_scanned_pages_are_read_concurrently():
    # Three calls must be in flight together to pass the barrier. Read one at a
    # time, the first call waits alone, the barrier times out, and that page
    # fails — so the assertion below catches serial OCR rather than hanging.
    ocr = _PerPageOCR(barrier=threading.Barrier(3, timeout=5))
    doc = _load(["", "", ""], ocr, ocr_concurrency=3)
    assert doc.metadata["ocr_pages"] == 3
    assert ocr.peak == 3


def test_pages_keep_their_order_when_ocr_finishes_out_of_order():
    # Page 0 is slowest, so it finishes last.
    ocr = _PerPageOCR(delays={0: 0.2, 1: 0.1, 2: 0.0})
    doc = _load(["", "", ""], ocr, ocr_concurrency=3)
    assert doc.content.split(PAGE_BREAK) == [
        "scanned body text of page 0",
        "scanned body text of page 1",
        "scanned body text of page 2",
    ]


def test_no_more_pages_in_flight_than_workers():
    # Each in-flight call holds a rendered page image; a long scan must not be
    # rendered far ahead of the workers that consume it.
    ocr = _PerPageOCR(delays=dict.fromkeys(range(10), 0.02))
    doc = _load([""] * 10, ocr, ocr_concurrency=2)
    assert doc.metadata["ocr_pages"] == 10
    assert ocr.peak <= 2


def test_one_page_failing_does_not_fail_the_document():
    class _Flaky(_PerPageOCR):
        def extract_text(self, data, mime):
            if int(data) == 1:
                raise RuntimeError("vision API down and tesseract missing")
            return super().extract_text(data, mime)

    doc = _load(["", "02 Page 2", ""], _Flaky(), ocr_concurrency=3)
    pages = doc.content.split(PAGE_BREAK)
    assert pages[0] == "scanned body text of page 0"
    assert "Page 2" in doc.content  # the failed page keeps its label
    assert pages[-1] == "scanned body text of page 2"
    assert doc.metadata["ocr_pages"] == 2
