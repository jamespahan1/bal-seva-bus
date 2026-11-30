"""Server-side data scoping for drivers. Every driver query goes through these helpers."""
from sqlalchemy import select

from ..extensions import db
from ..models import Bus, PaymentSubmission, Student


def driver_bus_ids(user) -> list[int]:
    if user is None or user.role != "driver" or user.driver_id is None:
        return []
    return list(db.session.scalars(select(Bus.id).where(Bus.driver_id == user.driver_id, Bus.active.is_(True))))


def driver_students_query(user):
    """Students on the driver's assigned bus(es). Empty for anyone without assignments."""
    ids = driver_bus_ids(user)
    return select(Student).where(Student.bus_id.in_(ids or [-1]))


def driver_can_see_student(user, student) -> bool:
    return student is not None and student.bus_id is not None and student.bus_id in driver_bus_ids(user)


def driver_submissions_query(user):
    return select(PaymentSubmission).where(PaymentSubmission.driver_user_id == user.id)
