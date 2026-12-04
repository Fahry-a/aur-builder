# Fahry AUR Binary Repository

Build AUR packages in GitHub Actions and publish the resulting pacman repository
through GitHub Pages.

## 1. Configure the package list

Edit `packages.txt`, one AUR package name per line:

```text
paru
visual-studio-code-bin
```

Important:
- Put AUR dependencies before packages that depend on them.
- Official Arch dependencies are installed by `makepkg --syncdeps`.
- This starter does not automatically discover/build arbitrary AUR dependencies.
  If a package needs another AUR package, add that dependency earlier in the list.
- Review PKGBUILDs before building: AUR build scripts execute code.

## 2. Create the GitHub repository

Create a public repository named `fahry-aur-repo` (or any name) and push these
files to its `main` branch.

Enable GitHub Pages:
1. Open **Settings → Pages**.
2. Under **Build and deployment → Source**, select **GitHub Actions**.

The workflow runs on pushes affecting the package list/build scripts, manual
dispatch, and every Monday at 03:17 UTC. The first run can also be started from
**Actions → Build AUR binary repository → Run workflow**.

## 3. Add the repository to pacman

After the first successful workflow deployment, the base URL is:

`https://YOUR_GITHUB_USERNAME.github.io/YOUR_REPOSITORY_NAME/`

Add this to `/etc/pacman.conf`, above `[core]`:

```ini
[fahry-aur]
SigLevel = Optional
Server = https://YOUR_GITHUB_USERNAME.github.io/YOUR_REPOSITORY_NAME/$arch
```

Then run:

```bash
sudo pacman -Sy
pacman -Sl fahry-aur
sudo pacman -S nama-package
```

Update installed packages together with the rest of the system:

```bash
sudo pacman -Syu
```

Replace the username and repository name with your actual GitHub values.
The workflow publishes the repository at the Pages site root, under `x86_64/`.
GitHub Pages may take a few minutes to become available after the first deploy.

## 4. Local test (optional)

On an Arch Linux x86_64 machine with Docker installed:

```bash
docker run --rm -v "$PWD:/work" -w /work archlinux:base-devel bash scripts/build.sh
```

The generated repository is in `repo/`.

## Security and limitations

- This initial implementation publishes unsigned packages. `SigLevel = Optional`
  allows pacman to install them without package signatures. Anyone able to alter
  the Pages content could therefore publish packages under your repository name.
  For stronger security, add GPG package signing and configure a trusted key.
- AUR PKGBUILDs are community-maintained build scripts and run arbitrary commands.
  The workflow only runs on your own `main` branch, manual dispatch, and schedule;
  do not add an untrusted pull-request build trigger.
- Builds run in a disposable Arch Linux container, but **not** in an isolated
  devtools clean chroot. Packages built earlier in the same run are installed to
  satisfy later AUR dependencies. For reproducibility/stronger isolation, migrate
  to per-package clean chroots.
- The build targets x86_64. It rebuilds every package on each run, which is simple
  and reliable for a small personal repository but can take time for large lists.
- GitHub Pages is a static host. It serves package files and database metadata;
  it does not build packages on client machines.
