# Reporting a security problem

## Which versions get fixes

Only the newest release. Each release carries the security fixes of the Mozilla Firefox ESR version in its number
(for example, GloRev 153.9.0-1 carries Firefox ESR 153.9.0). If you are on an older release, update first.

## Where to report

**A problem in our changes, our build or our releases.** For example: a weakness in one of our patches, a release file
that does not match its checksum or signature, a problem in the update notice, or a sign that our releases or signing key
have been tampered with. Report it to us privately: on this repository's **Security** tab, choose **Report a
vulnerability**. Please do not open a public issue for these.

**A problem that is also in Mozilla's Firefox ESR.** If you can reproduce it in Mozilla's own Firefox ESR of the same
version, it is Mozilla's to fix, and Mozilla pays bounties for it: report it to Mozilla
(https://www.mozilla.org/security/bug-bounty/). Their fix reaches GloRev in our next release. If you are not sure
which it is, report it to us and we will pass it on.

**A problem in the old macOS itself.** Apple no longer fixes these versions, and we cannot fix the operating system. If
the browser can protect against it, report it to us.

## What happens next

We reply within a week to say we have it, and agree with you when to publish. When a fix is ready we publish a new
release and a security advisory on this repository, crediting you unless you prefer otherwise. If our signing key is ever
compromised, we will say so in an advisory and in the README, publish a new key, and explain how to check which releases
are affected (see [docs/VERIFY.md](docs/VERIFY.md)).

## Mozilla's advisories

Mozilla lists the security fixes in each Firefox ESR release at
https://www.mozilla.org/security/known-vulnerabilities/firefox-esr/. Each GloRev release note links to the
advisory for the ESR version it carries.
