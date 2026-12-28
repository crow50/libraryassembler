"""What an activity kind is called on a page: the words a person would say, not the name it has in the code."""
from __future__ import annotations

WORDS = {
    "metadata_fetch": "Looked up online",
    "metadata_edit": "Details edited",
    "media_added": "Added to the library",
    "series_linked": "Put in a series",
    "identifier_added": "Identifier added",
    "truth_discovery_run": "Sources checked against each other",
    "wantlist": "Want list",
    "follow": "Follow",
    "prowlarr_read": "Prowlarr's indexers read",
    "value_chosen": "Value chosen from the sources",
    "release_seen": "Release found",
    "release_rejected": "Release turned down",
    "release_blocklisted": "Release blocked",
    "grab": "Download started",
    "arrival": "Files arrived",
    "identification": "Identified",
    "item_transition": "Item moved along",
    "move": "Files moved",
    "undo": "Undone",
    "copy_removed": "Copy removed",
    "copy_restored": "Copy restored",
    "media_merged": "Books merged",
    "bulk_job": "Renaming held copies",
    "backup_made": "Backup made",
    "copy_downloaded": "Copy downloaded",
    "media_deleted": "Book deleted",
    "copy_purged": "Copy deleted for good",
    "settings_change": "Setting changed",
    "follow_want": "Wanted by a follow",
    "member_added": "Member added",
    "member_role_changed": "Role changed",
    "member_removed": "Member removed",
    "member_restored": "Member restored",
    "password_reset": "Password reset",
    "password_changed": "Password changed",
    "signed_out_everywhere": "Signed out everywhere",
    "api_key_created": "API key made",
    "api_key_revoked": "API key revoked",
}


def describe(kind: str) -> str:
    """The words for an activity kind; one this list does not know yet reads as its name, spaced out."""
    return WORDS.get(str(kind), str(kind).replace("_", " ").capitalize())
