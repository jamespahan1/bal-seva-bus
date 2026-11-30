import re
import threading
import zlib
from datetime import date

from balseva.extensions import db as _db
from balseva.models import AcademicSession, Payment, ReceiptCounter, Student
from balseva.services.payments import next_receipt_number, record_payment, reverse_payment
from balseva.services.receipts import amount_words, receipt_pdf
from balseva.services.sessions import create_session

from .conftest import make_student


def test_receipt_numbers_are_sequential_per_session(world, db):
    s = world["a"]
    nos = [record_payment(s, 100, "cash", paid_on=date(2026, 11, d)).payment.receipt_no for d in (1, 2, 3)]
    assert nos == ["BS/2026-27/00001", "BS/2026-27/00002", "BS/2026-27/00003"]
    old = create_session(2025)
    make_student("Old kid", world["bus1"], old, fee=500)
    # A payment dated in the 2025-26 session uses that session's own series.
    p = record_payment(s, 100, "cash", paid_on=date(2026, 3, 5)).payment
    assert p.receipt_no == "BS/2025-26/00001" and p.session_id == old.id
    # Reversal never frees a number for reuse.
    reverse_payment(db.session.get(Payment, 1), "test")
    assert record_payment(s, 100, "cash", paid_on=date(2026, 11, 4)).payment.receipt_no == "BS/2026-27/00004"


def _run_threads(app, n, fn):
    errors, results = [], []
    barrier = threading.Barrier(n)

    def worker(i):
        with app.app_context():
            try:
                barrier.wait()
                results.append(fn(i))
            except Exception as exc:  # pragma: no cover - surfaced below
                errors.append(repr(exc))
            finally:
                _db.session.remove()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results, errors


def test_counter_is_safe_under_concurrency(app, world):
    def take(_):
        out = []
        for _ in range(10):
            out.append(next_receipt_number("TEST/2026-27"))
            _db.session.commit()
        return out

    results, errors = _run_threads(app, 12, take)
    assert not errors
    numbers = sorted(n for r in results for n in r)
    assert numbers == list(range(1, 121))  # 120 unique, gap-free numbers
    _db.session.expire_all()
    assert _db.session.scalar(_db.select(ReceiptCounter.last_no).where(ReceiptCounter.series == "TEST/2026-27")) == 120


def test_concurrent_payments_get_unique_receipts(app, world):
    ids = []
    for i in range(10):
        ids.append(make_student(f"Concurrent {i}", world["bus1"], world["session"], fee=1000).id)
    _db.session.commit()

    def pay(i):
        student = _db.session.get(Student, ids[i])
        res = record_payment(student, 1000, "cash", paid_on=date(2026, 11, 14))
        _db.session.commit()
        return res.payment.receipt_no

    results, errors = _run_threads(app, 10, pay)
    assert not errors, errors
    assert len(set(results)) == 10
    assert sorted(results) == [f"BS/2026-27/{n:05d}" for n in range(1, 11)]


def pdf_text(data: bytes) -> bytes:
    """Decode ReportLab's ASCII85+Flate content streams so text can be asserted."""
    import base64
    out = [data]
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        body = m.group(1).strip()
        try:
            if body.endswith(b"~>"):
                body = base64.a85decode(body, adobe=False) if not body.startswith(b"<~") else base64.a85decode(body, adobe=True)
            out.append(zlib.decompress(body))
        except Exception:
            try:
                out.append(zlib.decompress(base64.a85decode(m.group(1).strip()[:-2])))
            except Exception:
                pass
    return b"\n".join(out)


def test_pdf_receipt_contents(world, db, app):
    s = world["a"]
    s.class_name, s.division, s.parent_name = "5", "B", "Parent Synthetic"
    p = record_payment(s, 2400, "upi", reference="UTR99", paid_on=date(2026, 11, 3)).payment
    db.session.commit()
    raw = receipt_pdf(p).getvalue()
    assert raw.startswith(b"%PDF")
    pdf = pdf_text(raw)
    for text in (b"BS/2026-27/00001", b"Asha Synthetic", b"5-B", b"Parent Synthetic", b"Bus A", b"03/11/2026",
                 b"Jun 2026, Jul 2026", b"Previous balance", b"Remaining balance", b"UPI", b"Authorised Signature",
                 b"PARENT COPY", b"OFFICE COPY", b"LOGO"):
        assert text in pdf, text
    reverse_payment(p, "test")
    assert b"CANCELLED" in pdf_text(receipt_pdf(p).getvalue())


def test_amount_in_words():
    assert amount_words(1013800) == "Ten Lakh Thirteen Thousand Eight Hundred Rupees Only"
    assert amount_words(1250) == "One Thousand Two Hundred Fifty Rupees Only"
