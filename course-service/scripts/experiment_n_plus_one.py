import asyncio
from collections.abc import Sequence
from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import Select, event, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from src.core.config import get_settings
from src.core.database import create_database
from src.core.models import Assignment, Course, User


async def prepare_courses(session: AsyncSession) -> UUID:
    teacher_id = uuid4()
    session.add(User(id=teacher_id, role="professor"))
    await session.flush()

    today = date.today()
    for i in range(1, 6):
        course = Course(
            title=f"Курс {i}",
            description=f"Описание курса {i}",
            teacher_id=teacher_id,
            assignments=[
                Assignment(
                    title=f"Задание {j}",
                    description=f"Задание {j} курса {i}",
                    date_start=today,
                    date_end=today,
                )
                for j in range(1, 4)
            ],
        )
        session.add(course)

    await session.flush()
    return teacher_id


async def get_assignments(courses: Sequence[Course]) -> list[Assignment]:
    result: list[Assignment] = []
    for course in courses:
        assignments = await course.awaitable_attrs.assignments
        result.extend(assignments)

    return result


async def run_experiment(
    connection: AsyncConnection,
    sessions: async_sessionmaker[AsyncSession],
    query: Select[tuple[Course]],
) -> tuple[int, set[UUID], int]:
    select_count = 0

    def count_queries(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        nonlocal select_count
        if statement.lstrip().upper().startswith("SELECT"):
            select_count += 1

    event.listen(connection.sync_connection, "before_cursor_execute", count_queries)
    try:
        async with sessions(bind=connection) as session:
            courses = (await session.scalars(query)).all()
            assignments = await get_assignments(courses)
            assignment_ids = {item.id for item in assignments}
    finally:
        event.remove(connection.sync_connection, "before_cursor_execute", count_queries)

    return len(courses), assignment_ids, select_count


async def main() -> None:
    engine, sessions = create_database(get_settings().database_url)

    try:
        async with engine.connect() as connection:
            await connection.begin()
            async with sessions(bind=connection) as setup:
                teacher_id = await prepare_courses(setup)

            base_query = select(Course).where(Course.teacher_id == teacher_id)

            strategies = {
                "Lazy loading": base_query,
                "Selectin loading": base_query.options(
                    selectinload(Course.assignments)
                ),
            }

            results = {}

            for name, query in strategies.items():
                courses_count, assignment_ids, select_count = await run_experiment(
                    connection, sessions, query
                )
                results[name] = assignment_ids
                print(f"[{name}]")
                print(f"Courses: {courses_count}")
                print(f"Assignments: {len(assignment_ids)}")
                print(f"SELECT queries: {select_count}\n")

            lazy_ids = results["Lazy loading"]
            eager_ids = results["Selectin loading"]
            if lazy_ids != eager_ids:
                raise RuntimeError("Наборы ID заданий не совпадают!")
            print("Проверка пройдена: наборы ID заданий полностью идентичны.")

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
