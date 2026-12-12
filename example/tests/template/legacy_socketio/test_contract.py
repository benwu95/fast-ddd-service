from .contract import Identity, Notification, can_access_room


def test_room_owner_comes_from_the_service() -> None:
    identity = Identity("north", can_read=True, can_write=False)
    owner = {"41": "north", "42": "south"}.get
    assert can_access_room(identity, "41", owner)
    assert not can_access_room(identity, "42", owner)
    assert not can_access_room(identity, "43", owner)
    assert not can_access_room(identity, "", owner)


def test_notification_retains_the_legacy_fields() -> None:
    notification = Notification("41", "change-2", "Ready")
    assert notification.payload() == {
        "updateId": "change-2",
        "details": {"legacy_note": "Ready"},
    }
