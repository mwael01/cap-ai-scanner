# Vercel teacher dashboard deployment

Deploy the React/Vite project in `frontend/`. The Raspberry Pi service and the
heavy-AI backend remain separate services.

## Build and project settings

- Root directory: `frontend` when importing the repository through Vercel's Git UI.
- Framework: Vite.
- Install: `npm ci` using the committed `package-lock.json`.
- Build: `npm run build`.
- Output: `dist`.

`frontend/vercel.json` declares the build settings and the SPA fallback.
`frontend/.vercelignore` excludes local environment files, dependencies, generated
output and development artifacts from CLI uploads. The repository ignores local
`.vercel` account/project links. The CLI-created `frontend/.env.local` is ignored
by `frontend/.gitignore` and excluded from uploads; it may contain a short-lived
CLI OIDC token and must remain local.

## Production environment

Configure these before building a production deployment:

| Variable | Purpose |
| --- | --- |
| `VITE_SUPABASE_URL` | Existing Supabase project's HTTPS URL |
| `VITE_SUPABASE_ANON_KEY` | Public publishable key (or legacy public anon key) |
| `VITE_SUPABASE_BUCKET` | `exam-scans` |
| `VITE_EDGE_URL` | Optional browser-reachable scanner endpoint |
| `VITE_BACKEND_URL` | Optional deployed heavy-AI endpoint |

Vite embeds these values at build time; changing them requires a new deployment.
The browser client uses the project's existing public/no-login data access model.
Keep private service-role keys out of browser build variables.

Teachers can also configure the Edge and heavy-AI endpoints through Connections;
these settings are stored in that browser. A private Pi address is reachable only
from a network that can route to it. Hosting the dashboard does not publish the Pi
to the internet. Browser HTTPS/local-network restrictions still apply to direct
HTTP scanner requests. The Prepare Exam PDF link opens the scanner's own paper
workspace; cloud analytics read Supabase directly.

## Verification prepared on 2026-11-16

The production build and all three frontend progress tests pass. The existing
frontend environment contains a public publishable key. Read-only Data API
queries returned HTTP 200 for all 13 tables used by the dashboard, requesting
zero rows: students, classes, subjects, enrollments, assessments, exams,
exam_assignments, exam_assignment_classes, submissions, grading_revisions,
submission_answers, submission_images and student_link_events.

## Production deployment — 2026-11-16

Live dashboard: **https://cap-ai-scanner.vercel.app/**

The authenticated Vercel team uses the free Hobby plan. Project `cap-ai-scanner`
is linked to the local `frontend/` directory; its configured root is the uploaded
frontend itself. This CLI deployment did not change the GitHub repository's
privacy or push source commits.

The three Supabase build variables were configured for production from the
already verified local public settings. Optional Edge/heavy-AI endpoint defaults
remain unset; teachers can set reachable endpoints through Connections. No
private service key or local environment file was uploaded.

Vercel CLI 65.16.0's upload dry-run selected Vite and 31 entries totaling 346,715
bytes. It excluded `.env`, `.env.local`, `.vercel`, dependencies and generated
build assets. Only the frontend was uploaded; Pi code, datasets and model files
were outside the deployment root. Vercel installed the locked dependencies,
completed the production build and assigned the public production alias above.
Deployment ID: `dpl_BdFsXBzyR9tyStwuCac9WcQBXgfq`.

Verification used ordinary anonymous HTTPS requests, without a Vercel protection
bypass. The homepage, favicon, JavaScript and CSS all return HTTP 200 with the
expected content types. The production JavaScript contains the intended public
Supabase configuration. A clean Playwright browser loaded the deployed dashboard,
displayed the existing assessment analytics and roster data, and recorded zero
console errors or warnings. The local preflight exercised all five workspace
tabs. `npm audit --omit=dev` reported zero production dependency vulnerabilities;
this is not a claim that the development dependency audit is clean.

Local verification artifacts are under ignored `output/vercel/`. Publishing does
not certify physical scanner access, cloud/Pi synchronization parity, or trained
AI accuracy.

## Updating the deployed dashboard

After changing source or production build variables, redeploy from `frontend/`:

```bash
npm run build
npm test
npm exec --yes --package=vercel@65.16.0 -- vercel deploy --prod --yes --scope mm-c5a7
```

The local Vercel link and account login are already established. Production
variables persist on the project. GitHub automatic deployments have not been
connected; a Git push alone does not update this CLI-deployed site.


## Outbound Pi relay

The newer [cloud sync and remote paper workflow](26-cloud-sync-and-remote-papers.md)
removes the direct Edge URL requirement for personalized PDFs and JPEG grading.
The Pi polls the existing Supabase Storage bucket for named requests. Saved cloud
PDFs and completed submissions remain accessible while it is offline. Direct
preview/calibration links still require a reachable Pi endpoint.

The cloud-relay update was deployed on 2026-11-17 (Cairo), deployment
`dpl_n77WGKCsjzG6Hqm2WXJxPACRcvk9`, retaining the same public production URL.

Final production verification for this release uses deployment
`dpl_5uQQP2GzrXJQYvM5yhvsKburajBL`. Public asset bytes match the local
production build. The Pi reports zero pending items and zero conflicts.
