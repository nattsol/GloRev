# update/

Tools for signed browser updates. The design, the release steps and the tests are in docs/UPDATES.md.

| File | Does |
|:--|:--|
| `build-signmar.sh` | Builds Mozilla's MAR tool with signing (`signmar`) on Linux from the Firefox source tree, against the system's NSS |
| `make-mar-keys.sh` | Makes the two update-signing keys and writes `services-mar-certs.patch` with their public certificates (once, ever) |
| `load-mar-key.sh` | Loads one key into a temporary database in memory for a signing session, from its `.p12` file or (`-`) from its secret-store entry on standard input |
| `sign-mar.sh` | Signs an update file and verifies the result against our certificates; never leaves an unverified file |
| `verify-mar.sh` | Verifies a signed update file against one or more certificates, as the updater does |
| `make-update-xml.py` | Writes the `update.xml` the browser reads; `--empty` offers nothing |

Linux packages these need: `libnss3-dev libnspr4-dev libnss3-tools` (Debian and Ubuntu names), plus gcc, g++,
pkg-config, python3, openssl.
