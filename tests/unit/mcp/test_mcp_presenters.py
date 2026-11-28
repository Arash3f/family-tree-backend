import json
from datetime import date
from uuid import uuid4

from app.application.dto.family_tree.family_tree_dto import FamilyTreeResponseDTO
from app.application.dto.person.person_get_dto import PersonGetResponseDTO
from app.domain.entities.person import Gender
from app.domain.entities.user import User
from app.domain.shared.dto.family_tree_dto import RelationshipPathDTO
from app.domain.shared.dto.pagination_dto import PaginatedResult
from app.domain.shared.user_preferences import PreferredLocale
from app.presentation.mcp.presenters import (
    present_list_trees,
    present_person,
    present_relationship,
    present_search_persons,
    present_whoami,
)


def _user(**kwargs) -> User:
    defaults = {
        "id": uuid4(),
        "username": "ali",
        "fullname": "Ali Test",
        "email": "ali@example.com",
        "password_hash": "x",
        "role_id": uuid4(),
        "preferred_locale": PreferredLocale.EN,
    }
    defaults.update(kwargs)
    return User(**defaults)


def test_whoami_summary_has_no_uuid_or_email():
    user = _user()
    payload = json.loads(present_whoami(user))
    assert "summary" in payload
    assert str(user.safe_id) not in payload["summary"]
    assert "email" not in payload["data"]
    assert "role_id" not in payload["data"]
    assert payload["refs"] == {}
    assert "Ali Test" in payload["summary"]


def test_list_trees_puts_ids_only_in_refs():
    tid = uuid4()
    trees = [
        FamilyTreeResponseDTO(
            id=tid, name="My Tree", owner_user_id=uuid4(), my_permissions=["view"]
        )
    ]
    payload = json.loads(present_list_trees(trees, user=_user()))
    assert str(tid) not in payload["summary"]
    assert "My Tree" in payload["summary"]
    assert payload["refs"]["trees"][0]["tree_id"] == str(tid)


def test_search_multiple_matches_asks_to_disambiguate():
    tree_id = uuid4()
    p1 = uuid4()
    p2 = uuid4()
    result = PaginatedResult(
        items=[
            PersonGetResponseDTO(
                id=p1, name="Sara", gender=Gender.FEMALE, birth_date=None
            ),
            PersonGetResponseDTO(
                id=p2, name="Sara", gender=Gender.FEMALE, birth_date=date(1990, 1, 2)
            ),
        ],
        total=2,
        page=1,
        page_size=20,
    )
    payload = json.loads(
        present_search_persons(result, tree_id=tree_id, name_query="Sara", user=_user())
    )
    assert str(p1) not in payload["summary"]
    assert (
        "several" in payload["summary"].lower() or "ask" in payload["summary"].lower()
    )
    assert len(payload["refs"]["people"]) == 2


def test_relationship_named_path_no_uuid_in_summary():
    from_id = uuid4()
    to_id = uuid4()
    mid = uuid4()
    path = RelationshipPathDTO(
        from_person_id=from_id,
        to_person_id=to_id,
        found=True,
        distance=2,
        path_person_ids=[from_id, mid, to_id],
        relationship_types=["father", "son"],
        label_fa="پدربزرگ",
        label_en="grandfather",
    )
    payload = json.loads(
        present_relationship(
            path,
            tree_id=uuid4(),
            path_names=["Ali", "Hassan", "Reza"],
            user=_user(),
        )
    )
    assert str(from_id) not in payload["summary"]
    assert "Ali ← Hassan ← Reza" in payload["summary"]
    assert payload["data"]["label_en"] == "grandfather"
    assert payload["data"]["path_names"] == ["Ali", "Hassan", "Reza"]


def test_present_person_keeps_id_in_refs_only():
    pid = uuid4()
    tid = uuid4()
    person = PersonGetResponseDTO(
        id=pid,
        name="Neda",
        gender=Gender.FEMALE,
        birth_date=date(1985, 5, 5),
        family_name="Karimi",
    )
    payload = json.loads(present_person(person, tree_id=tid, user=_user()))
    assert str(pid) not in payload["summary"]
    assert "Neda" in payload["summary"]
    assert payload["refs"]["person_id"] == str(pid)
