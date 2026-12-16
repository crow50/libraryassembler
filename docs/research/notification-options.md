# Notification options in comparable tools

Research for issue #44 (part of #15). This note records facts only. It does not choose how LibraryAssembler should notify; that is for the notifications decision.

Vocabulary follows `CONTEXT.md`. Where a tool says "download", "import" or "grab", this note keeps the tool's word and says what it means.

Retrieved 2026-12-10. Every claim carries a link to the file or page it came from. Source files are pinned to the commit that was read. **(unconfirmed)** marks something looked for and not found, or only inferred.

## How sources were read

Source repositories were shallow-cloned from GitHub with `git` and read locally, so names, enums and field lists below are copied from the code, not from a summary. Commits read:

| Repository | Commit | Commit date |
|---|---|---|
| [Sonarr/Sonarr](https://github.com/Sonarr/Sonarr) | `5c6c271f` | 2026-12-07 |
| [Radarr/Radarr](https://github.com/Radarr/Radarr) | `141086f3` | 2026-12-09 |
| [advplyr/audiobookshelf](https://github.com/advplyr/audiobookshelf) | `dfa60a07` | 2026-12-09 |
| [vavallee/bindery](https://github.com/vavallee/bindery) | `b684c8b4` | 2026-12-10 |
| [jellyfin/jellyfin](https://github.com/jellyfin/jellyfin) | `8cee3f04` | 2026-12-09 |
| [jellyfin/jellyfin-plugin-webhook](https://github.com/jellyfin/jellyfin-plugin-webhook) | `ede062d6` | 2026-09-07 |
| [caronc/apprise](https://github.com/caronc/apprise) | `327c853b` | 2026-12-10 |
| [caronc/apprise-api](https://github.com/caronc/apprise-api) | `a988f5b3` | 2026-12-09 |

Single files were also read raw from `raw.githubusercontent.com` (the archived Readarr repo, the Servarr wiki) and `gitlab.com/.../-/raw/master/...` (LazyLibrarian). Rendered documentation sites (wiki.servarr.com, audiobookshelf.org, jellyfin.org, appriseit.com) were not read; where a claim rests on code alone, that is said. `github.com` web pages and `api.github.com` returned HTTP 403 to plain `curl` in this environment, so no release pages or issue threads outside this repo were read.

## 1. Sonarr and Radarr

### Events

A notification ("connection") has one boolean per event. Sonarr's list, from [`NotificationDefinition.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/NotificationDefinition.cs):

`OnGrab`, `OnDownload` (shown as "On Import"), `OnUpgrade`, `OnImportComplete`, `OnRename`, `OnSeriesAdd`, `OnSeriesDelete`, `OnEpisodeFileDelete`, `OnEpisodeFileDeleteForUpgrade`, `OnHealthIssue` (plus `IncludeHealthWarnings`), `OnHealthRestored`, `OnApplicationUpdate`, `OnManualInteractionRequired`.

The Servarr wiki describes each trigger ([sonarr/settings.md, "Connection Triggers"](https://github.com/Servarr/Wiki/blob/master/sonarr/settings.md)): On Grab is "sent to a download client"; On Import is "successfully imported"; On Import Complete fires "after On Import/On Upgrade" once a download is fully processed; On Health Issue covers health check failures, with warnings opt-in; On Manual Interaction Required fires "when manual interaction is required to resolve an import".

Radarr has the same set with movie names and no `OnImportComplete` ([`NotificationDefinition.cs`](https://github.com/Radarr/Radarr/blob/141086f34765a68170cf1a5b3c6cbdb236431f93/src/NzbDrone.Core/Notifications/NotificationDefinition.cs)).

Mapping to the ticket's five event classes:

| Ticket's event | Sonarr / Radarr |
|---|---|
| grab | On Grab |
| import | On Import (`OnDownload`), On Upgrade, On Import Complete (Sonarr) |
| failure | No "download failed" trigger in current Sonarr or Radarr. On Manual Interaction Required covers a download that cannot be imported without a person ([`NotificationService.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/NotificationService.cs), `Handle(ManualInteractionRequiredEvent)`); indexer and download-client failures surface as health issues. |
| health | On Health Issue, On Health Restored |
| update | On Application Update |

The retired Readarr (the arr app for books) had separate `OnDownloadFailure` and `OnImportFailure` triggers, plus `OnBookRetag`, `OnAuthorAdded`, `OnBookDelete` and others ([Readarr `NotificationDefinition.cs`](https://github.com/Readarr/Readarr/blob/develop/src/NzbDrone.Core/Notifications/NotificationDefinition.cs)).

### Channels built in

Each subfolder of `src/NzbDrone.Core/Notifications` is one connection type. Sonarr ([folder](https://github.com/Sonarr/Sonarr/tree/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications)): Apprise, Custom Script, Discord, Email, Gotify, Join, Mailgun, MediaBrowser (Emby/Jellyfin library refresh), Notifiarr, Ntfy, Plex, Prowl, PushBullet, Pushcut, Pushover, SendGrid, Signal, Simplepush, Slack, Synology (indexer), Telegram, Trakt, Twitter, Webhook, Xbmc (Kodi). Radarr has the same list plus Pushsafer ([folder](https://github.com/Radarr/Radarr/tree/141086f34765a68170cf1a5b3c6cbdb236431f93/src/NzbDrone.Core/Notifications)).

Some of these are not messages to people but actions on other systems (Plex, Kodi, Emby/Jellyfin library updates; Trakt; Synology indexing). They share the same event switches.

### Configuration

- Settings, Connect, then "+" to add a connection of a type; each type has its own fields plus the event checkboxes ([sonarr/settings.md, "Connect"](https://github.com/Servarr/Wiki/blob/master/sonarr/settings.md)). Fields are declared in code with `[FieldDefinition]` attributes, for example [`WebhookSettings.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook/WebhookSettings.cs).
- A connection can carry tags. Series events go only to connections with no tags or with a tag shared by the series (`ShouldHandleSeries` in [`NotificationService.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/NotificationService.cs)).
- Failures: a connection that fails is blocked for an escalating period. The back-off table is 0 s, 1 min, 5 min, 15 min, 30 min, 1 h, 3 h, 6 h, 12 h, 24 h ([`EscalationBackOff.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/ThingiProvider/Status/EscalationBackOff.cs)); notifications cap the level at 5, so at most 1 hour ([`NotificationStatusService.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/NotificationStatusService.cs)). No outbox or re-send of the failed message was found in the notification code (**unconfirmed** that none exists elsewhere).
- Custom Script passes event data as environment variables named `Sonarr_EventType`, `Sonarr_Health_Issue_Message` and so on ([`CustomScript.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/CustomScript/CustomScript.cs)).

### How Sonarr and Radarr use Apprise

The Apprise connection talks to a separate **Apprise API** server over HTTP; it does not embed the Apprise library (Sonarr is C#). Fields: Server URL (placeholder `http://localhost:8000`, help link to `caronc/apprise-api`), Configuration Key, Stateless URLs, Notification Type, Tags, Include Poster, Username, Password ([`AppriseSettings.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Apprise/AppriseSettings.cs)). It POSTs to `/notify/{configurationKey}` or, with stateless URLs, to `/notify` with a body of `urls`, `title`, `body`, `attachment`, `type`, `tag` ([`AppriseProxy.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Apprise/AppriseProxy.cs), [`ApprisePayload.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Apprise/ApprisePayload.cs)). Radarr has the same `Apprise` folder.

## 2. Plain webhooks: the arr payload shape

Sonarr's Webhook connection ([`WebhookProxy.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook/WebhookProxy.cs), [`WebhookSettings.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook/WebhookSettings.cs)):

- One URL; method POST (default) or PUT; optional HTTP Basic username and password; a free list of extra headers.
- Body is JSON (`Content-Type: application/json`), one object per event. No signature header or HMAC was found.

Every payload extends a common base ([`WebhookPayload.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook/WebhookPayload.cs)):

```
eventType      one of the WebhookEventType names
instanceName   the instance's configured name
applicationUrl the instance's configured external URL
```

`eventType` values in Sonarr ([`WebhookEventType.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook/WebhookEventType.cs)): `Test`, `Grab`, `Download`, `Rename`, `SeriesAdd`, `SeriesDelete`, `EpisodeFileDelete`, `Health`, `ApplicationUpdate`, `HealthRestored`, `ManualInteractionRequired`. The values are PascalCase; a code comment says "In v4 this will likely be changed to the default camel case". On Import Complete is sent with `eventType` `Download` (`BuildOnImportCompletePayload` in [`WebhookBase.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook/WebhookBase.cs)). Radarr's values replace the series ones with `MovieAdded`, `MovieDelete`, `MovieFileDelete` ([`WebhookEventType.cs`](https://github.com/Radarr/Radarr/blob/141086f34765a68170cf1a5b3c6cbdb236431f93/src/NzbDrone.Core/Notifications/Webhook/WebhookEventType.cs)). Readarr's were `Test`, `Grab`, `Download`, `Rename`, `AuthorAdded`, `AuthorDelete`, `BookDelete`, `BookFileDelete`, `Health`, `Retag`, `ApplicationUpdate` ([Readarr `WebhookEventType.cs`](https://github.com/Readarr/Readarr/blob/develop/src/NzbDrone.Core/Notifications/Webhook/WebhookEventType.cs)).

Per-event fields beyond the base (Sonarr, from the `Webhook*Payload.cs` files in the [Webhook folder](https://github.com/Sonarr/Sonarr/tree/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook)):

| Event | Fields |
|---|---|
| `Grab` | `series`, `episodes[]`, `release`, `downloadClient`, `downloadClientType`, `downloadId`, `customFormatInfo` |
| `Download` (import) | `series`, `episodes[]`, `episodeFile`, `isUpgrade`, `downloadClient`, `downloadClientType`, `downloadId`, `deletedFiles[]`, `customFormatInfo`, `release` |
| `Health`, `HealthRestored` | `level`, `message`, `type`, `wikiUrl` |
| `ApplicationUpdate` | `message`, `previousVersion`, `newVersion` |
| `ManualInteractionRequired` | `series`, `episodes[]`, `downloadInfo`, `downloadClient`, `downloadClientType`, `downloadId`, `downloadStatus`, `downloadStatusMessages[]`, `customFormatInfo`, `release` |

The nested `series` object carries the app's own id, `title`, `titleSlug`, `path`, external ids (`tvdbId`, `tmdbId`, `imdbId`, and others), `year`, `genres`, `images`, `tags` ([`WebhookSeries.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook/WebhookSeries.cs)). `release` carries `quality`, `releaseGroup`, `releaseTitle`, `indexer`, `size`, custom format score and flags ([`WebhookRelease.cs`](https://github.com/Sonarr/Sonarr/blob/5c6c271fdabaf3f6dda17511672f1f2ad7596ec5/src/NzbDrone.Core/Notifications/Webhook/WebhookRelease.cs)). The Test event sends a Grab-shaped payload with `eventType` `Test` (`BuildTestPayload`).

So the arr precedent is: a fixed JSON schema per event, keyed by `eventType`, with the full domain objects (with ids and external ids) embedded rather than a pre-rendered message. There is no title or body text field; a receiver renders its own.

## 3. A maintained book app: Bindery

Bindery (Go, MIT licence, [LICENSE](https://github.com/vavallee/bindery/blob/b684c8b42d52b895899b51367f00810d42798184/LICENSE)) is a maintained Readarr alternative (see `docs/research/popular-app-conventions.md`). Its README lists "Webhook notifications for grabs, imports, failures, new books found, new requests and health changes, ready for Apprise, ntfy, Home Assistant, Discord or Slack" ([README](https://github.com/vavallee/bindery/blob/b684c8b42d52b895899b51367f00810d42798184/README.md)).

- **Events** ([`notifier.go`](https://github.com/vavallee/bindery/blob/b684c8b42d52b895899b51367f00810d42798184/internal/notifier/notifier.go)): `grabbed`, `bookImported`, `upgrade`, `downloadFailed`, `health` (download client or indexer unhealthy), `bookAnnounced` (new books found for a followed author), `requestCreated` (a household member requested a book or author). No application-update event was found.
- **Channels:** one channel type, a webhook, with accommodations for particular receivers rather than separate integrations. A target has `url`, `method`, `headers`, an optional ntfy `topic`, one switch per event (`onGrab`, `onImport`, `onUpgrade`, `onFailure`, `onHealth`, `onBookAnnounced`, `onRequestCreated`) and `enabled` ([`models/notification.go`](https://github.com/vavallee/bindery/blob/b684c8b42d52b895899b51367f00810d42798184/internal/models/notification.go)). The code detects an Apprise API target by its `/notify` path and drops the `format` key, which Apprise reserves (`isAppriseTarget` in `notifier.go`).
- **Payload:** JSON with the event's own fields plus `eventType`, `title` (what happened, such as "Book Imported" or "Download Failed") and `message` (the subject). A code comment says this mirrors "the Sonarr/Radarr shape" and was added so "relays that render without a template (ntfy, Apprise) read well" (`normalizeEventPayload` in `notifier.go`). Note this differs from Sonarr's actual webhook, which has no title or message.
- **Delivery:** sent in the background through an outbox, so "a slow or unreachable target never delays an import"; retried after 1 min, 5 min, 15 min, 1 h and 6 h; dropped after 24 h; at most 500 waiting events per target; a 30-day delivery log in Settings, Notifications and at `GET /api/v1/notification/deliveries` ([User Guide, "When a webhook fails" and "Webhook delivery log"](https://github.com/vavallee/bindery/blob/b684c8b42d52b895899b51367f00810d42798184/docs/User-Guide-Wiki.md); [`outbox.go`](https://github.com/vavallee/bindery/blob/b684c8b42d52b895899b51367f00810d42798184/internal/notifier/outbox.go)).

### LazyLibrarian, for the Python precedent

LazyLibrarian (Python, GPL; maintained on GitLab) embeds Apprise as a library. Its notifier package imports `apprise` and calls `apobj.notify(title=..., body=..., notify_type=...)` in-process; Apprise is optional at runtime (`APPRISE_CANLOAD` is empty if the import fails) ([`notifiers/apprise_notify.py`](https://gitlab.com/LazyLibrarian/LazyLibrarian/-/blob/master/lazylibrarian/notifiers/apprise_notify.py)). `requirements.txt` pins `apprise==2.3.0` ([requirements.txt](https://gitlab.com/LazyLibrarian/LazyLibrarian/-/blob/master/requirements.txt)). It also keeps its own notifiers for AndroidPN, Boxcar, a custom script, email, Growl, Prowl, Pushbullet, Pushover, Slack, Telegram and Twitter ([`notifiers/__init__.py`](https://gitlab.com/LazyLibrarian/LazyLibrarian/-/blob/master/lazylibrarian/notifiers/__init__.py)). Events seen there: snatch (grab), snatch failed, and download (import); there are `notify_snatch(title, fail=False)` and `notify_download(title, bookid)` entry points. No health or update event was found (**unconfirmed**; only these three files were read).

## 4. Audiobookshelf

- **Events** ([`server/utils/notifications.js`](https://github.com/advplyr/audiobookshelf/blob/dfa60a0723db2656bc262a99f01a7f156cab288e/server/utils/notifications.js)): `onPodcastEpisodeDownloaded`, `onBackupCompleted`, `onBackupFailed`, `onRSSFeedFailed`, `onRSSFeedDisabled` (automatic episode downloads turned off after too many failures), `onTest`. Every one but the backup and test events concerns podcasts. Nothing fires when a book or audiobook is added, and there is no health or update event.
- **Channel:** Apprise only, through a separate Apprise API server. ABS has no built-in senders of its own for notifications. Settings hold `appriseType: 'api'` and `appriseApiUrl` ([`NotificationSettings.js`](https://github.com/advplyr/audiobookshelf/blob/dfa60a0723db2656bc262a99f01a7f156cab288e/server/objects/settings/NotificationSettings.js)); each send is an HTTP POST of `{ urls, title, body }` to that URL with a 6-second timeout ([`NotificationManager.js`](https://github.com/advplyr/audiobookshelf/blob/dfa60a0723db2656bc262a99f01a7f156cab288e/server/managers/NotificationManager.js), [`Notification.js`](https://github.com/advplyr/audiobookshelf/blob/dfa60a0723db2656bc262a99f01a7f156cab288e/server/objects/Notification.js)). The separate email settings (`nodemailer`) are for sending ebooks to e-readers, not for notifications ([`EmailManager.js`](https://github.com/advplyr/audiobookshelf/blob/dfa60a0723db2656bc262a99f01a7f156cab288e/server/managers/EmailManager.js)).
- **Configuration:** one notification per event, with its own Apprise URLs, a title and body template using `{{variable}}` placeholders (each event lists its variables and default text), a type (default `info`), an optional library, and `enabled` (`Notification.js`, `notifications.js`).
- **Failures:** a queue of at most 20 (further events are ignored), 1 s between sends, and a notification is disabled after 5 consecutive failures (`maxNotificationQueue`, `notificationDelay`, `maxFailedAttempts` in `NotificationSettings.js`; disabling in `NotificationManager.js`).

## 5. Jellyfin

- **Core:** the built-in notification system was removed: "Remove unused notification endpoints (#8952)" on 2022-12-27 and "Remove Emby.Notifications (#9147)" on 2023-01-28 ([jellyfin commit history](https://github.com/jellyfin/jellyfin/commits/master)). `Jellyfin.Api/Controllers/NotificationsController.cs` no longer exists on `master`; `ActivityLogController.cs` does. Which release first shipped without it was not checked (**unconfirmed**).
- **Webhook plugin:** notifications come from the first-party [Webhook plugin](https://github.com/jellyfin/jellyfin-plugin-webhook) ("Part of the Jellyfin Project", GPLv3).
  - Destinations ([Destinations folder](https://github.com/jellyfin/jellyfin-plugin-webhook/tree/ede062d6106092b209d31adcf6d64b81a4be7013/Jellyfin.Plugin.Webhook/Destinations)): Discord, Generic (JSON), Generic Form, Gotify, MQTT, Pushbullet, Pushover, Slack, SMTP. Sample templates also cover ntfy, Prowl and Telegram through the generic destination ([Templates](https://github.com/jellyfin/jellyfin-plugin-webhook/tree/ede062d6106092b209d31adcf6d64b81a4be7013/Jellyfin.Plugin.Webhook/Templates)).
  - Events ([`NotificationType.cs`](https://github.com/jellyfin/jellyfin-plugin-webhook/blob/ede062d6106092b209d31adcf6d64b81a4be7013/Jellyfin.Plugin.Webhook/Destinations/NotificationType.cs)): ItemAdded, ItemDeleted, Generic, playback start, progress and stop, SubtitleDownloadFailure, authentication success and failure, SessionStart, PendingRestart, TaskCompleted, six plugin lifecycle events, and user created, deleted, locked out, password changed, updated and data saved. No grab or import concept (Jellyfin does not acquire media); PendingRestart and the plugin events are the nearest to "update".
  - Configuration: each destination has a URL, the event types it wants, a Handlebars template for the body, a user filter, and item-type switches for movies, episodes, series, seasons, albums, songs and videos ([`BaseOption.cs`](https://github.com/jellyfin/jellyfin-plugin-webhook/blob/ede062d6106092b209d31adcf6d64b81a4be7013/Jellyfin.Plugin.Webhook/Destinations/BaseOption.cs)); Generic adds custom headers and fields ([`GenericOption.cs`](https://github.com/jellyfin/jellyfin-plugin-webhook/blob/ede062d6106092b209d31adcf6d64b81a4be7013/Jellyfin.Plugin.Webhook/Destinations/Generic/GenericOption.cs)). Template variables include `ServerName`, `ServerUrl`, `NotificationType` and user and item fields ([README](https://github.com/jellyfin/jellyfin-plugin-webhook/blob/ede062d6106092b209d31adcf6d64b81a4be7013/README.md)).
  - There is no switch for book or audiobook items. `NotifyOnItem` compares the exact item type against the enabled list, so item events for books and audiobooks appear never to be sent (inferred from [`WebhookSender.cs`](https://github.com/jellyfin/jellyfin-plugin-webhook/blob/ede062d6106092b209d31adcf6d64b81a4be7013/Jellyfin.Plugin.Webhook/WebhookSender.cs); not tested, **unconfirmed**).
  - A failed send is logged ("Unable to send notification") and not retried (same file).

## 6. Apprise

### What it covers

- A Python library and CLI that sends one message to many services, each addressed by a URL such as `mailto://...` or `pbul://...` ([README](https://github.com/caronc/apprise/blob/327c853bc5621af81a0fd6df5c0163b9775148a6/README.md)). The `apprise/plugins` folder holds 210 entries (modules and packages; a few are helpers such as `base.py` and `__init__.py`), covering chat (Discord, Slack, Matrix, Telegram, Signal, XMPP, Mattermost and others), push (ntfy, Gotify, Pushover, Pushbullet), email (SMTP and API mailers), SMS gateways, Home Assistant, desktop notifications, and generic JSON, XML and form webhooks ([plugins folder](https://github.com/caronc/apprise/tree/327c853bc5621af81a0fd6df5c0163b9775148a6/apprise/plugins)).
- Message types `info`, `success`, `warning`, `failure`; body formats text, Markdown or HTML; attachments; tags to send only to some of the configured URLs; configuration from YAML or text files, local or fetched over HTTP ([README](https://github.com/caronc/apprise/blob/327c853bc5621af81a0fd6df5c0163b9775148a6/README.md); `notify()` signature in [`apprise.py`](https://github.com/caronc/apprise/blob/327c853bc5621af81a0fd6df5c0163b9775148a6/apprise/apprise.py)).

### Licence and packaging

- Apprise: BSD 2-Clause ([LICENSE](https://github.com/caronc/apprise/blob/327c853bc5621af81a0fd6df5c0163b9775148a6/LICENSE)). Version 2.4.0 at the commit read; `requires-python = ">=3.9"`; runtime dependencies `requests`, `urllib3`, `requests-oauthlib`, `click`, `markdown`, `PyYAML`, `certifi` ([pyproject.toml](https://github.com/caronc/apprise/blob/327c853bc5621af81a0fd6df5c0163b9775148a6/pyproject.toml)). Installed with `pip install apprise`.
- Apprise API: MIT ([LICENSE](https://github.com/caronc/apprise-api/blob/a988f5b3e705f2c84877f6fa83b2ea75a5501e75/LICENSE)). A Django application ([requirements.txt](https://github.com/caronc/apprise-api/blob/a988f5b3e705f2c84877f6fa83b2ea75a5501e75/requirements.txt)) shipped as a Docker image that runs nginx, gunicorn and supervisord ([README, "Dockerfile Details"](https://github.com/caronc/apprise-api/blob/a988f5b3e705f2c84877f6fa83b2ea75a5501e75/README.md)).

### Two ways to embed it

1. **In-process library.** `apobj = apprise.Apprise(); apobj.add(url); apobj.notify(body=..., title=...)` ([README, "Developer API Usage"](https://github.com/caronc/apprise/blob/327c853bc5621af81a0fd6df5c0163b9775148a6/README.md)). `notify()` returns an `AppriseResult` with an overall status and one result per service ([`result.py`](https://github.com/caronc/apprise/blob/327c853bc5621af81a0fd6df5c0163b9775148a6/apprise/result.py)); there is also `async_notify()`. `notify()` takes a `timeout` argument. Whether `notify()` blocks the caller until all services answer was not traced through the code (**unconfirmed**; the README says messages are "sent asynchronously").
2. **Separate service.** Apprise API exposes `POST /notify` (stateless: the caller sends `urls`, `body`, optional `title`, `type`, `format`) and `POST /notify/{KEY}` (stateful: URLs saved on the server under a key, chosen by `tag`) ([README, "Stateless Solution" and "Persistent (Stateful) Storage Solution"](https://github.com/caronc/apprise-api/blob/a988f5b3e705f2c84877f6fa83b2ea75a5501e75/README.md)).

### Who uses which

| App | Apprise use |
|---|---|
| Sonarr, Radarr | Apprise API over HTTP, as one connection type among about 25 (section 1) |
| Audiobookshelf | Apprise API over HTTP, as the only notification channel (section 4) |
| Bindery | No Apprise code; its generic webhook can target an Apprise API `/notify` URL (section 3) |
| LazyLibrarian | Apprise Python library in-process, alongside its own notifiers (section 3) |
| Jellyfin webhook plugin | None found in the destinations (section 5) |

## 7. What this implies, as options

These follow from the facts above; none is a recommendation.

- **Event set.** The arr family and Bindery agree on grab, import (with upgrade as a variant), failure and health. Application update is an arr event; Bindery, Audiobookshelf and Jellyfin's plugin have none. Bindery adds household events (a member's request, new books found for a followed author), which fit a household library. Readarr split download failure from import failure; current Sonarr and Radarr instead have "manual interaction required".
- **Option A: generic webhook only** (Bindery's model). One HTTP POST of JSON per event; users point it at ntfy, Home Assistant, an Apprise API server or a chat webhook. Needs only the HTTP client the app already has. The payload precedent is the arr shape (`eventType`, `instanceName`, `applicationUrl`, plus full objects); Bindery adds `title` and `message` so relays that do not template still read well.
- **Option B: Apprise as a Python library** (LazyLibrarian's model). Fits a one-process Python app: a single dependency (BSD-2) reaches the long service list, configured by the user as URLs. The cost is a dependency tree (requests, PyYAML, markdown and others) and secrets inside URLs that the app must store.
- **Option C: Apprise API as a separate service** (Audiobookshelf's and Sonarr's model). Keeps the app small, but asks the household to run a second container, which sits against a one-process app.
- **Option D: several built-in senders** (Sonarr's and Jellyfin's model). Each service is its own code and settings form; the arr tools carry about 25.
- These are not exclusive: Sonarr has both a Webhook and an Apprise connection, and LazyLibrarian has both Apprise and its own senders.
- **Delivery behaviour** varies widely: Sonarr blocks a failing connection for up to an hour, Audiobookshelf disables a notification after 5 failures, Bindery keeps an outbox with retries for up to 24 hours and a delivery log, and Jellyfin's plugin logs and drops. A notification that must not delay an import (Bindery's stated rule) needs some background sending in a one-process app.
- **Per-item routing.** Sonarr routes by tag, Audiobookshelf by library, Jellyfin by user and item type; Bindery has per-event switches only.

## Gaps

- Rendered documentation sites (wiki.servarr.com, audiobookshelf.org, jellyfin.org, appriseit.com, lazylibrarian.gitlab.io) were not read; claims rest on source code and on the Servarr wiki's Markdown source.
- Sonarr and Radarr: no outbox or re-send of a failed notification was found, but only the notification and provider-status code was read. When the Apprise connection was added was not checked.
- Jellyfin: the first release without the core notification system was not identified. That the webhook plugin never sends item events for books and audiobooks is inferred from code, not tested.
- Apprise: whether the library's `notify()` blocks the caller until every service answers was not traced. The plugin count (210 entries) includes a few helper modules and is not an exact service count.
- LazyLibrarian: only `notifiers/__init__.py`, `notifiers/apprise_notify.py` and `requirements.txt` were read, so its full event list (health, update) is **unconfirmed**.
- Bindery's webhook body is assembled per event across several packages; only `notifier.go` and the model were read, so the full field list per event is not given here (its `docs/API.md` has a notifications section that was not read).
