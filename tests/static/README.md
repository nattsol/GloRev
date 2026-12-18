# Static check

Will every binary in an app load on macOS 10.x? No Mac needed.

```
fetch_os.py 10.10 10.11            # once: download Apple's installers, check them, build the export lists
check_app.py App.app --os 10.10 --os 10.11 --json result.json --markdown result.md
```

| File | What it does |
|:--|:--|
| `check_app.py` | models each macOS version's loader over every Mach-O in the app: minimum OS, load commands, libraries and their versions per process, symbols through re-exports, Objective-C selectors (`--selectors`, report only) |
| `fetch_os.py` | downloads an installer from Apple, checks size, SHA-256 and Apple's signature, builds the export list |
| `os-sources.json` | where Apple serves each installer and what it must hash to |
| `osexports.py` | builds an export list from an installer, a real Mac's disk, or an SDK; compares two lists |
| `applesig.py` | checks an installer package is signed by Apple (chain to Apple Root CA) |
| `macho.py` | the Mach-O reader all of them use (pure Python) |

Export lists are built on your machine and never committed: they come from Apple's files.
The full description, the sources and the results on Momiji and Mozilla's own build are in `../README.md`.
