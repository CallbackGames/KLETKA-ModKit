ModPublisher

Preview a batch selection against known store bindings. This offline
check accepts the Stores object from the publishing panel and the IDs
you want to use. For example, save this as plan.json.

    {
      "Stores": {
        "SteamWorkshop": {"Item": "123", "Conflict": false},
        "ModIo": {"Item": "456", "Conflict": false}
      },
      "Selected": {"SteamWorkshop": "123", "ModIo": "456"}
    }

    python -I -B ModPublisher.py plan.json

Exit 0 prints a JSON preview. Exit 2 indicates a conflict or input error.
An empty string requests a new page only for a store with no binding.
Do not invent an ID for a missing receipt. Check the original account.

The preview only evaluates the supplied data. Use the SDK to load real
receipts, verify ownership, review visibility and confirm an upload.
Keep Saved/AtlasAuthoring/StoreTargets and Publishing with the original
project when moving it. The source export excludes these local records.

Verification

Run python -I -B Test.py from this directory. The checks run offline with
Python 3.11 or later. VERSION.txt lists the SDK version, installed paths
and SHA-256 values of this revision. The SDK runs the installed paths.

License

This folder includes code, tests and documentation under MIT. Keep
LICENSE.txt with copies. See ../../Legal/ModTools/NOTICE.txt for the
corresponding SDK files and ../../CONTRIBUTING.txt for pull requests.
