ModPlaytest

Compare two JSON profiles from Export Profile before a multiplayer test.

    python -I -B ModPlaytest.py previous.json current.json

Exit 0 means the compared fields agree. Exit 1 lists changes as JSON.
Exit 2 means an input could not be read or validated. A different receipt
at the same version counts as a change. Store hints and install paths
do not decide whether the profiles match.

This tool does not launch a player, restore saves or establish network
compatibility. Use the SDK for those tests. The editor also calls
scenarios_for(package) to list applicable local scenarios.

Verification

Run python -I -B Test.py from this directory. The checks run offline with
Python 3.11 or later. VERSION.txt lists the SDK version, installed paths
and SHA-256 values of this revision. The SDK runs the installed paths.

License

This folder includes code, tests and documentation under MIT. Keep
LICENSE.txt with copies. See ../../Legal/ModTools/NOTICE.txt for the
corresponding SDK files and ../../CONTRIBUTING.txt for pull requests.
