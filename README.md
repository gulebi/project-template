# Project template

My personal template for projects with LaTeX documentation and automatic HTML/PDF builds. Each project starts with one article in English and Russian; more articles can be added later.

<!-- template:guide:start -->

**English** | [Русский](README_RU.md)

## Structure

| Folder | Contents |
| --- | --- |
| `docs/articles/` | Article sources, metadata and images |
| `tooling/` | Shared build and synchronization tools |
| `build/` | Generated files, ignored by Git |

Add `assets/`, `firmware/`, `software/`, `hardware/` or `mechanical/` when a project needs them.

## Getting started

1. Create a repository using **Use this template**.
2. Rename `docs/articles/template/` to the project's slug. Edit `en.tex`, `ru.tex` and `article.json`, then set the project name in `project.json`.
3. Open the repository in VS Code and install the recommended extensions.

Requires Python 3.10+, TeX Live with `make4ht`, `latexmk` and XeLaTeX, plus Tahoma and Consolas fonts.

```powershell
python tooling/articles/build.py --format both
```

Saving a `.tex` file builds its PDF. `Ctrl+Shift+B` builds HTML and PDF. Open `build/html/index.html` with **Live Preview** to preview the HTML.

## Automation

Pushes to `main` or `master` run the build and tests. Project repositories publish article releases; the template itself saves a build artifact.

**Sync from template** updates one project's shared tools. **Sync all projects** runs from this template and updates linked projects. Both use the `TEMPLATE_SYNC_TOKEN` secret and preserve project content.

After changing shared files in the template, refresh the synchronization baseline before committing:

```powershell
python tooling/template/sync.py stamp
```

## License

[MIT](LICENSE). Bundled third-party components retain their own licenses.

<!-- template:guide:end -->
