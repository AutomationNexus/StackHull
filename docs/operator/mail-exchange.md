# Mail: Exchange (ActiveSync) on Stalwart

Stalwart 1.2 and later can serve Exchange ActiveSync, so a phone or Outlook can sync mail, contacts and calendar without IMAP. StackHull
only switches the service on or off; it does not publish anything new. A fresh Stalwart install turns it on. An
existing host keeps it **off** after an update until you turn it on.

## Turn it on or off

In the panel: the **Exchange (ActiveSync)** switch on the Settings tab of the Stalwart app. On the command line:

```
hull stalwart exchange status      # on / off / unknown, and whether the role permissions are current
hull stalwart exchange enable
hull stalwart exchange disable
```

`enable` first makes sure Stalwart's default roles carry the permissions of the running release (one brief extra start of the image, the
same step the update runs), then sets the service and restarts Stalwart once so it takes effect. Running it again when
nothing needs to change writes nothing and restarts nothing. Below 1.2 the toggle refuses (`Stalwart 1.2 is needed for
Exchange: run 'hull update stalwart' first`). The API is `GET` and `POST /api/stalwart/exchange` (`{"enabled": true}`);
turning it on opens the Exchange addresses to the internet, so in the panel it asks for the password again.

## Clients

- **Outlook (Windows, new and classic).** Add an account for `user@example.com`; Autodiscover finds
  `https://autodiscover.example.com/autodiscover/autodiscover.xml`; sign in with the full address and the account
  password (Basic over TLS). A prompt to confirm a redirect can appear when discovery falls back to the SRV step. If
  Outlook ends up on IMAP, Autodiscover failed: see `docs/troubleshooting.md`.
- **iOS / iPadOS.** Settings, Mail, Accounts, Add Account, Microsoft Exchange; email and password; "Configure
  Manually" if asked, server `mail.example.com`. Push uses ActiveSync's long-poll: a network that drops idle TCP
  early makes push fall back to polling.
- **Android.** Gmail's "Exchange and Office 365" or the Outlook app; server `mail.example.com`, username the full
  address, SSL/TLS, port 443.
- **2FA.** An account with TOTP needs a **Stalwart app password** for every Exchange client (Basic auth has no
  second-factor field). Create one per device and revoke it with the device.

## Not supported

NTLM and Kerberos (no single sign-on for a domain-joined Outlook), Outlook Anywhere over RPC/HTTP (only MAPI over HTTP
is served), Microsoft 365 hybrid and modern-auth tenant flows, public folders, and the Exchange Management Shell.

## Security note

Enabling Exchange makes Stalwart accept Windows-1252 and the `DOMAIN\user` login form on every HTTP endpoint (upstream
behaviour) and exposes `/autodiscover/`, `/EWS/`, `/mapi/`, `/Microsoft-Server-ActiveSync` and `/OAB/` on the public
mail host. Basic credentials go over TLS only. Keep Exchange off if you do not use these clients.

Booking pages and meeting polls (Stalwart 1.3.0 and later) are separate from Exchange and do not follow this toggle. With
the default roles every mail user can create them, and the pages are public on the mail host: visitors need no login,
and Stalwart protects them with rate limits and a proof-of-work challenge. To prevent them, remove `sysBooking*` and
`sysPoll*` from the User and Group roles in Stalwart's admin UI. A later release that adds permissions runs the role step
again, so check the roles after such an update.

## DNS

With DNS management on, StackHull publishes the records Stalwart needs: an `autodiscover` CNAME to the mail host and the
`_autodiscover._tcp` SRV record. With it off, create those two by hand; point `autodiscover.example.com` at the mail
host and never black-hole it (an apex that refuses or answers 404 is the intent, so a wrong discovery fails loudly).

## Upgrade impact

An ordinary `hull update stalwart` from 1.1.1 leaves Exchange **off**; from 1.2.x to 1.3.x it keeps the setting. Both run
the role-permission step (one brief extra restart) inside the update job. Check with `hull stalwart exchange status` and `hull doctor`. An update
snapshots the data first and restores it if its health check fails; a later manual `hull update stalwart --rollback`
restores that pre-update snapshot, and mail received after the update is lost.

## When the role step fails

If the migration of the default roles fails, `enable` stops and writes nothing; `hull stalwart exchange status` and
`hull doctor` (`apps.stalwart_exchange`) say the roles are not current, and a notification with the attempt count goes out
once a day. A reconcile of Stalwart does not retry it for an hour (then 2 h, 4 h, up to a day) so a broken step does
not pause the mail server on every run; `hull redeploy stalwart` retries it at once. The activity log has a
`hook.stalwart.role_migration_failed` row with the attempt count and the reason. The manual fix is in Stalwart's admin
UI, under Roles: add `sysMailRule*`, `sysBlockedSender*`, `sysSafeSender*`, `sysCalendarSettings*`, `sysBooking*`,
`sysPoll*`, `sysVideoProviderGet` and `sysVideoProviderQuery` to the User, Group and Administrator roles, and
`sysExchangeGet`, `sysExchangeUpdate`, `sysBrandingGet`, `sysBrandingUpdate`, `sysMessagingGateway*`, `sysVideoProvider*`
and `calendarBookingManageTemplates` to Administrator. Skip a name your release does not list: the booking, poll and
video ones start with 1.3.0.

The step runs once per release that adds permissions. A host whose marker names an older release has its step run
again by the next update of Stalwart, the next `hull redeploy stalwart` or `hull stalwart exchange enable`; the nightly
reconcile never reruns it over an existing marker, because the step pauses the mail server and nobody is watching then
(it still runs the step on a 1.2 or later host that has no marker at all). Until it has run, `hull doctor` warns that the
permissions may be missing, naming the marker it found and the redeploy command. Older StackHull releases wrote the
marker `1.2` for every 1.2.x, so a host that already ran the step on 1.2.4 under such a release runs it once more on
that next update or redeploy: one more brief pause of the mail server. When the container reports no release label,
`hull doctor` says whether the permissions are current is unknown and asks for a `hull redeploy stalwart`.
