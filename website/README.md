# Dyno documentation site

[Production](https://dyno.mostlyheath.com/) runs on the Cloudflare Worker `dyno-docs`. The site is generated from this working tree. The Dyno documentation workflow builds and checks pull requests. Pushes to main and manual workflow runs on main publish after verification when the repository secrets `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` are configured. If either is missing the action prints a warning and skips deployment. Use the manual path below while credentials are unavailable.

## Preview

From the repository root, use Node.js 22.18 or newer, npm and Python 3.9 or newer.

```sh
cd website
npm ci
npm run build
npm run preview
```

Open [the local site](http://127.0.0.1:8708/). The build recreates `website/dist/`, generates the search index and checks local links and fragments. To test layout and interactions in a second terminal, run `npm test` from this directory with a matching Playwright Chromium installation, or set `CHROMIUM` to a local Chromium executable.

Edit the Markdown in [docs](../docs/README.md). The page list, public downloads and special handling of the homepage live in [build.mjs](build.mjs). The two flowcharts use a limited subset of Mermaid flowchart syntax rendered through Graphviz during the build. Review all additions for private information. Only publish the generated directory. Never point the deployment at the repository root.

## Publish

From this directory, review `dist/` and verify the Cloudflare login and deployment target before publishing.

```sh
npx cf auth whoami
npx cf deploy dist --dry-run
npm run deploy
npm test -- https://dyno.mostlyheath.com/
```

The deploy script rebuilds from source and uploads static files to the domain in [cloudflare.config.ts](cloudflare.config.ts). When the public CLI catches up with the development checkout, review the development notices and source links in the site generator.
