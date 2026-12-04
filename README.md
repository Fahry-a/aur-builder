# FOENUI Binary Repository

This repository builds configured AUR packages in isolated GitHub Actions matrix
jobs and publishes a pacman repository to the FOENUI VPS at
https://aur.foenui.net/.

## Configure packages

Edit `packages.txt`, one AUR package name per line:

```text
waywallen
```

The workflow:
- Reads the current `foenui-repo.db` from the VPS.
- Reads each AUR package's `.SRCINFO` and compares every split-package output
  version with the published repository version.
- Skips a package base when all its outputs already have the same version.
- Builds each outdated/missing package base in its own matrix job.
- Resolves and builds missing official/AUR dependencies in the Arch container.
- Merges new archives with package archives referenced by the current DB.
- Runs `repo-add` once, then uploads package files before publishing the DB.

The version comparison uses `epoch:pkgver-pkgrel` (with epoch omitted when zero).
A source change that does not increment `pkgrel` is intentionally treated as the
same package version and will be skipped. Bump `pkgrel` in the AUR PKGBUILD to
request a rebuild.

## GitHub Actions secrets

Add these under **Repository → Settings → Secrets and variables → Actions**:

| Secret | Value |
|---|---|
| `VPS_HOST` | VPS hostname or IP address |
| `VPS_USER` | SSH user allowed to write the repository directory |
| `VPS_SSH_KEY` | Private SSH key for that user |
| `VPS_KNOWN_HOSTS` | Verified SSH host-key line(s), e.g. output from `ssh-keyscan -H HOST` after independently verifying the fingerprint |

Optional:

| Secret | Value |
|---|---|
| `VPS_PORT` | SSH port; defaults to `22` |

Do not put SSH credentials in the build job. AUR PKGBUILDs execute arbitrary
commands; only the deploy job receives the SSH secrets. The VPS SSH user must
be able to create files under:

```text
/foenui/data/publicFiles/package/archlinux-package/x86_64/
```

## Add the repository to pacman

Add this to `/etc/pacman.conf`:

```ini
[foenui-repo]
SigLevel = Optional
Server = https://aur.foenui.net/$arch
```

Then run:

```bash
sudo pacman -Sy
pacman -Sl foenui-repo
sudo pacman -S package-name
```

The repository currently targets x86_64 and packages are unsigned. For stronger
supply-chain protection, review PKGBUILDs before adding them and configure
package signing with a trusted GPG key.

## Workflow schedule

The workflow runs when package configuration, scripts, documentation, or the
workflow changes; it can also be started manually. A weekly check runs Monday
at 03:17 UTC. If every configured package version already matches the VPS DB,
the build and deploy jobs are skipped.
