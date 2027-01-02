ModDoctor

Inspect a saved, content-only Game Feature before opening Unreal. From
this folder, point the validator at a mod directory or its descriptor.

    python -I -B ModValidator.py C:\Mods\MyDoor
    python -I -B ModValidator.py C:\Mods\MyDoor\MyDoor.uplugin --platform Linux

Read the JSON on stdout. Exit 0 means the source checks passed. Exit 1
identifies a failing stage. Exit 2 indicates incorrect command syntax.
The checks cover the descriptor, manifest identity, declared target,
presence of saved assets, allowed config paths and dependency syntax.
They cannot inspect Blueprint references, resolve all packages, or
certify a cook, a network session or a saved game.

For a full local diagnostic, run this from your installed SDK instead.

    python -I -B Tools/ModDoctor.py Plugins/GameFeatures/MyDoor

Use --dependency-root for extra test packages, --executable for the
Windows game or --linux-base for a Linux base receipt. The diagnostic
reads existing evidence only. Exit codes are 0 for passed, 1 for failed,
2 for warnings or incorrect arguments and 3 for missing evidence.
Run the editor's check for native manifest validation and unsaved assets.

Verification

Run python -I -B Test.py from this directory. The checks run offline with
Python 3.11 or later. VERSION.txt lists the SDK version, installed paths
and SHA-256 values of this revision. The SDK runs the installed paths.

License

This folder includes code, tests and documentation under MIT. Keep
LICENSE.txt with copies. See ../../Legal/ModTools/NOTICE.txt for the
corresponding SDK files and ../../CONTRIBUTING.txt for pull requests.
