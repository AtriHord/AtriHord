# AtriHord

A self-hosted media hub: download from many sites (YouTube, Pixiv, Twitter/X, Bluesky, DeviantArt, Patreon,
Civitai, Bilibili, Instagram, ...), and browse the result as a photo/video/music library with timeline, map,
people, search, shares, trash, upload, a VR viewer, 2D→3D conversion and smooth-motion video. An optional GPU
**vision worker** tags, captions, OCRs, face-clusters and upscales the library.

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
git clone <this repository> atrihord && cd atrihord
./install.sh                      # system packages, venv, Python packages, then asks for optional modules
MEDIA_SINGLE_USER=me venv/bin/python server.py
```

`install.sh` does what the manual steps did (`apt install python3-venv ffmpeg git`, `python3 -m venv venv`,
`venv/bin/pip install -r requirements.txt`) and then offers the **optional modules** (for now the music
visualizer). Unattended: `./install.sh --modules visualizer` (or `all` / `none`). Modules can be added, updated
or removed later in Settings → Server → Modules, from the signed list in the online repo (a list that is not signed
installs only after a warning and your yes), or with
`python3 module_manager.py list|install|update|remove` (see `modules/README.md`). A module that needs something from
root says so there; `python3 module_manager.py setup` shows it and asks before it uses `sudo`. The server itself never
does: do not give its account a sudo rule, because the code of every installed module runs as that account.

Open <http://127.0.0.1:8000/>. The server binds to localhost only unless you set `MEDIA_BIND`.
Downloaded files go to `web_files/downloads/`; more libraries can be added as "roots" in the settings page.
`MEDIA_SINGLE_USER` treats **every** request as an admin: never use it on a machine others can reach.

Pixiv additionally needs [PixivUtil2](https://github.com/Nandaka/PixivUtil2) in its own virtualenv:

```bash
git clone https://github.com/Nandaka/PixivUtil2 PixivUtil2
python3 -m venv PixivUtil2/pixiv_venv && PixivUtil2/pixiv_venv/bin/pip install -r PixivUtil2/requirements.txt
```

Site logins/cookies (Twitter, YouTube, Pixiv) go in the files the settings page names (`cookies_*.txt`,
PixivUtil2's `config.ini`); they are git-ignored and never leave your machine.

## Running it for real: service + sign-in

AtriHord has **no login of its own**. It trusts the `Remote-User` / `Remote-Groups` headers of a reverse proxy
(only from `MEDIA_PROXY_IPS`), the way [Authelia](https://www.authelia.com) forward auth sets them. Groups map to
roles: `MEDIA_ADMIN_GROUPS` = everything, `MEDIA_GUEST_GROUPS` = browse and watch only. Scripts and phones can use
a per-user API token (`X-API-Key`; create it with `api_token.py`).

1. Copy `deploy/atrihord.env.example` to `atrihord.env` and edit it.
2. Install `deploy/atrihord.service` (adjust paths/user) and `systemctl enable --now atrihord`.
3. Put Caddy in front: `deploy/Caddyfile.example` (forward auth to Authelia, public share links let through) and
   the Authelia rule in `deploy/authelia-access-control.example.yml`.

**The watch site** is at `/watch`, and it is the front page of every host whose name begins with `watch.`. Settings →
Watch → Addresses changes that: any host name can be its front page, also on another domain, and `watch.*` can be
deleted. For a new address set up its DNS name, add it to the reverse proxy and to Authelia's rule (the examples show
where), and set `MEDIA_PUBLIC_URL` so that the sites link to each other. On another domain Authelia needs a sign-in site
in that domain, which goes into `MEDIA_AUTH_URL` behind the first one; people sign in there once more, and what their
browser keeps (volume, theme, player settings) starts afresh. A new address shows only a different front page: the whole
library can be reached on every host, for whoever may see it.

Anything that can reach port 8000 directly can forge the headers if its address is in `MEDIA_PROXY_IPS`: keep the
server on `127.0.0.1` (or a private network) and list only the proxy.

## Vision worker (GPU)

On the machine with the NVIDIA card (Ubuntu or Debian, the driver already installed; WSL2 works too, without smooth
motion and 3D), from a checkout of this repository:

```bash
bash vision/install.sh --dry-run    # looks at the machine and shows the plan; changes nothing
bash vision/install.sh              # asks what you want, then installs it
```

It picks the packages for your card, downloads and checks the models (the worker never downloads any itself), tries
every feature once, and sets up the service `atrihord-vision`. Run it as yourself: `sudo` asks for your password for
the few commands that need root, and all of them are in the plan. At the end it shows the address and the token for
Settings > Vision worker on the server. Run it again to update, to add a feature (`--features +interp`) or to repair
it; `--rollback` brings the code of before back, `--help` lists the rest. An install made by hand in
`/opt/atrihord-vision` is updated in place and keeps its service, settings and packages.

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

## Companion app: Spatial Bridge (optional, Windows)

Lets the music page play through Windows Spatial Sound (Dolby Atmos, DTS:X, height speakers). It is a separate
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

## Layout

`server.py` (Flask app) and its modules (`media_*`, `youtube_*`, ...), `web_files/` (HTML/JS/CSS; the
UI is `media.html`, the settings are its `#settings`), `vision/` (GPU worker, upscaler, 3D, `vidinterp` smooth motion),
`modules/` (optional features: the watch site, the music site, watch together, the VR viewer, 2D→3D conversion, Smooth motion in the video player, the music visualizer,
the sync with Pixiv), `tests/server_checks/`.
`WHAT_BELONGS_WHERE.md` explains how the review/categorisation rules treat content.

## Contributing / security

Issues and pull requests welcome once the project is public. Report security problems privately to the maintainer.
