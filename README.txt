KLETKA   /   MODKIT                                  CALLBACK GAMES
===================================================================

Build a mod with Blueprints, add Lua behavior or develop a C++ plugin.

  DOWNLOAD    https://github.com/CallbackGames/KLETKA-ModKit/releases
  GUIDES      https://callbackgames.com/wiki/index.php/KLETKA/Modding
  COMMUNITY   https://github.com/CallbackGames/KLETKA-ModKit/discussions
  MIT TOOLS   https://github.com/CallbackGames/KLETKA-ModKit/tree/main/OpenSource

01   Choose your kit
-------------------------------------------------------------------

  BlueprintBinary    Start here for items, levels, Blueprints and Lua.
                     The editor plugins are ready to use.

  NativeSdk          Choose this for C++ or a source build of the Lua
                     plugin. Includes headers and import libraries.

Pick the release for your game branch and build. Download the named
ModKit ZIP from Assets. GitHub's automatic source archives can contain
Git LFS pointers in place of binaries. Install the matching Unreal Engine
separately. Extract into an empty folder, read START_HERE.html and open
KLETKA_ModKit.uproject. Keep your mods in version control.

02   Make a door that remembers
-------------------------------------------------------------------

Open Tools > Create Atlas Content > Linked Assets. Choose "Lua behavior:
saved door example". Each trigger reads the current door state, requests
the opposite position and increments a counter. Try changing the script
and run two events in the editor before placing the door in a level.

  Walkthrough   OpenSource/LuaDoor.txt
  Quick check   OpenSource/CheckLuaDoor.py
  Release notes and tested examples   OpenSource/Examples.txt

https://github.com/CallbackGames/KLETKA-ModKit/blob/main/OpenSource/LuaDoor.txt

03   Ask, share or contribute
-------------------------------------------------------------------

  Q&A           Ask how to build something or mark a helpful answer.
  Show and tell Share a mod, screenshot or small working example.
  Ideas         Discuss a new tool or workflow before implementing it.

https://github.com/CallbackGames/KLETKA-ModKit/discussions

For a reproducible bug or a specific feature request, use the short forms.
https://github.com/CallbackGames/KLETKA-ModKit/issues/new/choose

04   AtlasLuaFramework source
-------------------------------------------------------------------

Read and review the Runtime and Editor code in OpenSource/AtlasLuaFramework.
This copy comes from Legal/AtlasLuaFramework-source.zip. Unreal loads the
plugin under Plugins/. Run python OpenSource/VerifySource.py in a checkout
to compare the files. See CONTRIBUTING.txt for a build and pull request.

https://github.com/CallbackGames/KLETKA-ModKit/tree/main/OpenSource/AtlasLuaFramework
https://github.com/CallbackGames/KLETKA-ModKit/blob/main/CONTRIBUTING.txt

The MIT grant covers Callback's parts of the AtlasLuaFramework descriptor,
Runtime and Editor modules, build rules and Lua wrappers. Lua has its own
MIT notice. The grant excludes other plugins, Unreal Engine, tests and game
content. Each retains its own terms.

https://github.com/CallbackGames/KLETKA-ModKit/blob/main/OpenSource/AtlasLuaFramework/LICENSE.txt
https://github.com/CallbackGames/KLETKA-ModKit/blob/main/OpenSource/AtlasLuaFramework/ThirdParty/Lua/LICENSE.txt

05   MIT tools for Python and CI
-------------------------------------------------------------------

Use Python 3.11 or later. You can run each tool without Unreal. Each
folder includes its MIT license, examples, offline tests and a VERSION.txt
matching the files shipped in both SDKs.

  OpenSource/ModDoctor      Check saved mod sources and dependencies.
  OpenSource/ModPlaytest    Compare two exported test profiles.
  OpenSource/ModPublisher   Review store IDs without uploading.
  OpenSource/ModUpdater     Check, update or roll back an SDK.

Start with python -I -B OpenSource/ModDoctor/Test.py for an offline demo.
Run python -I -B OpenSource/VerifyModTools.py to compare the review files
with the SDK manifest.

The MIT license covers the four folders above and their listed SDK files.
ModDoctor shares ModValidator.py with the SDK. The full Tools/ModDoctor.py
diagnostic, editor adapters and store integrations keep their own terms.

https://github.com/CallbackGames/KLETKA-ModKit/blob/main/Legal/ModTools/NOTICE.txt
https://github.com/CallbackGames/KLETKA-ModKit/blob/main/Legal/ModTools/LICENSE.txt
