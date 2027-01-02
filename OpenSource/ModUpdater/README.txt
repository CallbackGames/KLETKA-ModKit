ModUpdater

Check a Windows ModKit installation against its release channel.

    python -I -B modkit_update.py --directory C:\ModKit --check

This contacts GitHub. From an installed SDK you can also use its existing
Update-ModKit.ps1 wrapper or the editor menu. For a kit without channel
metadata, supply --channel beta-test or --channel public as appropriate.
Use different directories for BlueprintBinary and NativeSdk.

Close the editor before updating. Keep a separate backup of your mod
sources and local publishing records. If an SDK file was edited, resolve
the conflict or use a clean folder. After an interrupted update, use
--recover. To undo a completed update, use --rollback. Both flags act
on the directory you supply. Rollback restores managed SDK files only.
It cannot undo changes you made to assets or saves in the newer editor.

Verification

Run python -I -B Test.py from this directory. The checks run offline with
Python 3.11 or later. VERSION.txt lists the SDK version, installed paths
and SHA-256 values of this revision. The SDK runs the installed paths.

License

This folder includes code, tests and documentation under MIT. Keep
LICENSE.txt with copies. See ../../Legal/ModTools/NOTICE.txt for the
corresponding SDK files and ../../CONTRIBUTING.txt for pull requests.
