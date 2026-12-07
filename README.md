# FOENUI Binary Repository

This repository builds configured AUR packages in isolated GitHub Actions matrix
jobs and publishes a pacman repository to the FOENUI VPS at
https://aur.foenui.net/.

## Configure packages

Edit `packages.txt`, one AUR package name per line:

```text
waywallen
```

A package can instead be built from a PKGBUILD hosted on GitHub. Put the
package name followed by the URL in parentheses:

```text
pacodm (https://github.com/Fahry-a/pacman-odm/tree/master/packaging/pacodm)
pacodm (https://raw.githubusercontent.com/Fahry-a/pacman-odm/refs/heads/master/packaging/pacodm/PKGBUILD)
```

Both forms resolve to the raw PKGBUILD; `.SRCINFO` is generated during the
build with `makepkg --printsrcinfo`, and the version used for the update check
is read from the PKGBUILD itself. Only the PKGBUILD is downloaded, so local
companion files (patches, services, etc.) are not supported with this format —
use `local-packages/` for those. Only point at repositories you trust: the
PKGBUILD is executed as code. An entry here overrides a folder with the same
name under `local-packages/`.

For packages that are not available on the AUR, place each package base in
`local-packages/<package-name>/` with its `PKGBUILD` (and optionally
`.SRCINFO`, generated via `makepkg --printsrcinfo > .SRCINFO`) plus any local
source files or patches. Folders under `local-packages/` are automatically
checked and built alongside `packages.txt`.

The workflow:
- Reads the current `foenui-repo.db` from the VPS.
- Reads each AUR package's `.SRCINFO` and compares every split-package output
  version with the published repository version.
- Skips a package base when all its outputs already have the same version.
- Builds each outdated/missing package base in its own matrix job.
- Resolves and builds missing official/AUR dependencies in the Arch container.
- Merges new archives with package archives referenced by the current DB.
- Signs each package archive and the repository database.
- Verifies signatures before uploading package files and publishing the DB.

The version comparison uses `epoch:pkgver-pkgrel` (with epoch omitted when zero).
A source change that does not increment `pkgrel` is intentionally treated as the
same package version and will be skipped. Bump `pkgrel` in the AUR PKGBUILD to
request a rebuild.

## Repository signing key

FOENUI packages and repository databases are signed with the GPG key below.
The public key is published on the Ubuntu Keyserver:

- **Key owner:** Fahry Arsyad Rafi Maarif
- **Key ID:** `957098BB73A564EB`
- **Full fingerprint:** `8B7152C67897A0EFD9B44903957098BB73A564EB`
- **Ubuntu Keyserver lookup:** https://keyserver.ubuntu.com/pks/lookup?search=fahry+arsyad&fingerprint=on&op=index
- **Direct public-key download:** https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x8B7152C67897A0EFD9B44903957098BB73A564EB

Always compare the full fingerprint with the value above before trusting the key.
A key ID alone is not sufficient to authenticate a signing key.

### Configure the key on an Arch Linux client

Download and import the public key into pacman's keyring:

```bash
curl -fL 'https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x8B7152C67897A0EFD9B44903957098BB73A564EB' \
  -o /tmp/foenui-signing-key.asc

# Inspect the downloaded key and confirm the full fingerprint.
gpg --show-keys --with-fingerprint /tmp/foenui-signing-key.asc

# Add it to pacman's keyring.
sudo pacman-key --add /tmp/foenui-signing-key.asc

# Locally trust this key after independently verifying its fingerprint.
sudo pacman-key --lsign-key 8B7152C67897A0EFD9B44903957098BB73A564EB
```

The fingerprint shown by `gpg --show-keys` must be exactly:

```text
8B71 52C6 7897 A0EF D9B4 4903 9570 98BB 73A5 64EB
```

If it does not match, stop and do not locally sign/trust the key.

### Configure pacman

Add this to `/etc/pacman.conf`:

```ini
[foenui-repo]
SigLevel = Required DatabaseRequired
Server = https://aur.foenui.net/$arch
```

Then refresh the database and install packages:

```bash
sudo pacman -Sy
pacman -Sl foenui-repo
sudo pacman -S package-name
```

With this configuration, pacman requires valid signatures for both the
repository database and package archives. Do not set `SigLevel = Never` or
disable signature checks to work around a verification error.

## GitHub Actions secrets

Add these under **Repository → Settings → Secrets and variables → Actions**.

Required deployment secrets:

| Secret | Value |
|---|---|
| `VPS_HOST` | VPS hostname or IP address |
| `VPS_USER` | SSH user allowed to write the repository directory |
| `VPS_SSH_KEY` | Private SSH key for that user |
| `VPS_KNOWN_HOSTS` | Verified SSH host-key line(s), e.g. output from `ssh-keyscan -H HOST` after independently verifying the fingerprint |

Required signing secret:

| Secret | Value |
|---|---|
| `FOENUI_GPG_PRIVATE_KEY` | ASCII-armored **private** GPG key matching the full fingerprint above |

Optional secrets:

| Secret | Value |
|---|---|
| `VPS_PORT` | SSH port; defaults to `22` |
| `FOENUI_GPG_PASSPHRASE` | Passphrase for the private key, only if it is passphrase-protected |

Export the private key on a trusted machine where it is already available:

```bash
gpg --armor --export-secret-keys \
  8B7152C67897A0EFD9B44903957098BB73A564EB
```

Copy the complete output, including the
`-----BEGIN PGP PRIVATE KEY BLOCK-----` and
`-----END PGP PRIVATE KEY BLOCK-----` lines, into the
`FOENUI_GPG_PRIVATE_KEY` Actions secret. Never publish this private key,
commit it to the repository, or paste it into an issue/chat. The public key
from the Ubuntu Keyserver cannot be used to sign packages; signing requires
the matching private key.

If the private key has no passphrase, leave `FOENUI_GPG_PASSPHRASE` unset.
If it is protected by a passphrase, add that passphrase as the optional secret.
Limit access to repository Actions secrets to trusted maintainers.

Do not put SSH credentials in the build job. AUR PKGBUILDs execute arbitrary
commands; only the deploy job receives the SSH secrets. The signing key is
imported only in the deploy job, after the untrusted package build has
completed. The VPS SSH user must be able to create files under:

```text
/foenui/data/publicFiles/package/archlinux-package/x86_64/
```

## Workflow schedule

The workflow runs when package configuration, scripts, documentation, or the
workflow changes; it can also be started manually. A weekly check runs Monday
at 03:17 UTC. If every configured package version already matches the VPS DB,
the build and deploy jobs are skipped.
