# FeedRunner

This is an Angular-based stub application managed within the `cinescope-stubs` monorepo. It serves as a runner stub for the larger Cinescope project.

## Development

Since this project is part of a monorepo, many operations (like installing dependencies) should be performed from the root directory.

### Serving it Locally

You can run this project from the root folder of the monorepo:

```bash
npm run start -w feed-runner
```

Alternatively, if you navigate directly into this directory, you can serve it via the Angular CLI:

```bash
ng serve
```

Navigate to `http://localhost:4200/`. The application will automatically reload if you change any of the source files.

## Building

To build the project from the root directory:

```bash
npm run build -w feed-runner
```

Build artifacts will be stored in the `dist/` directory (or as configured in `angular.json`).

## Testing

To run unit tests via Vitest:

```bash
npm run test -w feed-runner
```
