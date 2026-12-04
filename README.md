# Fahry AUR Binary Repository

Build AUR packages and their missing AUR dependencies in GitHub Actions, then
publish the resulting pacman repository through GitHub Pages.

## 1. Configure packages

Edit `packages.txt`, one AUR package name per line:

```text
waywallen
```

The builder automatically:
- Reads dependency metadata from each AUR package's `.SRCINFO`.
- Installs dependencies available in official Arch repositories.
- Finds missing dependencies in the AUR and builds them before their dependants.
- Installs split-package outputs so later builds can use them.
- Includes built AUR dependencies in the published repository.

You do not need to put AUR dependencies before their dependants. Keep only the
top-level packages you want to publish in `packages.txt`.

The resolver supports exact AUR package names and simple virtual dependencies
whose provider advertises the matching name in `provides`. If multiple AUR
providers exist, it selects the first matching result; add a provider package
explicitly to `packages.txt` if that choice is unsuitable.

## 2. Enable GitHub Pages

Open **Settings → Pages**, then set **Build and deployment → Source** to
**GitHub Actions**.

The workflow runs on pushes affecting the package list, scripts, README, or
workflow; it can also be started manually and runs every Monday at 03:17 UTC.

## 3. Add the repository to pacman

After the first successful deployment, add this to `/etc/pacman.conf`, above
the official repository sections:

```ini
[fahry-aur]
SigLevel = Optional
Server = https://YOUR_GITHUB_USERNAME.github.io/YOUR_REPOSITORY_NAME/$arch
```

Replace the username and repository name with your GitHub values, then run:

```bash
sudo pacman -Sy
pacman -Sl fahry-aur
sudo pacman -S nama-package
```

Update installed packages together with the rest of the system using
`sudo pacman -Syu`.

GitHub Pages serves the repository at the site root, under `x86_64/`. It may
take a few minutes to become available after the first deployment.

## 4. Local test

On an Arch Linux x86_64 machine with Docker installed:

```bash
docker run --rm -v "$PWD:/work" -w /work archlinux:base-devel bash scripts/build.sh
```

The generated repository is in `repo/x86_64/`.

## Security and limitations

- AUR PKGBUILDs are community-maintained build scripts and execute arbitrary
  commands. Review package sources before adding them. The workflow does not
  build untrusted pull requests.
- Builds run in a disposable Arch Linux container, not a separate devtools
  clean chroot for every package. AUR dependency builds share that container.
- Packages are currently unsigned. `SigLevel = Optional` permits installation
  without package signatures; use GPG signing and a trusted key for stronger
  supply-chain protection.
- The target architecture is x86_64. Every scheduled run rebuilds the package
  set from scratch.
- The resolver reads `.SRCINFO` to inspect dependency metadata without
  sourcing PKGBUILDs. See https://man.archlinux.org/man/SRCINFO.5.en.
