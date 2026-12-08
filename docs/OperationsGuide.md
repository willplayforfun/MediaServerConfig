# Updating the Server

To get the latest version of this setup, run these on the server:
```
cd /opt/docker
docker compose down
git pull
./env-setup.sh
docker compose up -d --build
```

NOTE: always re-run `env-setup.sh` after every update! It preserves your existing choices between runs, so re-running is safe and easy.

NOTE: for safety, do `docker compose down` before re-running `env-setup.sh`, and then run `docker compose up -d` to restart the stack. (This makes sure freshly-rendered files are mounted into the services properly.)

## Updating Docker Images

Every image is pinned to an exact version. What's Up Docker (WUD, `http://<LAN IP>:3000`) checks and lists the containers with a newer version.

To take an update:
1. Read the release notes (or have AI do it) to see if any migration steps are needed.
2. Change the tag in that service's `compose.yml` (or `docker-compose.yml` for the core services).
3. Update the server as above.

The Jellyfin TV app's version is pinned separately, as `JF_VERSION` in `tv/jellyfin/Dockerfile`; check its [releases](https://github.com/jellyfin/jellyfin-desktop/releases) by hand.
So is the Moonlight app's, as `ML_VERSION` in `tv/cast/Dockerfile` ([releases](https://github.com/moonlight-stream/moonlight-qt/releases)).
Calibre-Web Automated is built locally, so WUD doesn't check it either. In `cwa/image/Dockerfile`, its version is the `FROM` line ([releases](https://github.com/crocodilestick/Calibre-Web-Automated/releases)) and the Calibre that converts PDFs is `CALIBRE_PDF_VERSION` ([releases](https://calibre-ebook.com/whats-new)).


# Managing Users

You only need to add a new system user if you want to grant SFTP/SMB access. Otherwise, each service (Jellyfin, Audiobookshelf, etc.) manages their own user list.

## Creating a new system user
- Have them do ssh-keygen locally
    - (they may need to convert the private key to `.ppk` with PuttyGen if using WinSCP)
    - Have them send you their public key
- Create new user in OMV workbench
- Set "Shell" to `/usr/sbin/nologin`
- Add them to the groups `users` and `sftp-access`
- Add public key in user config

You can also do the keygen for them - since it is just for shared SFTP access, there are no real security concerns. 

If they lose their key file, you can simply generate a new keypair and replace the public key in the user config with a new one.

## Creating a new Jellyfin user
While logged in as Jellyfin admin:
- Dashboard → Users → Add User
- Optionally restrict library access per user
- Optionally set per-user transcoding limits, download permissions, parental controls

### Resetting Passwords
TODO: script to fetch PIN for jellyfin password reset

## Creating a new Audiobookshelf user
While logged in as Audiobookshelf admin:
- Settings → Users → Add User
- Optionally restrict library access per user
- Optionally can enable upload permissions per user

### Resetting Passwords
TODO: script to reset audiobookshelf password

## Creating a new Navidrome user
While logged in with an admin account:
- Settings → Users → Add User
- Users can be admin or regular

## Creating a new Plex user
Plex accounts are managed through your Plex account rather than locally:
- Plex Web → Settings → Users & Sharing → invite by email (Plex Home / Managed Users)
- Shared users get access to the libraries you grant them


# Uploading Media

The best way is to connect via SFTP on port 222. This allows mass transfer of files to the proper directories at high speed. Use an SFTP client like WinSCP. Make sure to add your private key under the authentication settings.

## Managing Metadata

I highly recommend using [tinyMediaManager](https://www.tinymediamanager.org/) (or a similar program) to create `.nfo` files, download thumbnails, and rename your video files to use a consistent naming scheme. This ensures that the information displayed in Jellyfin is correct, even for obscure movies and TV. Without this step, Jellyfin will try to infer the metadata based on the filename, but this can be messy.

# Ports

If you are curious which ports are relevant:

## Public

### OpenMediaVault (OMV)
- 22 - SSH (key only auth)
- 222 - SFTP (key only auth)

### Nginx
- 80 - HTTP, Let's Encrypt ACME challenges + redirect to HTTPS
- 443 - HTTPS, all web traffic (proxy + help site)

### Plex
- 8443 - HTTPS. Configurable via `PLEX_HTTPS_PORT`.

## Internal Network Only

### OpenMediaVault (OMV)
- 445 - SMB
- 8888 - Workbench (admin web ui)

### Jellyfin
- 8096 - webui (routed to by Nginx)

### Universal Media Server
- 9001 - admin web UI
- 1044, 5001 - DLNA/UPnP services (plus SSDP multicast discovery; LAN only)

### Audiobookshelf
- 13378 - webui (routed to by Nginx)

### Gatus
- 8090 - status dashboard showing the health of every enabled service

### What's Up Docker (WUD)
- 3000 - lists images with a newer version available (log in with `WUD_AUTH_ADMIN_USER` / `WUD_AUTH_ADMIN_PASSWORD` from `.env`)


# TV Launcher App

Using it:
- Press **Home** on the remote to return to the launcher from any app.
- **Hold Home** (or pick "Display off") to turn the HDMI output off. Any button wakes it.
- The output also turns itself off after 10 minutes idle on the launcher, or 4 hours idle in an app with no sound playing. Change these with `TV_HOME_IDLE_MINUTES` / `TV_APP_IDLE_MINUTES` in `.env`. Set `TV_BOOT_STATE=sleep` to keep the display dark at boot until a button is pressed.

Setup notes:
- Find the remote's device and Home button key name with `sudo evtest`.
- Find the HDMI audio device:
  - list the candidates with `aplay -L | grep ^hdmi`;
  - with the TV apps stopped, try each one with `speaker-test -D <device> -c 2 -t sine -l 1`;
  - put the one that plays in `TV_AUDIO_DEVICE`. On Intel graphics it's usually one of `hdmi:CARD=PCH,DEV=0`, `DEV=1` or `DEV=2`.
  - If none play, see `host/install-hdmi-audio-fix.sh`.
- To change the TV settings, re-run `env-setup.sh`, then run `docker compose up -d`.
- Troubleshooting: `sudo bash host/display-diagnose.sh`, and `docker logs tv-hub`.

## Casting to the TV

The **Cast** tile allows streaming to the server via [Sunshine](https://github.com/LizardByte/Sunshine).

Setup on computer:
1. Install and start Sunshine, then create login at `https://localhost:47990`.
2. Computer Firewall: Allow TCP 47984, 47989, 48010 and UDP 47998-48000 from the LAN.
