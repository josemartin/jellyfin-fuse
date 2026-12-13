# Security policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's
[private vulnerability reporting](https://github.com/josemartin/jellyfin-fuse/security/advisories/new)
instead. You should get an answer within a week.

## Scope and design notes

- jellyfin-fuse stores credentials only in files you point it to, and refuses to read them
  if they are readable by group or others.
- Tokens, passwords and API keys are sent only in the `Authorization` header over the URL you
  configure. Use `https://` for any server that is not on a trusted network.
- The mount is read-only. With `allow_other = yes`, every local user can read the published
  files; set it to `no` if that is not what you want.
