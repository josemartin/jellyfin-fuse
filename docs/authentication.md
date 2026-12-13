# Authentication

jellyfin-fuse supports three ways to authenticate. When more than one is configured, it uses
the first available in this order: **API key**, **password**, **saved token**.

In every mode the secret only travels in the `Authorization` header (never in URLs, so it does
not end up in server or proxy access logs), and it is never written to the log.

## Quick Connect (default)

Best for: a normal user account, including users who sign in through SSO (OIDC, LDAP
front-ends, etc.) and have no Jellyfin password.

1. Make sure Quick Connect is enabled on the server (Dashboard > General > Quick Connect).
2. Run:

   ```bash
   jellyfin-fuse ~/.config/jellyfin-fuse/config.ini --login
   ```

3. It prints a six-digit code. In the Jellyfin web, signed in as the account to use, open the
   user menu > **Quick Connect**, enter the code and approve it within 10 minutes.
4. The access token is saved in `token_file` (default `~/.config/jellyfin-fuse/token`), mode
   `0600`.

The token stays valid until the device is removed in the Jellyfin web (Dashboard > Devices, or
the user's own device list). When that happens the mount fails with `token rejected` and you
run `--login` again; jellyfin-fuse cannot log in again by itself in this mode.

## Username and password

Best for: a local Jellyfin user with a password, on a machine where you prefer automatic
re-login.

```ini
[jellyfin]
username = alice
password_file = ~/.config/jellyfin-fuse/password
```

```bash
install -m 600 /dev/null ~/.config/jellyfin-fuse/password
$EDITOR ~/.config/jellyfin-fuse/password
```

Or set `JELLYFIN_PASSWORD` in the environment (in systemd, use an `EnvironmentFile=` that only
root can read). If the server rejects the session (HTTP 401), jellyfin-fuse logs in again
automatically.

The password file must not be readable by group or others, or jellyfin-fuse refuses to start.

## API key

Best for: the server's administrator, or a server you control. An API key is created in
Dashboard > API Keys. It is not tied to a user: it sees **every library** on the server and
has administrator rights, so prefer one of the other modes when a normal user is enough.

```ini
[jellyfin]
api_key_file = ~/.config/jellyfin-fuse/api_key
```

Or set `JELLYFIN_API_KEY`. Use `libraries =` to limit what is published.

## What the server sees

Each mode creates or reuses a session with client name `jellyfin-fuse` and device id
`device_id` (default `jellyfin-fuse-<hostname>`). Playback through the mount does not report
play state, so it does not mark items as watched on the server.
