# Receiver startup failure on macOS 27

## Symptom

After updating a receiving Mac from macOS 26.7.3 to 27.2.1, AimDrop stayed in
the menu bar but its receiver stopped. The worker log ended with:

```text
native_file_service_ready
auth_tag_error=kNotPreparedErr (Unable to retrieve ratcheted IRK)
native_receiver_error=unavailable
ERROR Receiver could not start
```

A receiver already running at that point repeated `auth_tag_error` and
`native_advertisement_refresh_failed` every five seconds.

## Confirmed cause

The helper's TXT record contains an auth tag computed by Rapport's
`RPIdentity.authTagForData:type:error:` (`AFProbeAuthTag` in
`scripts/research/pake-bridge.m`). It is calculated from the stored IRK, the
server ID and `dateAdded`. `PairingStore` creates the IRK and its date once and
then keeps them until the receiver's name or avatar changes.

On macOS 27.2.1 Rapport derives the tag only when `dateAdded` falls in the
**current local calendar month**. An isolated probe with random IRKs, run on
2 December in a UTC+1 time zone:

| `dateAdded` | Local time | Result |
| --- | --- | --- |
| 2026-11-30T22:59Z | 30 Nov, 23:59 | `kNotPreparedErr` |
| 2026-11-30T23:01Z | 1 Dec, 00:01 | tag |
| 2026-12-31T12:00Z | 31 Dec, 13:00 | tag |
| 2026-12-31T23:30Z | 1 Jan, 00:30 | `kNotPreparedErr` |

Only the date matters: an IRK ratcheted for an old date works with the current
`dateAdded`, and a fresh IRK fails with an old one. The failing installation's
identity was dated 6 November. The same binary computed its tag on macOS 27.2.1
on 26 November and then failed from the start of December. Before the update,
macOS 26 had only seen identities up to 20 days old. Its Rapport implementation
also wrote week-based ratchet diagnostics, which macOS 27 no longer does.

## Fix

Before publication and on every advertisement refresh, the helper checks the
stored tag. If it fails, the helper ratchets a fresh IRK for the current date,
confirms that it produces a tag, and only then saves it with `PairingStore.renewIRK`.
The signing seed, server and device IDs, presentation and enrolled peers are
kept. The file service's identity is updated for later `/Discover` responses.
A system that still accepts the stored date never rewrites the identity.

A running receiver therefore switches to a new tag at its next hourly or
post-wake refresh after a month change.

## Verification

- `scripts/check-irk-renewal.py` enrolls a client with a PIN, moves the stored
  date 40 days back, and requires the receiver to start, change only
  `irk`/`dateAdded`, accept PairVerify without a new PIN, and not rewrite the
  identity on the next restart. The 0.8.6 app fails this check with the same
  `kNotPreparedErr`.
- On the affected installation, the fixed receiver renewed the IRK on startup,
  kept both enrolled peers, resumed AWDL advertising and received a file from
  an iPhone (`/Ask`, `/Upload`, completion) on macOS 27.2.1.

## HTTP3 observation on macOS 27

macOS 27 returns a 91-byte server public key from the native file service,
instead of 294 bytes on macOS 26. These sizes match P-256 and RSA-2048
SubjectPublicKeyInfo. Between the update and the IRK failure, 19 encrypted
endpoint deliveries to the iPhone produced no `/Ask`. Before the update, 40 had
produced 19. After the fix, an iPhone transfer completed with the 91-byte key
and ALPN `h3`. The earlier failures were not reproduced, and their cause remains
unknown. The receiver now logs each connection's negotiated ALPN, and
distinguishes unexpected HTTP paths from requests without a path.
