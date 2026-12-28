# Third-party notices and provenance

Scope: the MIT license in `LICENSE` applies only to original WT Aircraft Editor
code and documentation. The following items are third-party, external, or
unverified and are not relicensed by this project. This notice records the
licenses found during the public-release audit; it is not a legal opinion.

## Bundled software

### Three.js r170 — MIT License

Copyright © 2010–2024 three.js authors.

Vendored modules under `web/vendor/`: `three.module.js`, `GLTFLoader.js`,
`BufferGeometryUtils.js`, `OrbitControls.js`. GLTFLoader's relative import path
was adjusted so the modules live in one folder. The complete upstream MIT
license is provided in `web/vendor/LICENSE-three.txt` and must be kept with
copies of these modules. `web/vendor/three.module.js` contains its own SPDX
MIT header.

## Optional Python dependencies (not bundled)

These packages are installed separately by the user when the corresponding
optional feature is needed. Their code and license files are not included in
this repository or release ZIP. The versions below were inspected locally; a
future version may change its license metadata, so also read the license
included with the distribution you install.

### Pillow — MIT-CMU License

Optional only for converting embedded GLB baseColor images to TGA. Pillow
11.3.0 metadata declares `License-Expression: MIT-CMU`, and its bundled
`LICENSE` identifies the Python Imaging Library and Pillow copyrights and the
MIT-CMU terms. Review the license shipped with your installed Pillow
distribution.

### requests — Apache License 2.0

Optional only for the user-triggered GitHub root-config download. The locally
installed requests 2.33.1 declares `License: Apache-2.0`, an Apache Software
License classifier, and ships the Apache License 2.0 text. `requests` is
imported lazily only when that operation is invoked; without it the other
local features still run. Its separately installed transitive dependencies
are governed by their own licenses. No requests source is distributed here.

### Playwright — Apache License 2.0 (test-only)

Optional development/test dependency for the browser smoke tests, not needed
to run the editor. The locally installed playwright 1.64.1 declares
`License-Expression: Apache-2.0` and ships the Apache License 2.0 text.
Playwright may download browser binaries and bundles other components under
their own terms; those are not distributed here either.

## External tools referenced, not bundled

### Blender — GPL

Blender is not redistributed. Users run their own Blender installation through
command-line invocation. The scripts here are not a modified Blender build.
Review the GPL terms that accompany the Blender distribution when
redistributing Blender or a modified Blender itself.

### Dag4Blend — external tool; license depends on the specific build

The editor's Blender adapters invoke a user-installed Dag4Blend addon through
public Blender Python APIs. Dag4Blend is not a bundled component: no addon
source, binary or license text is included in this repository or release ZIP.
Therefore this project does not assign a single SPDX license to Dag4Blend.
The license terms must be determined from the **LICENSE or notices shipped
with the particular version/build you obtained and use**; a general license
at an upstream repository is not by itself a determination for that build or
for addons/subcomponents it contains. This project does not authorize
redistribution of Dag4Blend and cannot grant rights to it. Blender 4.2.0 and
5.4.0 Alpha were tested with separately installed, compatible builds; that is
a technical observation, not an endorsement or license statement.

### War Thunder Asset Explorer — no license declared upstream

The editor links to <https://github.com/NotNekroz/wt-asset-explorer> and can
read a cache produced by that separately installed tool. No code or application
from that repository is bundled here. At review time its GitHub repository
metadata showed no detected license and its README contained no license grant.
In the absence of a grant, the default is that copyright remains with its
author(s); do not copy or redistribute its code or bundled resources without
permission. Merely linking to the project and reading files on the user's
machine are not a redistribution of its code by this editor. The unpacked
War Thunder cache it produces is game-derived content and should not be
published.

### War Thunder Datamine and WT Live links — game-derived content

The UI only links to the public `War-Thunder-Datamine` repository and WT Live
for user reference. No data from those sites is included here. No license file
was detected for the Datamine snapshot at review time; in any event the
underlying War Thunder data and models belong to Gaijin Entertainment and are
subject to its terms. Do not bundle extracted flight models, vehicle data,
textures, sounds, or other game assets in a public repository or release.

### Other external links

Blender downloads, War Thunder CDK Wiki, War Thunder Live, and GitHub links are
reference links only. No code or assets from those sites are included.

## War Thunder names and game content

War Thunder and associated names and content are the property of Gaijin
Entertainment. This is an unofficial local single-player modding utility and is
not affiliated with or endorsed by Gaijin Entertainment. The MIT license does
not grant any right to War Thunder's intellectual property. Users must comply
with the game's terms and all applicable law; do not use modified content in
online modes.

## Documentation screenshots

The welcome screenshot and the eight guide screenshots under `docs/` are
original captures of this editor's own interface or its synthetic cube test
model. They do not contain War Thunder frames, HUD, extracted game models or
third-party AssetViewer UI. Local paths, user-defined identifiers, installation
counts, build hashes/times and hardware performance overlays were irreversibly
covered or replaced with neutral demo labels, and the derived PNGs were
re-encoded without source metadata. The supplied DOCX, its original images, and
the excluded images (in-game trial frame, editor views containing a
game-derived translucent reference, and AssetViewer screenshots) are not part
of this repository or release archive.

## Bundled mission template

`presets/missions/default_range.blk` is a standalone, project-authored mission
definition for this editor. It has no imports and the former bundled dependency
files are no longer part of the source tree or release ZIP. Player placement,
the eight enemy aircraft, six nearby target drones, their squads and the
init-only AI setup hook are written directly in this one file. Only generic
mission syntax and stock aircraft/weapon identifiers are used; no vehicle
models, flight data, textures or third-party mission files are bundled. The
legacy dependency snapshot remains only in the author's private local archive
for rollback and must not be redistributed.

This is a project provenance statement, not a legal certification. War Thunder
names, stock identifiers and any game-derived definitions remain subject to
Gaijin's terms, and mission definitions that embed them should be reviewed
against applicable rules before public distribution.
