"""How the catalogue looks: the categories products are grouped under and the icons they carry. Shared by every provider."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from app.domain.access import CurrentUser
from app.domain.codes import clean_code
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.records import Row, Rows
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

BUILTIN_ICONS = (
    ("car", "Car"), ("home", "Home"), ("plane", "Plane"), ("handset", "Phone"),
    ("heart", "Heart"), ("umbrella", "Umbrella"), ("shield", "Shield"),
)
_ICON_PATH = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9 ,.-]{5,4000}$")


def category_view(c: Row) -> dict[str, Any]:
    return {"code": c["code"], "label": c["label"], "chip": c["chip"], "sort_order": c["sort_order"], "is_active": c["is_active"]}


def icon_views(custom: Rows) -> Rows:
    """The built-in icons, which the app draws itself, then the ones staff added."""
    return [{"code": c, "label": n, "path": None} for c, n in BUILTIN_ICONS] + [
        {"code": i["code"], "label": i["label"], "path": i["path"]} for i in custom
    ]


def check_look(uow: UnitOfWork, category: str | None, icon: str | None) -> None:
    """A product may only use a category that is on offer and an icon that exists. None means it is not being set."""
    if category is not None:
        found = uow.catalogue.category(category)
        if found is None or not found["is_active"]:
            raise ValidationFailed("Choose one of the available categories")
    if icon is not None and icon not in {c for c, _ in BUILTIN_ICONS} and uow.catalogue.icon(icon) is None:
        raise ValidationFailed("Choose one of the available icons")


def _text(value: str, name: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 40:
        raise ValidationFailed(f"{name} must be 1 to 40 characters")
    return value


def _svg_path(value: str) -> str:
    value = " ".join(value.split())
    if not _ICON_PATH.match(value):
        raise ValidationFailed("The icon must be SVG path data only: letters like M, L, C, A, Z, numbers, spaces and commas")
    return value


class CatalogueLookService:
    def __init__(self, uow: Callable[[], UnitOfWork]) -> None:
        self._uow = uow

    def categories(self) -> Rows:
        with self._uow() as uow:
            return [category_view(c) for c in uow.catalogue.categories()]

    def icons(self) -> Rows:
        with self._uow() as uow:
            return icon_views(uow.catalogue.icons())

    def create_category(self, actor: CurrentUser, *, code: str, label: str, chip: str, sort_order: int) -> dict[str, Any]:
        code = clean_code(code, "Category", longest=30)
        label, chip = _text(label, "Name"), _text(chip or label, "Filter chip")
        with self._uow() as uow:
            if uow.catalogue.category(code) is not None:
                raise Conflict("That category already exists")
            uow.catalogue.create_category(code, label, chip, sort_order)
            audit.record(uow, actor, "category.created", entity_type="product_category", entity_id=None, code=code)
            return category_view(uow.catalogue.category(code) or {})

    def update_category(self, actor: CurrentUser, code: str, *, fields: Mapping[str, Any]) -> dict[str, Any]:
        changes = dict(fields)
        for key, name in (("label", "Name"), ("chip", "Filter chip")):
            if key in changes:
                changes[key] = _text(str(changes[key]), name)
        with self._uow() as uow:
            if uow.catalogue.category(code) is None:
                raise NotFound("Category not found")
            uow.catalogue.update_category(code, changes)
            audit.record(uow, actor, "category.updated", entity_type="product_category", entity_id=None, code=code, fields=sorted(changes))
            return category_view(uow.catalogue.category(code) or {})

    def create_icon(self, actor: CurrentUser, *, code: str, label: str, path: str) -> dict[str, Any]:
        code = clean_code(code, "Icon", longest=30)
        label, path = _text(label, "Name"), _svg_path(path)
        with self._uow() as uow:
            if code in {c for c, _ in BUILTIN_ICONS} or uow.catalogue.icon(code) is not None:
                raise Conflict("That icon already exists")
            uow.catalogue.create_icon(code, label, path)
            audit.record(uow, actor, "icon.created", entity_type="product_icon", entity_id=None, code=code)
            return {"code": code, "label": label, "path": path}

    def update_icon(self, actor: CurrentUser, code: str, *, label: str, path: str) -> dict[str, Any]:
        label, path = _text(label, "Name"), _svg_path(path)
        with self._uow() as uow:
            if uow.catalogue.icon(code) is None:
                raise NotFound("Icon not found")
            uow.catalogue.update_icon(code, label, path)
            audit.record(uow, actor, "icon.updated", entity_type="product_icon", entity_id=None, code=code)
            return {"code": code, "label": label, "path": path}

    def delete_icon(self, actor: CurrentUser, code: str) -> None:
        with self._uow() as uow:
            if uow.catalogue.icon(code) is None:
                raise NotFound("Icon not found")
            if uow.catalogue.icon_in_use(code):
                raise Conflict("A product still uses this icon. Give that product another icon first.")
            uow.catalogue.delete_icon(code)
            audit.record(uow, actor, "icon.deleted", entity_type="product_icon", entity_id=None, code=code)
