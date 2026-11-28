"""Shape MCP tool payloads for humans + machine follow-up calls.

Every successful tool returns::

    {"summary": str, "data": {...}, "refs": {...}}

``summary`` is what the model should tell the user (no UUIDs).
``refs`` holds opaque ids for the next tool call only.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any
from uuid import UUID

from app.application.dto.family_tree.family_tree_dto import FamilyTreeResponseDTO
from app.application.dto.person.person_card_dto import PersonCardResponseDTO
from app.application.dto.person.person_get_dto import PersonGetResponseDTO
from app.domain.entities.user import User
from app.domain.shared.dto.family_tree_dto import RelationshipPathDTO
from app.domain.shared.dto.pagination_dto import PaginatedResult
from app.domain.shared.user_preferences import PreferredLocale

_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)


def envelope(
    summary: str, data: dict[str, Any], refs: dict[str, Any] | None = None
) -> str:
    if _UUID_RE.search(summary):
        # Presenters must never leak ids into user-facing text.
        summary = _UUID_RE.sub("[id]", summary)
    return json.dumps(
        {"summary": summary, "data": data, "refs": refs or {}},
        ensure_ascii=False,
        default=str,
    )


def _locale(user: User | None) -> PreferredLocale:
    if user is not None and user.preferred_locale is not None:
        return user.preferred_locale
    return PreferredLocale.EN


def _display_name(
    name: str,
    family_name: str | None = None,
) -> str:
    name = (name or "").strip()
    family = (family_name or "").strip()
    if name and family and family not in name:
        return f"{name} {family}"
    return name or family or "—"


def _fmt_date(value: date | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def _gender_value(gender: Any) -> str | None:
    if gender is None:
        return None
    return gender.value if hasattr(gender, "value") else str(gender)


def present_whoami(user: User) -> str:
    locale = _locale(user)
    account = user.effective_account_type.value
    fullname = user.fullname or user.username
    if locale == PreferredLocale.FA:
        summary = f"شما {fullname} (@{user.username}) هستید؛ نوع حساب: {account}."
    else:
        summary = f"You are {fullname} (@{user.username}); account: {account}."
    return envelope(
        summary,
        {
            "username": user.username,
            "fullname": user.fullname,
            "account_type": account,
        },
        {},
    )


def present_list_trees(
    trees: list[FamilyTreeResponseDTO],
    *,
    user: User | None = None,
) -> str:
    locale = _locale(user)
    count = len(trees)
    if locale == PreferredLocale.FA:
        if count == 0:
            summary = "هیچ شجره‌نامه‌ای در دسترس شما نیست."
        elif count == 1:
            summary = f"یک شجره‌نامه در دسترس است: «{trees[0].name}»."
        else:
            names = "، ".join(f"«{t.name}»" for t in trees)
            summary = f"{count} شجره‌نامه در دسترس است: {names}."
    else:
        if count == 0:
            summary = "You have no family trees available."
        elif count == 1:
            summary = f"One family tree is available: “{trees[0].name}”."
        else:
            names = ", ".join(f"“{t.name}”" for t in trees)
            summary = f"{count} family trees are available: {names}."

    data = {"trees": [{"name": t.name} for t in trees], "count": count}
    refs = {
        "trees": [{"tree_id": str(t.id), "name": t.name} for t in trees],
    }
    return envelope(summary, data, refs)


def present_search_persons(
    result: PaginatedResult[PersonGetResponseDTO],
    *,
    tree_id: UUID,
    name_query: str | None,
    user: User | None = None,
) -> str:
    locale = _locale(user)
    items = result.items
    total = result.total
    q = (name_query or "").strip()

    people_data = [
        {
            "name": _display_name(p.name, p.family_name),
            "gender": _gender_value(p.gender),
            "birth_date": _fmt_date(p.birth_date),
        }
        for p in items
    ]
    refs = {
        "tree_id": str(tree_id),
        "people": [
            {
                "person_id": str(p.id),
                "name": _display_name(p.name, p.family_name),
            }
            for p in items
        ],
        "page": result.page,
        "page_size": result.page_size,
        "total": total,
    }

    if total == 0:
        if locale == PreferredLocale.FA:
            summary = (
                f"کسی با نام «{q}» پیدا نشد." if q else "کسی در این صفحه پیدا نشد."
            )
        else:
            summary = (
                f"No people matched “{q}”." if q else "No people found on this page."
            )
    elif total == 1:
        only = people_data[0]["name"]
        if locale == PreferredLocale.FA:
            summary = f"یک نفر پیدا شد: {only}."
        else:
            summary = f"One match: {only}."
    else:
        names: list[str] = [_display_name(p.name, p.family_name) for p in items]
        listed = "؛ ".join(names) if locale == PreferredLocale.FA else "; ".join(names)
        if locale == PreferredLocale.FA:
            summary = (
                f"{total} نفر پیدا شد"
                + (f" برای «{q}»" if q else "")
                + f". چند همنام/نتیجه هست؛ قبل از جزئیات یکی را مشخص کنید: {listed}."
            )
            if len(items) < total:
                summary += f" (صفحه {result.page} از نتایج)."
        else:
            summary = (
                f"{total} matches"
                + (f" for “{q}”" if q else "")
                + ". Several people match — ask which one before detail tools: "
                + f"{listed}."
            )
            if len(items) < total:
                summary += f" (page {result.page})."

    return envelope(
        summary,
        {
            "count": total,
            "page": result.page,
            "page_size": result.page_size,
            "people": people_data,
            "query": q or None,
        },
        refs,
    )


def present_person(
    person: PersonGetResponseDTO,
    *,
    tree_id: UUID,
    user: User | None = None,
) -> str:
    locale = _locale(user)
    display = _display_name(person.name, person.family_name)
    bits: list[str] = []
    gender = _gender_value(person.gender)
    if gender:
        bits.append(gender)
    if person.birth_date:
        bits.append(
            f"born {person.birth_date.isoformat()}"
            if locale != PreferredLocale.FA
            else f"متولد {person.birth_date.isoformat()}"
        )
    if person.death_date:
        bits.append(
            f"died {person.death_date.isoformat()}"
            if locale != PreferredLocale.FA
            else f"فوت {person.death_date.isoformat()}"
        )
    if person.birth_place:
        bits.append(person.birth_place)
    detail = " — ".join(bits) if bits else ""
    if locale == PreferredLocale.FA:
        summary = f"{display}" + (f" ({detail})." if detail else ".")
    else:
        summary = f"{display}" + (f" ({detail})." if detail else ".")

    data = {
        "name": display,
        "gender": gender,
        "birth_date": _fmt_date(person.birth_date),
        "death_date": _fmt_date(person.death_date),
        "birth_place": person.birth_place,
        "death_place": person.death_place,
        "notes": person.notes,
        "family_name": person.family_name,
    }
    refs = {"tree_id": str(tree_id), "person_id": str(person.id)}
    return envelope(summary, data, refs)


def _summary_person_name(card_person: Any) -> str | None:
    if card_person is None:
        return None
    return _display_name(card_person.name, card_person.family_name)


def present_person_card(
    card: PersonCardResponseDTO,
    *,
    tree_id: UUID,
    user: User | None = None,
) -> str:
    locale = _locale(user)
    person = card.person
    display = _display_name(person.name, person.family_name)

    parents = [
        {
            "name": _summary_person_name(row.person),
            "relationship_type": (
                row.relationship_type.value
                if hasattr(row.relationship_type, "value")
                else str(row.relationship_type)
            ),
        }
        for row in card.parents
        if _summary_person_name(row.person)
    ]
    spouses = [
        {
            "name": _summary_person_name(row.spouse),
            "married_at": _fmt_date(row.married_at),
            "divorced_at": _fmt_date(row.divorced_at),
        }
        for row in card.marriages
        if _summary_person_name(row.spouse)
    ]
    children: list[str] = []
    for gen in card.descendants.generations:
        if gen.generation != 1:
            continue
        for child in gen.people:
            children.append(_display_name(child.name, child.family_name))

    if locale == PreferredLocale.FA:
        parts = [f"کارت نسب «{display}»."]
        if parents:
            parts.append(
                "والدین: " + "، ".join(p["name"] for p in parents if p["name"]) + "."
            )
        if spouses:
            parts.append(
                "همسران: " + "، ".join(s["name"] for s in spouses if s["name"]) + "."
            )
        if children:
            parts.append("فرزندان: " + "، ".join(children) + ".")
        if not parents and not spouses and not children:
            parts.append("والد، همسر یا فرزندی ثبت نشده است.")
        summary = " ".join(parts)
    else:
        parts = [f"Pedigree card for {display}."]
        if parents:
            parts.append(
                "Parents: " + ", ".join(p["name"] for p in parents if p["name"]) + "."
            )
        if spouses:
            parts.append(
                "Spouses: " + ", ".join(s["name"] for s in spouses if s["name"]) + "."
            )
        if children:
            parts.append("Children: " + ", ".join(children) + ".")
        if not parents and not spouses and not children:
            parts.append("No parents, spouses, or children recorded.")
        summary = " ".join(parts)

    parent_refs = [
        {
            "person_id": str(row.parent_id),
            "name": _summary_person_name(row.person),
        }
        for row in card.parents
    ]
    spouse_refs = []
    for row in card.marriages:
        other = row.spouse_b_id if row.spouse_a_id == person.id else row.spouse_a_id
        spouse_refs.append(
            {
                "person_id": str(other),
                "name": _summary_person_name(row.spouse),
            }
        )
    child_refs = []
    for gen in card.descendants.generations:
        if gen.generation != 1:
            continue
        for child in gen.people:
            child_refs.append(
                {
                    "person_id": str(child.id),
                    "name": _display_name(child.name, child.family_name),
                }
            )

    data = {
        "name": display,
        "gender": _gender_value(person.gender),
        "birth_date": _fmt_date(person.birth_date),
        "death_date": _fmt_date(person.death_date),
        "parents": parents,
        "spouses": spouses,
        "children": children,
        "descendant_total": card.descendants.total.total,
    }
    refs = {
        "tree_id": str(tree_id),
        "person_id": str(person.id),
        "parents": parent_refs,
        "spouses": spouse_refs,
        "children": child_refs,
    }
    return envelope(summary, data, refs)


def present_relationship(
    path: RelationshipPathDTO,
    *,
    tree_id: UUID,
    path_names: list[str],
    user: User | None = None,
) -> str:
    locale = _locale(user)
    label_fa = path.label_fa
    label_en = path.label_en
    named = " ← ".join(path_names) if path_names else ""

    if not path.found:
        if locale == PreferredLocale.FA:
            summary = "مسیر خویشاوندی بین این دو نفر پیدا نشد."
        else:
            summary = "No kinship path was found between these two people."
        return envelope(
            summary,
            {
                "found": False,
                "label_fa": label_fa,
                "label_en": label_en,
                "path_names": path_names,
            },
            {
                "tree_id": str(tree_id),
                "from_person_id": str(path.from_person_id),
                "to_person_id": str(path.to_person_id),
            },
        )

    if locale == PreferredLocale.FA:
        label = label_fa or label_en or "نسبت"
        extra = (
            f" ({label_en})" if label_en and label_fa and label_en != label_fa else ""
        )
        summary = f"نسبت: {label}{extra}."
        if named:
            summary += f" مسیر: {named}."
    else:
        label = label_en or label_fa or "related"
        extra = (
            f" ({label_fa})" if label_fa and label_en and label_fa != label_en else ""
        )
        summary = f"Relationship: {label}{extra}."
        if named:
            summary += f" Path: {named}."

    data = {
        "found": True,
        "distance": path.distance,
        "label_fa": label_fa,
        "label_en": label_en,
        "description_fa": path.description_fa,
        "description_en": path.description_en,
        "path_names": path_names,
        "relationship_types": list(path.relationship_types or []),
    }
    refs = {
        "tree_id": str(tree_id),
        "from_person_id": str(path.from_person_id),
        "to_person_id": str(path.to_person_id),
    }
    return envelope(summary, data, refs)
