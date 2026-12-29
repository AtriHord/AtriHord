# AtriHord

A self-hosted media hub: a photo/video/music library with timeline, map, people, search, shares, trash and upload.
What goes beyond the library is an **optional module** that you install or leave out: downloading from many sites
(YouTube, Pixiv, Twitter/X, Bluesky, DeviantArt, Patreon, Civitai, Bilibili, Instagram, ...), a music site, a watch
site for movies and series, watch together, a VR viewer, 2D→3D conversion, smooth-motion video, live upscaling, a
review queue with automatic removal, the sync with Pixiv and a music visualizer ([the list](#optional-modules)). An
optional GPU **vision worker** tags, captions, OCRs and face-clusters the library and does the GPU work of the modules.

VR in Chrome on a PC with Steam Frame controllers needs a SteamVR binding, installed with one command:
see [`vr-bindings/README.md`](vr-bindings/README.md).

> Licence GPL-3.0-or-later. Read [`THIRD_PARTY.md`](THIRD_PARTY.md) first: some optional models are
> **non-commercial only**, and smooth motion needs a proprietary DLL from Lossless Scaling you must obtain yourself.

## What you need

* Linux (Debian/Ubuntu tested; WSL2 works), Python 3.10+, `ffmpeg`, `git`.
* For YouTube downloads (the optional module "Downloads"): [deno](https://deno.com) on `PATH` (yt-dlp's challenge solver).
* A reverse proxy for sign-in when anyone but you can reach it (below), or `MEDIA_SINGLE_USER` for a private trial.
* Optional: a machine with an NVIDIA GPU for the vision worker.

## Quick start (private machine, no login)

```bash
git clone https://github.com/AtriHord/AtriHord.git atrihord && cd atrihord
./install.sh                      # a full-screen installer: what is here, which modules, the plan, then the install
MEDIA_SINGLE_USER=me venv/bin/python server.py
```

`install.sh` does what the manual steps did (`apt install python3-venv ffmpeg git`, `python3 -m venv venv`,
`venv/bin/pip install -r requirements.txt`) and installs the **optional modules** (below) you tick, some of them
pre-ticked. At a terminal it works on a full screen, with the arrow keys: it shows what is on the machine, lets you
choose the modules, shows the plan with the one command that needs root, and only then installs, in a pane where
`sudo` asks for your password. `./install.sh --plain` asks the same line by line (it does so by itself where a full
screen cannot be drawn). Unattended: `./install.sh --modules downloads,music` (or `all` / `none` / `default`).

In a new folder it first asks **which version**: the last release (finished versions only) or the latest on `main` (every
change, maybe unfinished). It puts that version into the folder, and later updates come from the same place (Settings →
Server → Update). Unattended: `./install.sh --channel release --modules default`; without `--channel` it is what is in the
folder. A list of files that is not properly signed needs your yes, or `--unsigned`. While there is no release yet, only
the latest is offered.

It also asks whether the GPU worker (below) goes on this machine, with yes as the answer only where the worker's own
check finds a usable card. If so, the worker's screens follow once AtriHord is installed. `--worker` and `--no-worker`
answer it without asking; without a terminal and without one of them the worker is not installed.

And it asks where the data goes, if not inside the app folder: **bulk** data (downloads, big rebuildable files) and
**fast** data (thumbnails, the AI index; best on an SSD), or each folder on its own. It lists the drives with their
free space and, where it can tell, whether each is an SSD or a spinning disk. Unattended: `--bulk-dir`, `--fast-dir`,
`--library-dir`, `--cache-dir`, `--preview-dir`, `--ai-dir`, `--music-originals-dir`, `--3d-cache-dir` (`default` =
back inside the app folder). It writes `atrihord.env` and `ai_data_dir` in `config.json`; a chosen downloads folder is
linked at `web_files/downloads`. Running it again never moves files: the plan says how to.

Open <http://127.0.0.1:8000/>. The server binds to localhost only unless you set `MEDIA_BIND`.
Downloaded files go to `web_files/downloads/`; more libraries can be added as "roots" in the settings page.
`MEDIA_SINGLE_USER` treats **every** request as an admin: never use it on a machine others can reach.

Pixiv (in the modules Downloads and Pixiv sync) additionally needs [PixivUtil2](https://github.com/Nandaka/PixivUtil2) in its own virtualenv:

```bash
git clone https://github.com/Nandaka/PixivUtil2 PixivUtil2
python3 -m venv PixivUtil2/pixiv_venv && PixivUtil2/pixiv_venv/bin/pip install -r PixivUtil2/requirements.txt
```

Site logins/cookies (Twitter, YouTube, Pixiv) go in the files the settings page names (`cookies_*.txt`,
PixivUtil2's `config.ini`); they are git-ignored and never leave your machine.

## Optional modules

| Module (`id`) | What it adds | What else it needs |
| --- | --- | --- |
| Downloads (`downloads`) | Fetches videos, music and pictures from links into the library, with a queue and a Downloads view | deno for all YouTube formats, PixivUtil2 for Pixiv |
| Pixiv sync (`sync`) | New works of the Pixiv artists you follow, and slowly their whole galleries ([below](#pixiv-sync-optional)) | `downloads`, PixivUtil2 |
| Music (`music`) | The library's songs as a music site: playlists, artists, radios, a genre map, shared music links | |
| Visualizer (`visualizer`) | Full-screen visualizer for the music site | |
| Watch site (`watch`) | Movies and series with artwork, cast and ratings, continue watching | |
| Watch together (`party`) | Rooms joined by an invite link: watch, listen and browse in step | |
| VR viewer (`vr`) | The library, the watch site and shared previews in a WebXR headset | |
| 2D to 3D (`stereo3d`) | Turns videos and pictures into side-by-side 3D | vision worker: `stereo3d` (pictures: `stereo3d-pictures`) |
| Smooth motion (`interp`) | Plays videos at the frame rate of the viewer's screen | vision worker: `interp`, with the Lossless Scaling file |
| Live upscaling (`upscale`) | Makes a picture or cover that somebody keeps looking at larger, so that it stays sharp | vision worker: `upscale` (optional: `ultrasharp`) |
| Secondary servers (`replica`) | Other AtriHord servers (a laptop, a headset, a friend's) keep copies of your favourites and chosen folders of this one ([below](#secondary-servers-optional)) | on both servers |
| Reaction links (`emoji`) | Pictures and short clips of the library get a public link that a chat shows as the picture, in a few sizes, for a companion picker app. The links need no sign-in | Pillow, FFmpeg |
| Review queue (`review`) | Lists downloaded files that do not fit the account they came from, for you to keep or delete; rules you design and try in a dry run can trash by themselves | vision worker: `tags` |

A server without a module does not have its feature at all: no page, no menu entry, no background work.

Add, update or remove modules later in Settings → Server → Modules, or with
`python3 module_manager.py list|install|update|remove` (see `modules/README.md`). Both install from the `modules/`
folder of this checkout or from the module list of the online repo; every file is checked against that list, and a list
that is not signed installs only after a warning and your yes.

All but the visualizer and the VR viewer carry **server code**, which runs as the server's account and can do what
that account can; Settings says so before you install one. Such a module is put in place when the server next starts:
restart with `venv/bin/python safe_restart.py`, which waits for running downloads and other work first.

A module that needs something from root says so in Settings; `python3 module_manager.py setup` shows it and asks before
it uses `sudo`. The server itself never does: do not give its account a sudo rule, because the code of every installed
module runs as that account.

## Running it for real: service + sign-in

AtriHord has **no login of its own**. It trusts the `Remote-User` / `Remote-Groups` headers of a reverse proxy
(only from `MEDIA_PROXY_IPS`), the way [Authelia](https://www.authelia.com) forward auth sets them. Groups map to
roles: `MEDIA_ADMIN_GROUPS` = everything, `MEDIA_GUEST_GROUPS` = browse and watch only. Scripts and phones can use
a per-user API token (`X-API-Key`; create it with `api_token.py`).

1. Copy `deploy/atrihord.env.example` to `atrihord.env` and edit it.
2. Install `deploy/atrihord.service` (adjust paths/user) and `systemctl enable --now atrihord`.
3. Put Caddy in front: `deploy/Caddyfile.example` (forward auth to Authelia, public share links let through) and
   the Authelia rule in `deploy/authelia-access-control.example.yml`.

**The watch site** (module `watch`) is at `/watch`, and it is the front page of every host whose name begins with `watch.`. Settings →
Watch → Addresses changes that: any host name can be its front page, also on another domain, and `watch.*` can be
deleted. For a new address set up its DNS name, add it to the reverse proxy and to Authelia's rule (the examples show
where), and set `MEDIA_PUBLIC_URL` so that the sites link to each other. On another domain Authelia needs a sign-in site
in that domain, which goes into `MEDIA_AUTH_URL` behind the first one; people sign in there once more, and what their
browser keeps (volume, theme, player settings) starts afresh. A new address shows only a different front page: the whole
library can be reached on every host, for whoever may see it.

**The music site** (module `music`) works the same way: `/music`, every host whose name begins with `music.`, and
Settings → Music → Addresses.

Anything that can reach port 8000 directly can forge the headers if its address is in `MEDIA_PROXY_IPS`: keep the
server on `127.0.0.1` (or a private network) and list only the proxy.

## Vision worker (GPU)

On the machine with the NVIDIA card (Ubuntu or Debian, the driver already installed; WSL2 works too, without smooth
motion and 3D), from a checkout of this repository:

```bash
bash vision/install.sh --dry-run    # looks at the machine and shows the plan; changes nothing
bash vision/install.sh              # asks what you want on a full screen, shows the plan, then installs it
bash vision/install.sh --plain      # the same, asked line by line
```

It picks the packages for your card, downloads and checks the models (the worker never downloads any itself), tries
every feature once, and sets up the service `atrihord-vision`. Run it as yourself: `sudo` asks for your password for
the few commands that need root, and all of them are in the plan. At the end it shows the address and the token for
Settings > Vision worker on the server. Run it again to update, to add a feature (`--features +interp`) or to repair
it; `--rollback` brings the code of before back, `--help` lists the rest. An install made by hand in
`/opt/atrihord-vision` is updated in place and keeps its service, settings and packages.

The worker needs only the features your modules use. Settings → Server → Modules shows for each module which features
it wants and whether the worker has them, with the `vision/install.sh --features ...` line to run here.

The worker listens where you say (this machine, or one address in your network or VPN), never on every network, and
refuses to start exposed without a token. The traffic is not encrypted: keep it inside a network you trust.

Tags, captions and faces are asked for by `media_indexer.py`, which has to run on the server as well. Work runs in
the hours you choose; `urgent` requests get through anyway. Settings > GPU switches GPU use on or off for everything,
lists the GPUs the worker sees and picks one per task; without its GPU a task waits or is unavailable, it never moves
to the CPU.

Some models are **non-commercial** (faces, music styles, 4x-UltraSharp, 3D for pictures): the installer leaves them
out unless you say yes to each. Smooth motion, and 3D conversion with it, also needs a file from the paid app Lossless Scaling: see
`THIRD_PARTY.md`, then pass it with `--dll`.

To set it up by hand instead, `requirements-vision.txt` names the packages and `vision/models.json` the model files.

## Pixiv sync (optional)

The module `sync` downloads new works of the Pixiv artists your account follows, slowly fetches whole galleries of those of
whom next to nothing is here, and reads the artists' tags for the character search. It needs the `downloads` module and
PixivUtil2 in `PixivUtil2/`, signed in (the cookie in its `config.ini`), with a Python of its own in
`PixivUtil2/pixiv_venv` that has `curl_cffi`. Install it with `python3 module_manager.py install sync`; all of it is off until
you switch it on in Settings → Pixiv sync, where you also see what it is doing. How often it looks, how much it downloads
a day (whole galleries, new files) and its quiet hours are set there too. The schedule is slow on purpose, for the sake of
the account, and the server takes nothing much faster.

## Secondary servers (optional)

One AtriHord is the primary; any number of secondaries keep copies of parts of its library: a laptop or
headset for use offline, a second home, a friend who keeps a copy. A secondary may be off for
weeks: it always asks, the primary never calls it, and it catches up when both are on.

1. Install the module `replica` on both, and `stereo3d` on both if 3D versions shall come along. Restart them.
2. On the primary: Settings → Secondary servers → Add secondary. Copy the key; it is shown once. The secondary sees what your
   account sees, can only read, and stops working when you remove it there.
3. On the secondary: Settings → Secondary servers → the primary's address and the key. Choose folders (the favourites come along), or switch on "Sync only favorites".

Copies are libraries of their own there ("Downloads (copy)"). They follow the primary: what is deleted, or no longer chosen,
goes from the copies too. So a secondary helps when the primary's disk
fails, not when a file was deleted by mistake. Files that you put on that server yourself are never touched. Favourites travel from the primary only.
Behind a proxy with a sign-in, let `/api/replica/*` past it (`deploy/Caddyfile.example`).

## Companion app: Spatial Bridge (optional, Windows)

Lets the music page (module `music`) play through Windows Spatial Sound (Dolby Atmos, DTS:X, height speakers). It is a separate
project with its own repository and licence (MIT): [AtriBridge](https://github.com/AtriHord/AtriBridge).
AtriHord only talks to it on localhost from the music page, and can host its signed updates. The same repository
ships a Chrome / Edge extension that upmixes other tabs (YouTube, YouTube Music) through the bridge; the music page
and the extension share the bridge, and whichever page the user last pressed play on holds it while the other is paused.

By default this server serves the newest GitHub release of the bridge itself: the music page's "Spatial app" link
(`/app/atribridge.exe`, signed-in users) and the update files (`/api/public/spatial-bridge/`, no login). It looks at the
project's `releases/latest/download/latest.json` at most every ten minutes, downloads the exe when the version changed,
checks its size and SHA-256 against that manifest and keeps both in `web_files/app/spatial-bridge-cache/`; if GitHub is
unreachable it serves the last cached copy. `MEDIA_BRIDGE_GITHUB_REPO` (default `AtriHord/AtriBridge`) names another repository.

An installed bridge updates **from the server it was downloaded from**. The download is saved as
`atribridge-<version>@<your.server>.exe`; on its first start the app takes the address from that name (or, if the file
was renamed, from the source address Windows keeps with a download), updates from that server and accepts connections
from its music page. This needs https.

To offer your own build instead, set `MEDIA_BRIDGE_SOURCE=local`: the server then serves the signed `latest.json` and
`atribridge.exe` you put in `web_files/app/spatial-bridge/` (sign them with the bridge project's `tools/publish.py`).
Without an exe from the chosen source the link redirects to `MEDIA_BRIDGE_DOWNLOAD_URL` if you set one, else the music page hides it.

## Styling

The look comes from `web_files/css/atrihord.css` (design tokens and `.ah-*` components) and `js/atrihord-user.js`
(the identity/theme menu). They need no external host: change them here.

## Configuration

Environment (see `deploy/atrihord.env.example`): `MEDIA_BIND`, `MEDIA_PORT`, `MEDIA_PROXY_IPS`,
`MEDIA_ADMIN_GROUPS`, `MEDIA_GUEST_GROUPS`, `MEDIA_SINGLE_USER`, `MEDIA_AUTH_URL`, `MEDIA_PUBLIC_URL`,
`MEDIA_VISION_WORKER`, `MEDIA_LIBRARY_DIR`, `MEDIA_CACHE_DIR`, `MEDIA_PREVIEW_DIR`, `MEDIA_3D_CACHE` (stored media, big rebuildable media, thumbnails; the interpolation cache is set on the vision worker with `interp_cache_dir`). Everything else is in the settings page and stored in `config.json`,
`roots.json`, `users.json` (all git-ignored).

## Version

`VERSION` holds the server's version. The main page shows it at the top left beside the name (the tooltip adds the
commit when the folder is a git checkout), and so do Settings → Server → Update, the installer's title and the
server's first log line. `GET /api/me` returns both as `version` and `commit`.

Every push to `main` becomes a version: a GitHub Action (`.github/workflows/release.yml`, `tools/release.py`) raises the
last number, commits it, and commits the file list that servers update from. For a bigger step raise the first or
middle number of `VERSION` in your own commit; the Action keeps it. Either way it adds commits to `main`: pull before
your next push.

## Updating

Settings → Server → Update shows whether a newer version is out and installs it: when running downloads are done, or
at once. The server fetches and checks everything first, swaps the files while it restarts, and goes back to the old
version by itself if the new one does not start. "Go back" returns to the version before. This works in a git checkout
(a fast-forward; not with changes or commits of your own) and in a plain folder. Your settings and media are not
touched. Installed modules are updated on their own, under Modules.

The page offers one of two channels. **Release**, the default, has finished versions only. **Latest** has every change as
soon as it is pushed to `main`, and may be unfinished. Only a version above the running one is ever offered: after going
from Latest back to Release that is the first release that passes it. Online modules follow the channel: on Release they
are those of the last release, so none is newer than the AtriHord you can have. While there is no release yet, modules
install from the `modules/` folder only.

A version is named by `core.json`, a list with a hash of every file, signed by the maintainer. When the list is not
properly signed, a warning says so and nothing is installed without your yes: the files are then only known to be what
the repo holds, not who put them there.

The server never uses root. When a new version needs another system package, the update waits and Settings shows the
command to type on the host. The same by hand, in AtriHord's folder:

    python3 core_update.py check       # is there a newer version?
    python3 core_update.py fetch       # get it; the next restart puts it in place
    python3 core_update.py check --channel latest     # the other channel, this time only (also with fetch)
    python3 core_update.py setup       # install system packages it waits for (asks, uses sudo)
    python3 core_update.py back        # the previous version, with the next restart
    venv/bin/python safe_restart.py

A server that systemd does not run (a private trial) starts itself again after an update from Settings, and with the
old version if the new one does not come up. Every other restart, `safe_restart.py` too, only stops it: start it again
by hand. `MEDIA_CORE_URL` names a mirror to update from.

### Making a release

A release is a version of `main` that the branch `release` is moved to (`MEDIA_RELEASE_BRANCH` names another one).
Nothing is committed there, it only moves forward, and the Action leaves it alone:

    python3 tools/release.py --promote            # shows the version main has now, and whether its list is signed
    python3 tools/release.py --promote --push     # releases it; --promote 1.4.2 takes an earlier one

The Action never signs: the key stays with the maintainer. Sign first and promote second, and servers get a signed
release. A signed list stays on `main` until the next push of something else, which is a new version, not signed:

    git pull
    python3 tools/publish_core.py --key <secret key file>
    git add core.json core.json.sig && git commit -m "Sign $(cat VERSION)" && git push
    python3 tools/release.py --promote --push

## Layout

`server.py` (Flask app) and the Python files it imports (`media_*`, `youtube_*`, ...), `web_files/` (HTML/JS/CSS; the
UI is `media.html`, the settings are its `#settings`), `vision/` (GPU worker, upscaler, 3D, `vidinterp` smooth motion),
`modules/` (the source of the optional modules above; `module_manager.py` installs them, `module_host.py` loads their
server code from `server_modules/`), `tests/server_checks/`. `CLAUDE.md` is the map of the code.
`WHAT_BELONGS_WHERE.md` explains how the rules of the review module treat content.

## Contributing / security

Issues and pull requests are welcome. Report security problems privately to the maintainer: see `SECURITY.md`.
