"""'Joined this month' on the dashboard counts real joining months, not when the row was created."""
from datetime import date

from balseva.models import StudentEnrolment
from balseva.services.dashboard import summary
from balseva.services.sessions import create_session
from tests.conftest import make_student


def test_joined_counts_join_month_not_created_at(world, db):
    sess = world["session"]
    # world's two students were created "now" (an import looks the same) but joined at session start: not counted
    assert summary()["joined"] == 0
    make_student("Chetan Synthetic", world["bus1"], sess, fee=1000, join=date(2026, 11, 1))  # TODAY is Nov 2026
    make_student("Divya Synthetic", world["bus1"], sess, fee=1000, join=date(2026, 10, 1))
    make_student("Esha Synthetic", world["bus1"], sess, fee=1000, join=date(2026, 11, 1), status="left")
    db.session.commit()
    assert summary()["joined"] == 1


def test_carried_over_student_not_counted_as_joined(world, db):
    # A student enrolled in an earlier session and rolled into this one is not a new joiner.
    old = create_session(2025)
    s = make_student("Farah Synthetic", world["bus1"], world["session"], fee=1000, join=date(2026, 11, 1))
    db.session.add(StudentEnrolment(student=s, session=old, join_month=old.start_date, status="active"))
    db.session.commit()
    assert summary()["joined"] == 0
