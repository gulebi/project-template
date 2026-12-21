# Engineering project template

A minimal starting point for an engineering project with a bilingual LaTeX article. Write ordinary LaTeX, preview a PDF in VS Code, and let GitHub Actions build website-ready HTML and PDF releases when you push changes.

The repository contains one generic example in `docs/articles/template/`. Replace its content with your project description. Additional articles remain supported, but one article per project is the intended starting point.

Own files are licensed under MIT; see `LICENSE`. The self-hosted MathJax runtime and its fonts retain their upstream licenses in `tooling/articles/vendor/`. A project's license is not overwritten by template synchronization.

Replace this introduction with your project's title, description, image and links. Content outside the shared guide markers below is preserved during template updates.

<!-- template:guide:start -->
## Repository layout

| Path | Purpose |
| --- | --- |
| `docs/articles/template/` | One article: English and Russian LaTeX sources, metadata and example images |
| `tooling/articles/` | Shared HTML/PDF builder, release publisher, styles, tests and local MathJax |
| `tooling/template/` | Shared-file synchronization and its tests |
| `.github/workflows/` | Article publication and manual template updates |
| `.vscode/` | Project-specific editor settings and build tasks |
| `.template/` | Shared-file manifest, synchronization baseline and optional target list |
| `project.json` | Project name, article directory and template source |
| `build/` | Generated previews, PDFs, release files, logs and caches; ignored by Git |

Create other top-level folders only when your project needs them. These are suggested names, not directories included in this template:

| Optional folder | Purpose |
| --- | --- |
| `assets/` | Project photographs, diagrams, screenshots and other media |
| `firmware/` | Microcontroller code and its dependencies |
| `software/` | Desktop applications, utilities and analysis code |
| `hardware/` | Schematics, PCB files, component lists and manufacturing outputs |
| `mechanical/` | CAD source files, exported models and renders |

The bundled article keeps its own demonstration images next to its sources. If you later create a root `assets/` folder, article images can also use paths such as `assets/photo.png`. No empty firmware, software, hardware or mechanical scaffolding is required.

## Local editing and preview

Install Python 3.10 or newer and TeX Live with `make4ht`, `latexmk` and XeLaTeX. PDF output uses Tahoma and Consolas; install these fonts if your computer does not already have them. The builder uses Python's standard library and requires no npm or pip packages.

1. Open the repository root in VS Code and install the recommended **LaTeX Workshop** and **Microsoft Live Preview** extensions.
2. Edit `docs/articles/template/en.tex` or `ru.tex`. Saving a source builds its PDF through LaTeX Workshop. Open the PDF alongside the source with the extension's viewer.
3. Press `Ctrl+Shift+B` to build HTML and PDF for all available translations.
4. Open `build/html/index.html` with **Live Preview: Show Preview (Internal Browser)** to inspect the HTML version.

PDFs are written to `build/pdf/docs/articles/template/`. Choose **HTML + PDF** or **HTML preview + website export** in **LaTeX Workshop: Build with recipe** when needed; the default save action builds PDF only. HTML preview updates after an HTML build.

Word wrapping is enabled in this workspace, including Markdown. README prose uses one physical line per paragraph; VS Code wraps it visually. `html.cfg` is associated with LaTeX and `*.mk4` with Lua only in this project.

Run these commands from the repository root:

```powershell
python tooling/articles/build.py --format both
python tooling/articles/build.py docs/articles/template/en.tex --format pdf
python tooling/articles/build.py --watch
python -m unittest discover -s tooling/articles/tests -v
python -m unittest discover -s tooling/template/tests -v
python tooling/articles/release.py pack --tag preview
python tooling/articles/release.py verify
```

The optional watcher rebuilds HTML when sources, metadata, images or styles change. Disable LaTeX Workshop's automatic build if you use the watcher to avoid concurrent builds. A failed HTML compilation retains the previous successful export. Build logs are stored in `build/work/<slug>/<language>/`.

## Replace the example article

Rename `docs/articles/template/` to a short project slug such as `my-project`. Folder names use lowercase ASCII letters, numbers and hyphens. Edit `en.tex` and `ru.tex` independently; remove a translation's source and metadata entry if you only need one language. The title and author come from `\title` and `\author` in each LaTeX document.

The example demonstrates headings, paragraphs, bold and italic text, inline code, bullet and numbered lists, a table, two aligned images, inline and displayed mathematics, a custom math macro, numbered references and an external link. Replace the included demonstration images with your own files.

Edit `article.json` for card metadata:

```json
{
  "cover": "images/diagram.png",
  "tags": ["Engineering"],
  "translations": {
    "en": {"description": "A short project description.", "draft": false},
    "ru": {"description": "The Russian project description.", "draft": false}
  }
}
```

`cover`, `tags` and an ISO `date` are optional. Set `draft: true` to keep a translation in the local preview while excluding it from the website export. The bundled example has both translations enabled so you can test the complete release workflow immediately. Before publishing a real project, replace the example content or mark it as a draft.

To add another article later, copy the article folder to a different slug under `docs/articles/`. No builder or workflow changes are needed. Each folder has its own sources, images and `article.json`.

Use relative image paths such as `images/diagram.png`, or paths within an optional root `assets/` folder. Parent traversal with `../` is not supported. The standard `figure` and `minipage` environments provide the two-column image example; HTML adapts the columns to narrow screens.

TeX4ht produces HTML and MathML. The local MathJax runtime renders MathML as SVG without a CDN. LaTeX handles math macros, numbering, `\label`, `\ref` and `\eqref`. In mathematical macros defined in the preamble, use `\sb{}` and `\sp{}` instead of `_` and `^`, as shown by `\ExampleRatio`; this is a [TeX4ht convention](https://www.kodymirus.cz/tex4ht-doc/Howto.html#subscripts-and-superscripts). Normal formulas in the document can use `_` and `^` directly. PDF-oriented LaTeX packages may need adaptation for HTML.

Shared styling lives in `tooling/articles/`. Standalone HTML uses black text on a white background with Tahoma, while images retain their colors. The website receives body fragments and can apply its own theme. Updating the vendored MathJax runtime is a separate online maintenance operation: `python tooling/articles/update_mathjax.py`.

## Publish the template repository

The project is prepared locally. Creating or connecting a GitHub repository is a separate step; no remote or credentials are configured automatically. A suitable central repository name is **`engineering-project-template`**.

1. Create an empty GitHub repository named `engineering-project-template`. Choose public if you want to share it, or private if it is only for your own use. Do not initialize another README, license or `.gitignore` on GitHub.
2. Commit and push this local project using the commands below, replacing `YOUR-USERNAME` with your account name.
3. Open **Settings > General** in the GitHub repository and select **Template repository**.
4. Make sure GitHub Actions is enabled. The template's workflow builds and tests the example, then saves an Actions artifact. A repository marked as a template does not publish article releases.

```powershell
git add .
git commit -m "Create engineering project template"
git remote add origin https://github.com/YOUR-USERNAME/engineering-project-template.git
git push -u origin main
```

Git already ignores `build/`, local environment files and generated caches. See [GitHub's template setup instructions](https://docs.github.com/en/repositories/creating-and-managing-repositories/creating-a-template-repository). GitHub templates cannot include Git LFS files; add LFS to an individual project later if it needs large CAD or media files.

## Create a real project

1. In the central repository, choose **Use this template > Create a new repository**. Name it after the device or project, for example `my-device`, and clone it into its own local folder.
2. Update the introduction of README, the project name in `project.json`, the article slug, titles, descriptions and images. Add only the optional project folders you actually need.
3. Keep the shared tooling and workflows. The original template is normally detected from GitHub's template relationship. Alternatively, set `project.json` > `template.repository` to `YOUR-USERNAME/engineering-project-template`.
4. Push to `main` or `master`. **Build and publish articles** compiles both formats, runs the checks, packages the articles and publishes a GitHub Release from the default branch.

Each project is an independent repository with its own history. One project can contain one or more articles. Compilation uses a Windows runner, cached TeX Live, Tahoma and Consolas. Pull requests are tested without publishing. Publication creates a draft release, uploads and verifies all files, then marks it as latest; an upload failure leaves the previous published release available. The built-in `GITHUB_TOKEN` handles publication inside the project's own repository.

The workflow listens for pushes to `main` and `master`. If you choose a different default branch, update the push filter in `.github/workflows/publish.yml`.

## Synchronize shared tooling

GitHub templates are independent starting copies; later template edits do not propagate automatically. Two manual Actions provide updates:

| Action | Run it in | Purpose |
| --- | --- | --- |
| **Sync from template** | A project repository | Update that project's shared tooling and settings |
| **Sync all projects** | The central template | Update accessible linked project repositories |

The `delivery` input offers **pull-request** by default, **plan** for a report without writes, or **commit** for a direct update to the default branch. Direct updates respect branch protection and never force-push. Reports appear in the Actions summary and the `template-sync-report` artifact. A conflict in one project does not stop the other projects in a broadcast.

Configure the secret **`TEMPLATE_SYNC_TOKEN`** when you are ready to use these Actions. Use a fine-grained GitHub token with access to the central template and selected project repositories, **Contents: read/write**, **Pull requests: read/write**, **Workflows: read/write** and the standard Metadata read access. Workflow permission is needed because shared workflow files are updated too. One secret in the central template can update all targets covered by that token. To run the button inside a project, make the secret available there as a repository secret or through organization secrets. The ordinary `GITHUB_TOKEN` cannot update other repositories.

**Sync all projects** automatically discovers repositories created from this template under the same owner, limited to repositories visible to the token. For manually linked repositories, add `owner/project` to `.template/targets.json` > `repositories` after establishing the link through **Sync from template**. Archived repositories, forks and the template itself are excluded. `template.ref` in `project.json` can pin a branch or tag; `null` uses the template's default branch.

Synchronization manages `tooling/`, `.github/workflows/`, the shared `.vscode/` files, `.editorconfig`, `.gitattributes`, `.template/manifest.json` and only the marked shared blocks in README and `.gitignore`. Article sources, images, project code, optional project folders, `project.json`, `LICENSE`, `.template/targets.json` and environment files are preserved. A local customization survives when upstream is unchanged; independent edits to the same shared file are reported as a conflict and no update is written to that project.

When maintaining the central template, refresh the seed baseline and test synchronization before committing shared changes:

```powershell
python tooling/template/sync.py stamp
python -m unittest discover -s tooling/template/tests -v
```

You can also compare a separate local project copy with the template without GitHub or a token. Run these commands from that separate copy, adjusting the source path:

```powershell
python tooling/template/sync.py local --source C:/workspace/latex-html-preview
python tooling/template/sync.py local --source C:/workspace/latex-html-preview --apply
```

The first command shows a plan. The second applies it and backs up the previous shared-file bytes to `build/template-sync/<timestamp>/before.json`. Conflicts stop the operation before writing; a write failure rolls back completed changes.

## Connect the website

The website consumes the latest published article release, rather than compiling LaTeX. `build/release/` contains `articles-release.json`, HTML body fragments, images and PDFs with content-addressed filenames. The site validates the manifest and file hashes, sanitizes the HTML and applies its own styles and local MathJax. Firmware, CAD and other project files stay in the project repository; the article release does not package them.

After a real project's first successful release, configure these server-side variables in the website's Vercel project:

| Variable | Value |
| --- | --- |
| `ARTICLES_GITHUB_REPOSITORY` | `YOUR-USERNAME/my-device`, the project publishing the article |
| `ARTICLES_GITHUB_TOKEN` | For a private source: a read-only token with Contents access; optional for a public source |
| `ARTICLES_WEBHOOK_SECRET` | An optional shared secret for immediate refresh notifications |

An existing server-side `NOTES_GITHUB_TOKEN` is supported as a fallback for reading releases. One read-only token can cover several authorized repositories. Keep these variables server-side without a `NEXT_PUBLIC_` prefix. Article-reading credentials are separate from the write-capable template synchronization token.

For immediate refresh, add the Actions variable `ARTICLES_SITE_URL`, for example `https://www.glebivanov.com`, to the project repository and add the same `ARTICLES_WEBHOOK_SECRET` secret used by the website. The publish workflow calls `POST /api/articles/revalidate` after releasing. Without this optional notification, the site's cache revalidates on its normal interval of approximately five minutes.

The current website implementation reads one article repository through `ARTICLES_GITHUB_REPOSITORY`. Aggregating articles from several independent project repositories still requires a source list and catalogue aggregation in the website; the template already publishes the compatible release format from each project. Template synchronization does not configure website sources automatically.

For local testing, build and package the article, then set this variable in the website's `.env.local`:

```dotenv
ARTICLES_RELEASE_DIR=C:/workspace/latex-html-preview/build/release
```

Open `/projects` and `/projects/template`, or the route matching your renamed article slug. Rebuild and run `pack --tag preview` after source changes. Do not set the local release directory on Vercel. The website's offline integration check is `pnpm test:articles:integration C:/workspace/latex-html-preview/build/release` after its production build.

<!-- template:guide:end -->
