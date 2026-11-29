# Cinescope Stubs Monorepo

This repository contains various application stubs for the larger Cinescope project, managed as a monorepo. 

## Projects

- **[feed-runner](./feed-runner/README.md)**: Angular-based runner application stub.
- **[recommender-clustering](./recommender-clustering/README.md)**: Local CineScope and TMDB catalog, clustering, and recommendation research workspace.

## Development

This repository uses npm workspaces to manage dependencies across projects. 

### Initial Setup

From the root directory, simply install the dependencies to bootstrap the workspaces:
```bash
npm install
```

### Running Projects

You can run scripts via the root directory using the workspace flag (`-w` or `--workspace`). 

For example, to start the `feed-runner` project:
```bash
npm run start -w feed-runner
```

### Adding New Projects

When adding new application stubs to this monorepo, simply generate them inside a new directory at the root and update the `README.md` to keep track of them. The `package.json` at the root uses the `"workspaces": ["*"]` pattern, which automatically resolves any folder containing a `package.json` as a package.

## Quality Standards

- Maintain a clean Git history and use standardized commit messages.
- Add descriptive README files for any new project stubs.
- Keep dependency management centralized.
