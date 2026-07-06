# SiYuan Notes Share

A self-hosted service you fully own: publish a chosen SiYuan document as a
public, read-only page, with any attached PDFs rendered **inline** via a
locally-bundled PDF.js viewer — never a download prompt, never a new tab.

## How it works

1. You open a note in SiYuan and copy its **Doc ID** (right-click the note
   title → Copy → Copy Doc ID).
2. You paste that ID into this app's `/new` form.
3. The app calls your own SiYuan kernel API to export the note as Markdown
   and pull any PDF assets it references.
4. It generates a random slug, stores the note + PDFs locally, and gives
   you a link like `https://share.drkathiravan.uk/s/a1b2c3d4e5`.
5. Anyone with that link sees the note as a clean page; PDFs are shown in an
   embedded viewer on the same page.

## One-time setup

### 1. Get your SiYuan API token
SiYuan → Settings → About → API token. Copy it.

### 2. Pick an admin token for yourself
Any random string — this just gates the `/new` form so strangers can't
publish your notes. e.g. generate one with:
```bash
openssl rand -hex 16
```

### 3. Network — SiYuan and this service must be able to reach each other
This is the part most likely to trip you up in Coolify. If SiYuan and this
service are deployed as **separate Coolify resources**, they may end up on
different Docker networks by default, and `http://siyuan:6806` won't
resolve.

Two ways to fix this:
- **Easiest:** add both services to the *same* docker-compose file / same
  Coolify resource, so Compose puts them on one shared network automatically.
- **Alternative:** in Coolify, find the network name your existing SiYuan
  container is attached to (`docker inspect <siyuan_container> --format='{{json .NetworkSettings.Networks}}'`),
  and manually attach this new service to that same network.

Verify connectivity once both are up:
```bash
docker exec -it notes-share sh -c "curl -s http://siyuan:6806/api/system/version"
```
If that hangs or fails, it's a networking issue — fix it before anything else will work.

### 4. Deploy
In Coolify: Add New Resource → Docker Compose → paste `docker-compose.yml`
→ set the `SIYUAN_API_TOKEN` and `NOTES_SHARE_ADMIN_TOKEN` env vars in
Coolify's environment variables panel → Deploy.

### 5. Publish your first note
Visit `https://share.drkathiravan.uk/new?token=YOUR_ADMIN_TOKEN`, paste a
Doc ID, set a password and expiry, and create the link.

## Known limitations / things to verify before relying on this

- **Doc ID retrieval on mobile:** the "Copy Doc ID" menu option should be
  present in the SiYuan Android app too, but if you can't find it, you can
  alternatively get it from a block ref (`((doc-id 'text'))`) via long-press
  → Copy → Copy Block Ref, and take the ID portion before the space.
- **Nested/linked documents:** `exportMdContent` exports the single
  document's own content. If a note transcludes blocks from other
  documents, those may appear as broken references in the exported
  Markdown — untested here, worth checking on a real note before sharing
  something important.
- **Non-PDF assets** (images, etc.) aren't specially handled yet — they'll
  appear as normal broken/relative links unless you extend the `ASSET_RE`
  pattern and asset-fetch logic to cover images too. Easy follow-up if you
  want it.
- **PDF.js version pin:** the Dockerfile pulls `pdf.min.js` and
  `pdf.worker.min.js` from unpkg at a pinned version (4.0.379). If unpkg
  is unreachable from your VPS or that version is ever unpublished, the
  build will fail on that `curl -fL` step — check
  `https://unpkg.com/pdfjs-dist@4.0.379/build/pdf.min.js` loads in a
  browser if the build breaks, and bump the version in the Dockerfile if
  needed.
- **Viewer is intentionally minimal:** it renders pages to canvas with
  basic prev/next/zoom controls — no text selection/search UI like
  Mozilla's full viewer. Good enough for reading; let me know if you want
  text selection added (it's a moderate addition using pdf.js's text
  layer).
- This was written and reviewed but **not run end-to-end** in this session
  (sandboxed, no network access) — test the full flow once deployed rather
  than trusting it blind, especially the doc-ID → PDF-render path with a
  real note before sending a link to anyone.

## Revoking a link
No UI for this yet — simplest is direct SQLite access:
```bash
docker exec -it notes-share sh
sqlite3 /app/data/shares.db "UPDATE shares SET revoked = 1 WHERE slug = 'the-slug';"
```
