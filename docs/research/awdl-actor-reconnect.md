# PIN entry repeated after AWDL readdressing

## Symptom

On 9 December an iPhone's 30-day pairing had expired, so the iPhone asked for
AimDrop's PIN. After the PIN was entered, the iPhone returned to PIN entry.
Seventeen minutes later the same receiver accepted a transfer without a PIN.

## Confirmed cause

The receiver log contains the pre-pairing exchange, a PAKE credential hit, the
identity exchange and the stored enrollment
(`authenticated_peer_identities_received count=2`). Endpoint resolution does not
follow. The helper's system log for the same attempt:

| Time | Event |
| --- | --- |
| 17:42:02.833 | iPhone connects to the authenticated pairing listener over `awdl0` |
| 17:42:02.9–03.4 | `pairAndReceiveTemporaryIdentities` and `shareTemporaryIdentities` (182,064 bytes) are answered |
| 17:42:03.438 | iPhone calls `resolveBonjour`; the helper forwards it to the native application-service pairing actor |
| 17:42:21.484 | the internal actor connection fails: `SO_ERROR [65: No route to host]`, path unsatisfied on `awdl0`, `NWActorSystemError` 7; the error is returned to the iPhone |

`NativeFileService` opens this internal connection at startup and reuses it for
every resolution. It had been open for 26 hours and was bound to an earlier
`awdl0` link-local address. The receiver's listener was then using a different
one. A healthy call takes about 5 ms (17:00:40.571 → 17:00:40.576). After the
failure, the actor system opened a new connection, so later PairVerify-based
transfers worked. The PIN enrollment had already been stored.

On 6 November, with macOS 26, the same PIN flow requested the endpoint within a
second and continued to `/Ask`.

## Fix

After a failed call, `NativeFileService.resolve` retries once on the same actor
reference. The actor system opens a new connection for that call, as it did for
the later successful transfers. The retry is logged as
`native_file_endpoint_retry`. The iPhone was still waiting when the error
arrived after 18 seconds; a cold resolution takes about 0.15 s.

Two alternatives were rejected after testing. In a variant that ran the call
in a separate task with a 3-second timeout, healthy cold calls did not complete
within the timeout, although the same call completes in 142 ms when awaited
directly. The cause was not investigated further. A second actor system for the
same endpoint was refused (`NWActorSystemError` 13) while the first connection
was still open.

## Verification

- `scripts/check-actor-reconnect.py` sets `AIRFOLDER_PROBE_STALE_RESOLVE`, which
  fails the first resolution. A PIN-pairing client then requests the endpoint
  on the PIN connection, as the iPhone did, and receives it after one retry.
  A later PairVerify, resolution and HTTP3 request need no retry.
- AWDL readdressing itself cannot be triggered without administrator rights.
  The reconnection after a real failure is taken from the system log above.
  A physical PIN pairing after readdressing remains the acceptance check.

## `/Hello` requests

macOS 27 senders pre-warm a `/Hello` request for each discovered receiver.
AimDrop rejects it as an unexpected path. In a successful Mac-to-Mac transfer
on 9 December, the sender continued with ASK and UPLOAD on a new connection
after that rejection. Earlier failed Mac transfers (5–8 December) could not be
attributed, because system logs from those days were no longer retained.
