# Reasons

<!-- Generated from src/libraryassembler/reasons.py: edit the code, then run `python -m libraryassembler.reasons > docs/reasons.md`. A test keeps this file in step. -->

The closed list of reasons from section 7 of the v1 spec ([#69](https://github.com/crow50/libraryassembler/issues/69)), with the code names fixed in slice 0 ([#78](https://github.com/crow50/libraryassembler/issues/78)), and the account group that slice 1 adds for members, roles, sign-in and API keys. Each reason is recorded on the provenance spine as its code plus the details it declares, and the sentence is built when shown. The API carries the code and its details in a refusal (docs/api.md).

In a sentence, `{name}` is replaced by the detail of that name, and a part in double square brackets is left out when a detail inside it is missing. Details marked *optional* may be absent; quotes are clipped to 200 characters. Sizes, moments (UTC) and durations are shown in words.

| Code | Outcomes | Details | Sentence |
|---|---|---|---|
| `release_name_ambiguous` | release_rejected | `release_name` (text), `problem` (text, optional) | The release name “{release_name}” does not make clear which media it is[[ ({problem})]], so it was skipped instead of guessed. |
| `release_name_mismatch` | release_rejected | `release_name` (text), `expected` (text) | The release name “{release_name}” does not match “{expected}”. |
| `release_wrong_kind` | release_rejected | `value` (text), `expected` (text) | The release is of kind “{value}”, but kind “{expected}” was wanted. |
| `release_password_protected` | release_rejected | `release_name` (text) | The release “{release_name}” is password protected, so its files could not be read. |
| `release_size_implausible` | release_rejected | `size` (size), `min_size` (size), `max_size` (size) | The release is {size}, outside the plausible range of {min_size} to {max_size}. |
| `release_format_not_listed` | release_rejected | `value` (text), `kind` (text), `expected` (list) | The release is {value}, which is not on the {kind} format list ({expected}). |
| `release_edition_not_met` | release_rejected | `field` (text), `value` (text), `expected` (text) | The release says {field} “{value}”, but this media was asked for with {field} “{expected}”. |
| `release_on_blocklist` | release_rejected | `blocked_at` (date), `blocked_by` (text) | The release is on the blocklist, added {blocked_at} by {blocked_by}. |
| `release_not_an_upgrade` | release_rejected | `value` (text), `held` (text) | A {value} copy ranks no higher than the {held} copy already held, so it is not an upgrade. |
| `grab_client_refused` | grab_failed | `client` (text), `client_message` (text, optional) | {client} refused to add the release.[[ It said: “{client_message}”.]] |
| `grab_usenet_failure` | grab_failed, blocklisted | `client` (text), `client_message` (text, optional) | {client} reported that the Usenet download failed.[[ It said: “{client_message}”.]] |
| `grab_torrent_error` | grab_failed, blocklisted | `client` (text), `client_message` (text, optional) | {client} reported an error, or files are missing, for the torrent.[[ It said: “{client_message}”.]] |
| `grab_stalled` | grab_failed, blocklisted | `timeout` (duration) | The download made no progress for {timeout}, the stall timeout, so it was removed. |
| `grab_metadata_never_resolved` | grab_failed, blocklisted | `timeout` (duration) | The torrent's metadata was not found within {timeout}, so it was removed. |
| `grab_verification_mismatch` | grab_failed, blocklisted | `value` (text), `expected` (text) | The downloaded files say “{value}”, not the wanted “{expected}”. |
| `grab_no_target_copy` | grab_failed | `title` (text) | No copy of “{title}” was filed from this download. |
| `attention_retry_cap_reached` | needs_attention | `cap` (number) | The retry cap of {cap} failed downloads was reached, so the library stopped searching. It is still wanted. |
| `attention_path_mapping_missing` | needs_attention | `client` (text), `path` (text) | {client} finished a download at “{path}”, which no path mapping covers. Add one and the library carries on. |
| `attention_ambiguous_recovery` | needs_attention | `source` (text), `destination` (text) | After a restart the library could not tell whether moving “{source}” to “{destination}” had finished. Nothing was deleted; check both places. |
| `connection_paused` | connection | `connection` (text), `backoff` (duration), `next_try` (date) | {connection} is paused for {backoff} after a failure; the next try is at {next_try}. |
| `connection_off_authentication_failed` | connection | `connection` (text) | {connection} was switched off because it refused the library's credentials. |
| `connection_off_suspended` | connection | `connection` (text) | {connection} was switched off because the service reports the account as suspended. |
| `connection_off_gone_from_prowlarr` | connection | `connection` (text) | {connection} was switched off because Prowlarr no longer lists it. |
| `connection_off_by_admin` | connection | `connection` (text) | {connection} was switched off by an admin. |
| `connection_off_failed_test_on_save` | connection | `connection` (text), `error` (text, optional) | {connection} was saved switched off because its test failed.[[ It said: “{error}”.]] |
| `connection_client_unreachable` | connection | `connection` (text), `error` (text, optional) | {connection} cannot be reached.[[ It said: “{error}”.]] |
| `connection_completed_folder_unreachable` | connection | `connection` (text), `path` (text) | The completed folder “{path}” of {connection} cannot be reached through its path mapping. |
| `ingest_unreadable_or_corrupt` | ingestion_item_failed | `path` (text), `error` (text, optional) | “{path}” cannot be read or is corrupt.[[ The reader said: “{error}”.]] |
| `ingest_unsupported_format` | ingestion_item_failed | `path` (text), `value` (text) | “{path}” is a {value} file, a format the library does not support. |
| `ingest_destination_unworkable` | ingestion_item_failed | `path` (text), `problem` (text) | No workable destination was found for “{path}”: {problem}. |
| `ingest_retries_used_up` | ingestion_item_failed | `attempts` (number), `error` (text, optional) | Organizing failed {attempts} times and was given up on.[[ The last error was: “{error}”.]] |
| `undo_file_changed` | refused_undo | `path` (text) | The file at “{path}” has changed since it was moved, so the move was not undone. |
| `undo_place_taken` | refused_undo | `path` (text) | The original place “{path}” is now occupied, so nothing was moved back. |
| `undo_not_placed` | refused_undo | `what` (text) | {what} is not in the library, so there is nothing to undo. |
| `undo_admin_only` | refused_undo | `action` (text) | {action} can be undone only by an admin. |
| `api_key_revoked` | api | `key_id` (text), `revoked_at` (date) | The API key {key_id} was revoked on {revoked_at}. |
| `api_key_expired` | api | `key_id` (text), `expired_at` (date) | The API key {key_id} expired on {expired_at}. |
| `api_scope_too_small` | api | `key_id` (text), `scope` (text), `required` (text) | The API key {key_id} is {scope} and cannot do this; it would need to be {required}. |
| `api_switched_off` | api | none | An admin has switched the API off. |
| `api_rate_limited` | api | `limit` (number), `window` (duration), `retry_after` (duration) | The API key made more than {limit} requests in {window}; try again in {retry_after}. |
| `role_admin_only` | account | `area` (text) | Only an admin may change {area}. |
| `member_last_admin` | account | `member` (text), `action` (text) | {member} is the last admin and cannot be {action}. Make another member an admin first. |
| `member_not_removed` | account | `member` (text) | {member} has not been removed, so there is nothing to restore. |
| `member_name_taken` | account | `name` (text) | There is already a member called “{name}”. |
| `member_name_invalid` | account | `problem` (text) | A member's name {problem}. |
| `api_key_label_invalid` | account | `problem` (text) | An API key's label {problem}. |
| `api_key_choice_invalid` | account | `field` (text) | The {field} chosen for the key is not one of the choices. |
| `setting_invalid` | account | `setting` (text), `problem` (text) | The setting “{setting}” {problem}. |
| `kind_not_set_up` | account | `kind` (text) | {kind} are not set up yet: they have no root folder. An admin can set one under Settings, Library. |
| `root_not_absolute` | account | `path` (text) | “{path}” is not a full path. A library root starts with /. |
| `root_missing` | account | `path` (text) | The folder “{path}” does not exist, or is not a folder. Make it first, then save the root. |
| `root_not_writable` | account | `path` (text), `error` (text, optional) | The library cannot write to “{path}”. It must be able to make files and folders there before anything is organized into it.[[ The system said: “{error}”.]] |
| `root_no_hardlink` | account | `path` (text), `error` (text, optional) | “{path}” does not accept a hardlink, so torrents could not keep seeding from it and organizing could not keep one copy on disk. Choose a folder on a filesystem that supports hardlinks.[[ The system said: “{error}”.]] |
| `root_overlaps_other` | account | `path` (text), `other` (text) | The roots “{path}” and “{other}” are the same folder, or one is inside the other. Each kind needs a folder of its own. |
| `media_not_found` | media | `media_id` (number) | There is no media {media_id} in the library. |
| `media_title_invalid` | media | `problem` (text) | A media's title {problem}. |
| `media_kind_invalid` | media | `kind` (text) | “{kind}” is not a kind of media. The kinds are book and audiobook. |
| `identifier_invalid` | media | `scheme` (text), `value` (text), `problem` (text) | “{value}” is not a usable {scheme} identifier: it {problem}. |
| `identifier_held` | media | `scheme` (text), `value` (text), `media_id` (number), `title` (text) | The {scheme} {value} already belongs to “{title}” (media {media_id}). An identifier names one media. |
| `media_field_invalid` | media | `field` (text), `problem` (text) | The {field} {problem}. |
| `media_nothing_to_revert` | media | `field` (text) | The {field} has only ever had one value, so there is nothing to go back to. |
| `series_name_invalid` | media | `problem` (text) | A series' name {problem}. |
| `series_not_found` | media | `series_id` (number) | There is no series {series_id} in the library. |
| `cover_invalid` | upload | `problem` (text) | The picture {problem}. |
| `cover_not_available` | media | `source` (text), `title` (text) | “{title}” has no {source} cover to choose. |
| `series_not_linked` | media | `media_id` (number), `title` (text) | “{title}” (media {media_id}) is not in that series. |
| `series_position_invalid` | media | `problem` (text) | A place in a series {problem}. |
| `series_ids_disagree` | media | `first` (text), `second` (text) | The series ids given point at two different series, “{first}” and “{second}”. Give one, or merge the series first. |
| `lookup_empty` | media | none | Give an ISBN, a title or an author to look up. |
| `media_no_isbn` | media | `title` (text) | “{title}” has no ISBN or ASIN, so there is nothing to look it up by. Add one to it, or find it by title. |
| `metadata_providers_off` | media | none | Every metadata service is switched off. An admin can switch one on under Settings, Metadata. |
| `upload_nothing` | upload | none | No files were chosen to upload. |
| `upload_no_parts` | upload | `kind` (text), `formats` (list) | None of these files is in a format the library accepts for {kind}. It accepts: {formats}. |
| `upload_too_many_files` | upload | `count` (number), `maximum` (number) | There are {count} files chosen, and a browser upload takes at most {maximum}. The drop folder takes more. |
| `upload_file_too_big` | upload | `path` (text), `maximum` (size) | “{path}” is larger than the {maximum} a browser upload takes. The drop folder takes larger files. |
| `upload_format_not_listed` | upload | `path` (text), `extension` (text), `kind` (text), `formats` (list) | “{path}” is a {extension} file, which {kind} do not take. They take: {formats}, and a cover, cue sheet or note can come along. |
| `upload_name_invalid` | upload | `name` (text), `problem` (text) | The file name “{name}” {problem}. |
| `arrival_not_found` | upload | `arrival_id` (number) | There is no arrival {arrival_id}. |
| `review_exact_duplicate` | in_review | `title` (text), `copy_id` (number) | Every file in this is already held, byte for byte, as copy {copy_id} of “{title}”. Nothing was organized and the files are where they arrived. |
| `review_ambiguous_split` | in_review | `label` (text), `problem` (text) | “{label}” {problem}, so the library cannot tell where one book ends and the next begins. |
| `review_weak_evidence` | in_review | `label` (text) | Nothing in “{label}” says what book it is except its file name, which is not enough to go on. |
| `review_grab_target` | in_review | `label` (text), `title` (text), `media_id` (number) | “{label}” was downloaded for “{title}”. Check that it is the right book before filing it. |
| `review_bundle_unknown_book` | in_review | `label` (text), `series` (text) | “{label}” came in a bundle of “{series}” but is none of the books the library knows in that series, so it waits for a look instead of being added as a new book. |
| `review_conflicting_identifiers` | in_review | `label` (text), `first` (text), `second` (text) | The identifiers in “{label}” name two different books, “{first}” and “{second}”, so the library cannot tell which it is. |
| `review_name_collision` | in_review | `label` (text), `folder` (text) | “{label}” would go in “{folder}”, and that folder, and every way of telling a second copy apart from it, is already taken. Nothing was overwritten. |
| `review_undone` | in_review | `label` (text) | “{label}” was taken back out of the library and waits where it arrived until a person decides what to do with it. |
| `review_held_media` | in_review | `label` (text), `title` (text), `media_id` (number) | “{label}” looks like “{title}”, which the library already holds. Replace the held copy with it, keep both, or leave this one out. |
| `review_near_match` | in_review | `label` (text), `title` (text), `media_id` (number) | “{label}” has the same title as “{title}” (media {media_id}) but not the same authors or identifier, so it may or may not be the same book. |
| `part_not_found` | media | `copy_id` (number), `position` (number) | Copy {copy_id} has no file {position} that can be given back. |
| `copy_not_found` | media | `copy_id` (number) | There is no copy {copy_id} in the library. |
| `recycle_admin_only` | media | `action` (text) | {action} is for an admin, or for the member who brought the copy in. |
| `recycle_copy_not_organized` | media | `copy_id` (number), `state` (text) | Copy {copy_id} is {state}, not settled in the library, so it cannot be removed. |
| `recycle_file_missing` | media | `path` (text) | “{path}” is not where the library put it, so the copy was not removed. Nothing was moved. |
| `recycle_not_found` | media | `what` (text) | {what} is not in the recycle area. |
| `recycle_not_restorable` | media | `state` (text) | This copy cannot be restored: it is {state}. |
| `restore_place_taken` | media | `path` (text) | “{path}” is now taken, so the copy was not restored. Nothing was moved. |
| `restore_file_changed` | media | `path` (text) | The file for “{path}” in the recycle area is gone or has changed since the copy was removed, so the copy was not restored. Nothing was moved. |
| `connection_invalid` | account | `what` (text), `problem` (text) | The {what} {problem}. |
| `connection_not_found` | account | `what` (text) | {what} does not exist. |
| `connection_name_taken` | account | `name` (text) | There is already a connection called “{name}”. Names are how the pages and History tell them apart. |
| `connection_gone` | account | `name` (text) | Prowlarr no longer lists “{name}”, so it cannot be switched on. Add it to Prowlarr again and it comes back by itself. |
| `connection_from_prowlarr` | account | `name` (text) | “{name}” is read from Prowlarr, so the library does not delete it. Switch it off here, or remove it in Prowlarr. |
| `client_in_use` | account | `name` (text), `grabs` (list) | “{name}” is still downloading {grabs}, so it cannot be removed yet. |
| `connection_has_history` | account | `name` (text) | “{name}” has releases and blocks that name it, which are kept, so it is not deleted. Switch it off instead. |
| `blocklist_entry_not_found` | media | `entry_id` (number) | There is no blocklist entry {entry_id}. |
| `blocklist_entry_removed` | media | `release_name` (text) | “{release_name}” is not on the blocklist any more. |
| `release_not_found` | media | `release_id` (number) | There is no release {release_id}; search again to see what is offered now. |
| `grab_already_in_progress` | media | `title` (text) | “{title}” is already being fetched. Cancel that first to choose another release. |
| `grab_not_found` | media | `grab_id` (number) | There is no grab {grab_id}. |
| `grab_not_cancellable` | media | `grab_id` (number), `state` (text) | Grab {grab_id} is {state}, so there is nothing left to cancel. |
| `wantlist_empty` | media | none | There is nothing in it: paste at least one line, one book to a line. |
| `wantlist_too_big` | media | `what` (text), `maximum` (text) | A want list takes at most {maximum}, and this is {what}. Split it into two lists. |
| `wantlist_csv_unreadable` | media | `problem` (text) | The file is not a CSV the library can read: {problem}. |
| `wantlist_csv_mapping` | media | `problem` (text) | The columns are not set: this {problem}. |
| `wantlist_not_found` | media | `list_id` (number) | There is no want list {list_id}. |
| `want_entry_unreadable` | media | `problem` (text) | This line {problem}. |
| `want_entry_providers_down` | media | none | No metadata service answered, so this could not be checked. The library tries again by itself. |
| `want_entry_audiobook_needs_asin` | media | none | An audiobook cannot be found by its title until Hardcover is set up. Paste its ASIN or its Audible address, or use Add anyway. |
| `want_entry_isbn_on_audiobook` | media | none | An ISBN names the ebook, not the audiobook, so it cannot identify an audiobook. Paste its ASIN or its Audible address, or use Add anyway. |
| `want_entry_asin_on_book` | media | none | An ASIN names an audiobook, so it cannot identify a book on a list of books. Paste an ISBN, or make a list of audiobooks. |
| `want_entry_library_several` | media | `title` (text) | More than one media in the library is exactly “{title}” by these authors, so the library cannot tell which one is meant. |
| `wantlist_closed` | media | `name` (text), `state` (text) | “{name}” is {state}, so nothing more can be done to it. |
| `wantlist_still_matching` | media | `count` (number) | The library has not looked at {count} of the entries yet. Confirm when it has finished matching. |
| `wantlist_nothing_matched` | media | `name` (text) | Nothing in “{name}” is matched, so there is nothing to confirm. Choose a candidate, add one anyway, or correct a line and match it again. |
| `follow_not_found` | media | `follow_id` (number) | There is no follow {follow_id}. |
| `follow_exists` | media | `name` (text) | “{name}” is already followed. Look at it on the Follows page. |
| `follow_unavailable` | media | `why` (text) | It cannot be followed: {why}. Switch on Open Library in Settings, Metadata. |
| `follow_mode_invalid` | media | `mode` (text) | “{mode}” is not a way to follow. Choose automatic or suggest. |
| `follow_ended` | media | `name` (text) | “{name}” is not followed any more, so nothing can be changed on it. Follow it again to start over. |
| `follow_entry_not_found` | media | `entry_id` (number) | There is no entry {entry_id} in any follow. |
| `follow_entry_not_suggested` | media | `title` (text), `state` (text) | “{title}” is {state}, not a suggestion any more, so it cannot be answered again. Look at the follow again. |
| `follow_nothing_to_backfill` | media | `name` (text) | Everything in the back catalogue of “{name}” is already held or wanted, so there is nothing to add. |
| `series_not_listed` | media | `name` (text) | The library has no list of the books in “{name}”, so it cannot get them all. Open Library may not list this series; get the books one at a time. |
| `series_nothing_to_get` | media | `name` (text), `formats` (text) | Every book of “{name}” is already held or wanted as {formats}, so there is nothing to add. |
| `want_entry_not_found` | media | `entry_id` (number) | There is no entry {entry_id} in this list. |
| `want_entry_not_open` | media | `what` (text) | This entry is {what}, so that cannot be done to it now. Look at the list again. |
| `want_entry_no_candidate` | media | `number` (number), `count` (number) | There is no candidate {number}: this entry has {count}. |
| `want_entry_nothing_to_add` | media | `line` (text) | “{line}” has no title, ISBN or ASIN to make a book from. Correct the line and match it again. |
| `merge_admin_only` | media | `action` (text) | {action} is for an admin. |
| `merge_same_media` | media | `media_id` (number), `title` (text) | “{title}” (media {media_id}) cannot be merged into itself. |
| `merge_kind_differs` | media | `title` (text), `kind` (text), `into_title` (text), `into_kind` (text) | “{title}” is a {kind} and “{into_title}” is {into_kind}. A book and an audiobook are different media, so only two of the same kind can be merged. |
| `media_merged` | media | `media_id` (number), `title` (text), `into_id` (number), `into_title` (text) | “{title}” (media {media_id}) was merged into “{into_title}” (media {into_id}), so it can no longer be changed or merged. Use “{into_title}”, or undo the merge. |
| `delete_admin_only` | media | `action` (text) | {action} is for an admin. |
| `delete_has_merged` | media | `media_id` (number), `title` (text) | “{title}” (media {media_id}) has another media merged into it, and deleting it would take that one's copies and identifiers with it. Undo the merge first. |
| `delete_not_settled` | media | `media_id` (number), `title` (text) | “{title}” (media {media_id}) has a copy that is being moved right now. Try again in a moment. |
| `review_item_not_found` | media | `item_id` (number) | There is no item {item_id} in review. |
| `review_item_resolved` | media | `label` (text), `state` (text) | “{label}” is not waiting for a decision any more: it is {state}. Nothing was changed. |
| `review_candidate_invalid` | media | none | That is not one of the candidates the page offered. Pick one again. |
| `review_wrong_kind` | media | `label` (text), `title` (text), `kind` (text) | “{title}” is not a {kind}, so “{label}” cannot be it. |
| `review_nothing_to_undo` | media | `label` (text) | There is no decision on “{label}” to take back. |
| `bulk_job_not_found` | media | `job_id` (number) | There is no bulk job {job_id}. |
| `bulk_job_not_ready` | media | `job_id` (number), `state` (text) | Job {job_id} is {state}, so that cannot be done with it now. Nothing was changed. |
| `bulk_nothing_to_undo` | media | `job_id` (number) | Job {job_id} has not finished moving anything, so there is nothing to take back. |
| `backup_failed` | account | `problem` (text) | The backup could not be made ({problem}). |
| `opds_key_not_read_only` | api | `key_id` (text) | Key {key_id} can change the library, so it is not accepted by a reader app. Make a read-only key on your account page and use that as the password. |
| `opds_name_differs` | api | none | The user name is not the member the key belongs to. |
| `merge_not_merged` | media | `media_id` (number), `title` (text) | “{title}” (media {media_id}) has not been merged into another media, so there is nothing to undo. |
| `merge_undo_blocked` | media | `title` (text), `problem` (text) | The merge of “{title}” cannot be undone yet: {problem}. Nothing was changed. |
| `history_filter_invalid` | media | `field` (text), `problem` (text) | The History filter {field} {problem}. |
| `folder_not_found` | account | `path` (text) | The folder “{path}” does not exist, is not a folder, or cannot be read. |
| `folder_name_invalid` | account | `problem` (text) | A folder's name {problem}. |
| `folder_not_creatable` | account | `path` (text), `error` (text) | The folder “{path}” could not be made: {error}. |
| `password_too_short` | account | `minimum` (number) | The password is too short: it needs at least {minimum} characters. |
| `password_too_common` | account | none | That password is on the list of common passwords, so it is too easy to guess. Choose another. |
| `password_current_wrong` | account | none | The current password is not right. |
| `setup_code_invalid` | account | none | The setup code is not right, or it has been used. Look at the console the server was started from; each start prints a new one. |
| `setup_closed` | account | none | The library already has an admin, so first-run setup is closed. |
| `sign_in_refused` | account | none | The name or the password is not right. |
| `proxy_member_unknown` | account | `name` (text) | The proxy signed in “{name}”, who is not a member of this household. Ask an admin to add them. |
| `attempts_slowed` | api, account | `retry_after` (duration) | Too many failed attempts. Try again in {retry_after}. |
| `csrf_refused` | account | none | The form could not be checked: its security token was missing or out of date. Reload the page and try again. |
| `api_key_invalid` | api | none | The API key was not recognised. Send the whole key, starting with la_, as a Bearer token in the Authorization header. |
| `api_key_missing` | api | none | This call needs an API key in the Authorization header. The API does not accept a signed-in browser session or a proxy header. |
| `manual_blocked_by_member` | blocklisted, manual | `member` (text), `note` (text, optional) | {member} blocked this release.[[ Note: “{note}”.]] |
| `grab_not_markable` | media | `grab_id` (number), `state` (text) | Download {grab_id} is already {state}, so there is nothing to mark as failed. |
| `manual_block_removed` | manual | `member` (text) | {member} removed this release from the blocklist. |
| `manual_forced_pick` | manual | `member` (text) | {member} chose this release by hand, overriding the rules. |
