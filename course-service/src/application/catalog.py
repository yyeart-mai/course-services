from src.application.ports import CatalogCache, UnitOfWorkFactory


async def warm_catalog(uow_factory: UnitOfWorkFactory, cache: CatalogCache) -> None:
    async with uow_factory() as uow:
        courses = await uow.courses.latest_active(limit=10)

    for course in courses:
        await cache.set_course(course)

        if await cache.has_page(course.id):
            continue

        async with uow_factory() as uow:
            page = await uow.assignments.first_page(course.id)
            
        await cache.set_page(course.id, page)
