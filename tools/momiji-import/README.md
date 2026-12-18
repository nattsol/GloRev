# momiji-import

How `patches/compat/` and `patches/excluded/` were made from Momiji's diff, and how to redo it for a new Momiji
release: `gen.py` splits every change between Mozilla's tag and Momiji's tag into the topics in `rules.py`, builds
one commit per topic, checks that the last commit's tree equals Momiji's tag exactly, and writes the patches.
Python standard library and git only; the git directory may be a blobless clone (`--filter=blob:none`).

    tools/momiji-import/gen.py --git DIR --base <Mozilla tag> --tip <Momiji tag> \
        --varfont-patch <Momiji's legacy font patch> --out /tmp/new-patches --report /tmp/assign.txt

Every block of the diff must match a rule, or the run stops and lists the unmatched blocks. A new Momiji release
is read in full before its changes are imported (docs/THIRD-PARTY.md).
