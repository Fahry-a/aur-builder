# Local Packages

Place packages that are not available on the AUR here, one directory per
package base:

```text
local-packages/
└── my-package/
    ├── PKGBUILD
    └── .SRCINFO   # optional, recommended (makepkg --printsrcinfo > .SRCINFO)
```

Each package directory is automatically picked up by the update check and build
workflow, and can also be depended on by other local packages or packages in
`packages.txt`.
