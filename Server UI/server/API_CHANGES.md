# Server API changes — handoff for app sessions

This document lists server features that the apps (Client UI, Bidwise, the Server UI console and the Server Mobile App) still need to adopt. The server session owns this file and keeps it current.

**Rules for app sessions**
- Never edit `Server UI/server/` from an app session. If you need an API change, ask in the server session.
- Code only. Builds, version bumps, TestFlight and installers happen only when the user asks.
- The base URL is `https://161.118.170.233.sslip.io`.
  - Client routes send `x-client-key: <token>`.
  - Operator routes send `x-admin-key: <key>`.

Status key: **LIVE** = deployed; **READY** = coded and tested on the server, deployed when the user asks.

---

## 1. Accounts, organisations and section permissions (LIVE since 2026-10-23)

### Concepts
- Every account is an **individual** unless it belongs to an **organisation**. All existing accounts are individuals and work exactly as before.
- **An organisation** shares one set of projects, checklists, templates and bookmarks across its members.
  - `/client/sync` is unchanged for apps. For members, the server stores the shared keys (`projects`, `checklist`, `templates`, `templateItems`, `bookmarkTenderIds`, `bookmarks`, `bookmarkedOrgs`, `bookmarkedOrgIds`) in the org's pool. Personal keys (`tenderColumnPrefs`, `notificationPrefs`, …) stay per user.
- The account that creates an org is its **admin**. An org always keeps at least one admin.
- **Sections** are per-user on/off switches. Org admins always have every section. Captcha is never gated.

| Section | Covers | Default |
|---|---|---|
| `active` | active tenders + organisations list | on |
| `archived` | archived tenders | on |
| `bookmarks` | bookmarked tenders + bookmarked organisations | on |
| `projects` | projects, checklists, templates, archived projects, project files | on |
| `portal_search` | search a tender ID on a NIC portal (§2) | **off** |

- **A section that is off:** the server stops sending its data.
  - Tender lists, search, stats and organisations leave out tenders outside the user's sections.
  - Tender detail, documents and download routes return 404 for those tenders.
  - `/client/sync` leaves that section's keys out of GET and ignores them on PUT. Nothing stored is deleted, so switching the section back on brings the data back.
  - **Apps should hide the tab.**
- **What still shows with a section off:** Dashboard, Captcha, Settings, Alerts and Files stay visible.
  - Dashboard numbers cover only what the user can see.
  - Bookmark alerts need the `bookmarks` section.
- **Joining an org** (when the request is approved) discards the user's own projects, bookmarks and checklists, and **signs out all their devices**. Their next login loads the org's data.
- **De-link with `retain: true`** keeps only the org's bookmarked tenders and organisations. **`retain: false`** wipes the account. Either way the user's devices are signed out, and the user becomes an individual with the default sections.
- Devices that are signed out get 401 and must sign in again. Client UI already does this.

- **Project tenders are always bookmarked** (LIVE since 2026-10-26). The server adds every project's `source_tender_id` to `bookmarkTenderIds` (on push and on pull), and ignores a removal of that bookmark while the project exists. Deleting the project frees the bookmark. As bookmarks, these tenders get the 24-hour update jobs and bookmark alerts. **Apps:**
  - when creating a project, bookmark its tender locally too;
  - when un-bookmarking a tender that is in any project (match the canonical `source_tender_id`), block it and show: "Tenders in projects can't be removed from bookmarks. Remove the project first."

### Client routes (`x-client-key`)

| Method & path | Body → response |
|---|---|
| `POST /client/auth/register` | Optional new fields `account_type: "individual" \| "organisation"` and `org_name` (required for an organisation). The response gains `account`. |
| `POST /client/auth/login` | The response gains `account`. |
| `GET /client/me` | → `{user_id, email, display_name, account_type, org: {id, name, role} \| null, permissions: {active, archived, bookmarks, projects, portal_search}, pending_request}`. **Use this to show or hide tabs**, and refresh it on app start and after login. |
| `POST /client/org` | `{name}`: an individual creates an org and becomes admin; their data becomes the org's. → org detail |
| `POST /client/org/join-requests` | `{join_code, note?}` → `{request, warning}`. **Show the warning** (personal data will be discarded on approval). |
| `GET /client/org/join-requests/mine` | → `{request \| null}` |
| `DELETE /client/org/join-requests/mine` | Cancel the user's pending request |

**Org admin only** (403 otherwise):

| Method & path | Body → response |
|---|---|
| `GET /client/org` | → `{id, name, join_code, members: [{user_id, email, display_name, role, permissions, joined_at, last_seen_at, status}], pending_requests: [...]}` |
| `PUT /client/org` | `{name}` (rename) |
| `POST /client/org/join-code/regenerate` | → `{join_code}` |
| `GET /client/org/join-requests` | → `{items: [{id, user_id, email, display_name, note, created_at, …}]}` |
| `POST /client/org/join-requests/{id}/approve` | `{permissions?: {section: bool}}`; sections left out take their defaults |
| `POST /client/org/join-requests/{id}/reject` | Reject a request |
| `PUT /client/org/members/{user_id}/permissions` | `{active?, archived?, bookmarks?, projects?, portal_search?}`; omitted sections are unchanged |
| `PUT /client/org/members/{user_id}/role` | `{role: "admin" \| "member"}`; demoting the last admin returns 409 |
| `POST /client/org/members/{user_id}/delink` | `{retain: bool}`; removing the last admin returns 409 |

### Operator routes (`x-admin-key`)

| Method & path | Body → response |
|---|---|
| `GET /admin/users`, `GET /admin/users/{id}` | Each user also has `account_type`, `org: {id, name, role} \| null` and `permissions`. A member's `sync` view shows the org's data. |
| `PUT /admin/users/{id}/permissions` | `{active?, archived?, bookmarks?, projects?, portal_search?}`, for **any** user, individuals included |
| `GET /admin/orgs` | → `{items: [{id, name, join_code, created_at, member_count, pending_requests}]}` |
| `POST /admin/orgs` | `{name, admin_user_id}`: make an existing user the admin of a new org |
| `GET /admin/orgs/{id}` | Org detail plus a `sync` view of the org's shared data |
| `PUT /admin/orgs/{id}` | `{name}` |
| `DELETE /admin/orgs/{id}?retain=true\|false` | Dissolve the org: every member becomes an individual |
| `POST /admin/orgs/{id}/join-code/regenerate` | Issue a new join code |
| `POST /admin/orgs/{id}/members` | `{user_id, role?, permissions?}`: link a user directly (same effect as an approval) |
| `POST /admin/orgs/{id}/join-requests/{rid}/approve` | `{permissions?}` |
| `POST /admin/orgs/{id}/join-requests/{rid}/reject` | Reject a request |
| `PUT /admin/orgs/{id}/members/{uid}/permissions` | Same body as the client route |
| `PUT /admin/orgs/{id}/members/{uid}/role` | Same body as the client route |
| `POST /admin/orgs/{id}/members/{uid}/delink` | `{retain}` |

---

## 2. Portal tender search (LIVE since 2026-10-24)

### Concepts
- A user picks a **NIC portal** and enters a **tender ID**. The server searches that portal's **Tender Status** page, running a browser and solving the captcha.
- The update is **global**: it changes the shared tender table that every user sees.
  - **Already in the DB** (current or archive): the status/stage is updated, empty title or org fields are filled in, and the tender stays where it is.
  - **Not in the DB:** it is added to the **archive** when its stage is past bidding (Technical/Financial Bid Opening or Evaluation, AOC, Concluded, Cancelled, Retender). Otherwise it goes to the **current** list.
  - **Result stages** (Financial Bid Opening/Evaluation, AOC, Concluded): result documents are also downloaded into the tender's "Results" folder.
- **History is per user**: each user sees their own past searches in the search tab.
- **Access** is the `portal_search` section. It is **off by default** and switched on by the operator (`PUT /admin/users/{id}/permissions`) or an org admin (`PUT /client/org/members/{id}/permissions`). Org admins always have it. Apps show the search tab only when `GET /client/me` → `permissions.portal_search` is true.
- **Captcha:** handled exactly like a tender document download. AI solving is tried first; if it fails, a **manual captcha** (up to 5 tries) goes to **the searching user**: a "CAPTCHA needed" push, then `GET /client/captcha/pending` (context `"Portal search <tender id>"`), answered with `POST /client/captcha/{id}/answer`. Reuse the download flow's captcha UI. While a search is `pending`, poll `/client/captcha/pending` alongside the search and open the Captcha screen when one appears.

### Client routes (`x-client-key`; 403 `{detail: {reason: "section_forbidden", section: "portal_search"}}` without access)

| Method & path | Body → response |
|---|---|
| `GET /client/portal-search/portals` | → `{allowed, items: [{id, name, url}]}`: NIC portals that can be searched. `items` is empty when not allowed. |
| `POST /client/portal-search` | `{website_id, tender_id}` → `{search, job_id, created}`. 400 if the portal can't be searched; 423/429 when the server is busy or read-only. |
| `GET /client/portal-search/{search_id}` | → `{search}`. **Poll this every 2–3 s** until `status` is no longer `"pending"`. |
| `GET /client/portal-search/history?limit=50` | → `{items: [search, …]}`, newest first (max 200). This is the search tab's history list. |
| `DELETE /client/portal-search/history/{search_id}` | Remove one entry |
| `DELETE /client/portal-search/history` | Clear the user's history |

**The `search` object**

```
{ id, website_id, website_name, tender_id, job_id,
  status: "pending" | "found" | "not_found" | "failed",
  job_status: "queued" | "running" | "completed" | "failed" | "cancelled",
  stage,            // portal "Tender Stage", e.g. "AOC" (when found)
  tender_db_id,     // row id, for /client/tenders/{id}
  created,          // true = added by this search, false = existing tender updated
  is_archived,      // true = in the archive list
  error,            // when failed (e.g. captcha failed)
  created_at, finished_at,
  tender }          // full tender object (same as /client/tenders/{id}), or null when the
                    // tender is outside the user's sections
```

**Suggested UI**
- A "Search on portal" tab or screen with a portal picker, a tender ID input and a Search button.
- Under it, the history list showing each tender ID, its portal, a status chip and the stage, with "Added to current", "Added to archive" or "Updated".
- Tapping a found entry opens the tender.
- While a search is pending, poll it and surface the Captcha screen.
- After a search is found, refresh the app's tender caches so the new or updated tender shows up in its list.

### Operator
There are no operator search routes: searches come from users. The operator only grants access: `PUT /admin/users/{id}/permissions {portal_search: true}`, and the user list shows `permissions.portal_search`.

---

## 3. Project checklist files (LIVE since 2026-10-26)

### Concepts
- A file attached to a checklist row is **uploaded to the server**, and every platform of the same account (or every member of the same org) can open it. Today only the row text syncs: the desktop's `linked_file_path` and the phones' `attachment.uri` are device-local.
- The row's file is described by **`server_file`** on the checklist row in `/client/sync`:
  `{id, name, size, type, sha256, uploaded_at, uploaded_by, device}`.
  - **The server owns this field.** A sync push can't set, change or clear it; the server ignores whatever a device sends. Only the upload and delete routes change it.
  - Keep sending rows as usual; you don't need to strip it.
- **One file per row, and the first upload wins.** If another platform already uploaded a file for the row, an upload gets **409** with that file. The losing platform must **download the server's file and replace its own local copy**, so every platform ends up with the same file.
- **To replace a file on purpose:** delete it, then upload the new one.
- **Removing a checklist row** (a sync `removed` delta) also removes its file.
- **Joining an org** discards the user's own files along with their own projects. **Creating an org** keeps them as the org's files.
- **Access:** the `projects` section. Org members share the org's files.
- **Size cap:** the server setting `max_file_size_mb` (default 80 MB) → 413.
- **Where files are stored** (server-side only; the apps never see the path): `project-files/P - <tender id>/<Owner (org N | user N)>/<Project title (project id)>/<name>`.
  - Projects with no tender go under `project-files/P - No tender/…`, beside the tender folders.
  - All projects for one tender, from any user, sit under that tender's `P - <tender id>` folder. Each user, or each org (one folder for all its members), has its own folder inside it.
  - A second file with the same name in a project is stored as `name (2).ext`, but the apps still show and download it under the user's original `name`.
  - Archiving a tender or a project doesn't move files.

### Client routes (`x-client-key`; 403 `section_forbidden` without `projects`)

| Method & path | Body → response |
|---|---|
| `POST /client/project-files` | **multipart**: `checklist_item_id` (the row id), `project_id` (optional), `device` (`"desktop"` / `"phone"`), `file`. → `{file}`. Errors: **404 `{detail:{reason:"row_not_found"}}`** = the row isn't on the server yet (push `/client/sync`, then retry); **409 `{detail:{reason:"file_exists", file}}`** = the first-wins file, so download it and use it; **409 `upload_in_progress`** = retry in a few seconds; 413 = too large; 400 = empty file. |
| `GET /client/project-files?project_id=` | → `{items: [file, …]}` |
| `POST /client/project-files/{id}/download-request` | → `{file, url, expires_at}` (a signed URL valid for about 15 min; it needs no auth header, same as tender documents) |
| `GET <url>` | The file bytes (attachment) |
| `DELETE /client/project-files/{id}` | Removes the file and clears `server_file` |

`file` = `{id, project_id, checklist_item_id, name, size, type, sha256, uploaded_at, uploaded_by, device}`.

### Flow every app should follow
1. **On attach:** save locally as today, push the sync data so the row exists on the server, then upload. **On 409 `file_exists`:** download the returned file, replace the local copy, and show "Another device attached a file to this row first — using that one."
2. **After a pull:** for each row with `server_file` whose file isn't on this device, or whose local file differs (compare `sha256` or the name), show the file name with a **Download** or open action. Download through the signed URL into:
   - the desktop: the project folder or subfolder, and set `linked_file_path`;
   - a phone: `attachments/<itemId>/`, and set the `attachment` uri.
3. **Remove file** → `DELETE`, then clear the local copy.
4. **Existing attachments (one-off backfill):** after updating, upload every locally attached file whose row has no `server_file`. If two platforms attached different files before this change, the first to upload wins and the other gets 409 and follows step 1.

---

## 4. To-do per app

### Client UI (`Client UI/src/`)
- [ ] `lib/api.js`: `getAccount()` → `GET /client/me` (cache it in settings or the store and refresh it after login); org routes; portal search routes (§2).
- [ ] Sign-in screen (`SignInScreen` in `App.jsx`): register as individual or organisation (with org name); a "join an organisation" flow (join code, warning, pending state, cancel).
- [ ] Sidebar (`Sidebar` `mainItems` / `bottomItems`, the `allowed` page list ~L4702, `pages` map, dashboard targets): hide tabs by `permissions`.
  - `active` → Online Tenders' active tab + Organizations
  - `archived` → archived tab
  - `bookmarks` → Bookmarks
  - `projects` → Projects, Templates, Archived Projects
  - `portal_search` → new "Portal Search" page
- [ ] An org admin page (Settings or a new page): members (role and section toggles), join code (copy, regenerate), pending requests (approve with sections, reject), de-link (retain or clear).
- [ ] A "Portal Search" page with search and history (§2), using the existing job/captcha patterns (`fetchTenderStatus` / poller / captcha in `lib/api.js`).
- [ ] Checklist files (§3): `attachFile` (`App.jsx` ~L3542) uploads after the local copy. `pullUserData` (`api.js` ~L1567) keeps `linked_file_path`, but rows with a `server_file` that isn't on disk get a Download action. The checklist table and preview show `server_file.name`. Delete File calls `DELETE`. Add the one-off backfill of existing `linked_file_path` files. Uploads need a multipart `fetch` (`FormData`) from the Electron renderer.
- [ ] Project tenders stay bookmarked (§1): bookmark the tender locally when a project is created; block un-bookmarking a project's tender with the warning "Tenders in projects can't be removed from bookmarks. Remove the project first."
- [x] Bid Agent (§5): chat above the Ready Docs checklist in the project workspace (agent files saved into the project's Working Docs folder), Company Profile page (done on branch `feat/bid-agent`).

### Bidwise (`Bidwise/src/`)
- [ ] `lib/api.ts`: `me()`, org routes, portal search routes.
- [ ] `live/LiveProviders.tsx`: load `me()` into the session after sign-in and on launch, and expose `permissions` through `useSession()`.
- [ ] `TabNavigator` / `RootNavigator` / `MoreScreen`: hide screens by `permissions` (same mapping as Client UI).
- [ ] A new **PortalSearch** screen (search and history), reached from Tenders or More, using `CaptchaScreen` for manual captchas.
- [ ] Sign-in/More: organisation sign-up, join by code, and an org admin screen (optional on mobile; can be phase 2).
- [ ] Checklist files (§3):
  - `attachToItem` (`lib/sharedProjects.ts` ~L224) uploads after the local copy, as a multipart POST through `react-native-blob-util`.
  - `attachmentPath` and `ReadyChecklist` use `server_file`. "On another device" becomes a Download action, using the existing signed-URL `files.download`.
  - `removeAttachment` calls `DELETE`.
  - Add the one-off backfill of existing `attachment` files.
- [ ] Project tenders stay bookmarked (§1): bookmark the tender locally when a project is created; block un-bookmarking a project's tender with the warning "Tenders in projects can't be removed from bookmarks. Remove the project first."
- [x] Bid Agent (§5): chat card above Ready for Bid on tender/project detail; Docs for Preparation uploaded to / listed from Drive (done on branch `feat/bid-agent`).
- [ ] Value range on the server (§7): `data/tenderSource.tsx` `useTenderList` sends the Filter sheet's `minCr` / `maxCr` as `min_value_cr` / `max_value_cr`. Drop the client-side range check and `clientFiltered` for server-paged lists, so `total` comes from the server. Keep the client check for the saved-only list. The value and EMD sorts need no app change: the `sort_by=tender_value` / `emd` the app already sends now sort numerically across every tender.

### BM Pro (`Mobile App RN/src/`)
- [ ] Checklist files (§3): the same as Bidwise, in `lib/projects.js` (`attachFile`, `getAttachedFile`, `mergeFromServer`) and `ChecklistItem.tsx`.
- [ ] Project tenders stay bookmarked (§1): bookmark the tender locally when a project is created; block un-bookmarking a project's tender with the warning "Tenders in projects can't be removed from bookmarks. Remove the project first."
- [ ] Bid Agent (§5): optional; Bidwise's `components/project/AgentChat.tsx` + `data/bidAgent.tsx` + `lib/bidAgent.ts` can be copied over.

### Server UI console (`Server UI/BidManagerControl.jsx`)
- [ ] `UsersPanel`: show org and role; **section toggles** (5, including Portal search) → `PUT /admin/users/{id}/permissions`.
- [ ] A new **Orgs** panel: list, detail (members, requests, sync view), create for a user, rename, regenerate code, add member, approve/reject, member permissions/role, de-link (retain/clear), dissolve.
- [ ] Follow the `Server UI/restore/<date>/` backup rule and the `CHANGELOG_PENDING.txt` note.
- [x] Bid Agent tab (§5): API key / model, learned employers, form library (done on branch `feat/bid-agent`).
- [x] Bid Agent AI provider (§5, 2026-11-07): provider + model dropdowns, `keys` per provider, `POST /admin/bid-agent/models` (server side live once deployed).

### Server Mobile App (`Server Mobile App/src/`)
- [ ] `lib/api.ts`: `setUserPermissions`, org routes.
- [ ] `UserDetailScreen`: org and role, plus section toggles (5).
- [ ] An Orgs screen (list, detail, approve/reject, member toggles, de-link, dissolve).
- [ ] Bid Agent (§5): optional read-only view of `/admin/bid-agent/config` and employers.

---

## 5. Bid Agent (READY since 2026-11-05)

### Concepts
- **A chat per tender**, shared by everyone who owns the tender's project (the organisation, or an individual). Each message runs one agent turn on the server; the agent **does what it is asked**:
  - "show / fetch the prequal(ification)" → the criteria table (single entity / JV, thresholds, forms), key personnel and equipment, shown in the chat;
  - "save the prequal (as Excel / Word / PDF)" → saved to **Docs for Preparation**;
  - "extract the tender forms" or a specific form ("FIN-3.2", "letter of bid") → editable files pre-filled from the company profile, saved to **Docs for Preparation** and attached to the matching Ready Docs row if there is one;
  - "prepare the checklist (of documents required)" → **Ready Docs** rows for every form and evidence document the tender asks for (Pending), with the forms the agent prepares **attached automatically**;
  - "can we qualify?" → criteria checked against the company profile.
  - "the criteria are on pages 12–14 (of <file>)" → re-reads the criteria from those pages and keeps them for later saves; "which files are in the tender" lists files, pages and sections. Criteria are found under any heading ("Eligibility Criteria", "Qualifying requirements", tables or numbered paragraphs; scanned pages are read as images when AI is on).
- With an AI key (console → Bid Agent tab) the AI reads the documents and chooses the tools; without one a keyword router handles the same requests (basic mode; `ai_enabled: false`).
- **AI provider** (2026-11-07): the operator picks **Claude** (`anthropic`, default), **Gemini** (`gemini`) or **ChatGPT** (`openai`) and its models in the console; every provider keeps its own key and models, so switching loses nothing. All features work on all three: structured reading of criteria / forms (JSON schema), scanned pages sent as PDF, and the chat's tools with streamed replies. Only Claude caches the tender's key pages between turns (Files API); Gemini / ChatGPT get them inline each turn. Apps need no change: `ai_enabled` and `partial` behave the same, and `/client/bid-agent/status` also returns `provider`.
- The tender's documents are read from `downloaded_files` (local or Drive). **ZIPs are unpacked** (also ZIPs inside ZIPs); old `.xls` / `.rtf` and, with LibreOffice in the image, `.doc` / `.odt` / `.ods` are converted; unreadable files are listed with the reason.
- **Where files go** (Drive, same storage as checklist files §3):
  `project-files/P - <tender id>/<owner>/<project>/` — files attached to Ready Docs rows
  `project-files/P - <tender id>/<owner>/<project>/Docs for Preparation/` — prequal, extracted forms, users' prep docs
  `project-files/P - <tender id>/<owner>/<project>/Bid Agent index.json` — the key: every file → kind, folder, checklist row
  The same map is in the table `bid_agent_files`. All files are `client_project_files` rows, so they download through `POST /client/project-files/{id}/download-request`.
- **Checklist rows and projects** the agent creates are written into the owner's `/client/sync` data (rows: `subfolder: "Ready Docs"`, `status: "Pending"`; files as `server_file`). Apps see them on their next pull. If the tender has no project yet, the agent creates it. Server-made ids start at 9,000,000.
- **Company profile** (per owner) is used to pre-fill forms and to check criteria. Only org admins (or individuals) can edit it.
- **Fast, short answers** (2026-11-05 update): chat turns run on the *chat model* (`bid_agent_chat_model`, default `claude-sonnet-5-5`, effort low); reading documents (criteria, forms, scanned pages) stays on the *document model* (`bid_agent_model`). The tender's key pages are given to the chat model as documents (uploaded once with the Files API, prompt-cached), and the reply **streams**: while `status == "working"`, GET chat returns `partial` = the reply so far. Show it as the assistant's bubble in progress; poll every ~0.9 s while working.
- **Parallel, and only what's asked** (2026-11-07): tender files are read and sorted into sections in parallel; after that the agent reads only the parts a request needs (criteria for the prequal / eligibility, forms for form extraction, both for the checklist) and reads both at the same time when both are needed. Forms are converted and filled in parallel. Several requests in one message run together (the checklist waits for the forms it attaches). The stored analysis carries `parts` (`["criteria"]`, `["forms"]` or both); a later request reads just the missing part. No route or response shape changed.
- **Qualification criteria are read by Claude** (2026-11-07): with an API key, Claude finds the criteria pages (from an outline of every page) and reads them as the PDF pages themselves (text, tables, layout; scanned pages too). Criteria read by the basic rule reader (no key, or Claude failed) carry `source: "heuristic"` (+ `ai_error`), the chat says so, and they are re-read by Claude on the next request once a key works. Rules are used only without a key or as a fallback.
- **Open anywhere**: the chat is per tender and works without a project (a project is made only when the agent saves files or checklist rows). `GET /client/bid-agent/recent` lists the tenders the owner chatted about.
- **Training** (shared by the owner; members read, org admins / individuals edit; 403 `org_admin_only` otherwise):
  - *Standing instructions*: free text added to every chat's instructions (after the operator's global instructions).
  - *Learned*: when a user corrects the agent and says "remember …", the agent stores a note (for that employer's tenders or for all) and applies it in later chats. Users can pause or delete notes.
  - *Reference documents*: files kept on Drive in `project-files/Bid Agent Library/<owner>/`; the agent lists them and attaches one to a Ready Docs row on request ("attach the GST certificate").
  - *Checklist templates*: "prepare the checklist" starts from the owner's checklist template whose `organization` matches the employer, else a template named "Bid Agent default" (sync data `templates` / `templateItems`).

### Client routes (`x-client-key`; 403 `section_forbidden` without `projects`; 404 for tenders outside the account's sections)
| Method | Path | Notes |
|---|---|---|
| GET | `/client/tenders/{id}/bid-agent/chat?since=n` | `{messages: [... id > n], next, status: "idle"\|"working", progress, ai_enabled, suggestions}`. Poll every ~1.5 s while `working`. |
| POST | `/client/tenders/{id}/bid-agent/chat?since=n` | `{message}` → same shape, `status: "working"`. **409 `{reason:"busy"}`** while the last request runs. |
| DELETE | `/client/tenders/{id}/bid-agent/chat` | Clears the conversation. |
| GET | `/client/tenders/{id}/bid-agent/files?folder=prep\|ready` | `{items: [{file_id, name, kind: "prequalification"\|"form"\|"user", folder, checklist_item_id, size, created_at}]}` |
| POST | `/client/tenders/{id}/bid-agent/prep-files` | **multipart** `file` → `{file}`: a user's own Docs for Preparation file, stored beside the agent's. 413 too large, 400 empty. |
| DELETE | `/client/tenders/{id}/bid-agent/prep-files/{file_id}` | Removes a Docs for Preparation file. |
| GET / PUT | `/client/company-profile` | `{profile: {general, financials, experience, works_in_hand, personnel, equipment, certificates, litigation}, schema, can_edit}`; PUT by section; 403 `{reason:"org_admin_only"}` for members. |
| GET | `/client/bid-agent/status` | `{ai_enabled, provider, model, owner, can_edit_profile, roles}` |
| GET | `/client/bid-agent/recent` | `{items: [{id, tender_id, title, organisation, closing_date, last, count, updated_at}]}` — newest first; `id` is the tender row id for the chat routes. |
| GET / PUT | `/client/bid-agent/instructions` | `{text}` (≤ 8000 chars) → `{text, can_edit}` |
| GET | `/client/bid-agent/learnings` | `{items: [{id, employer_key, text, source, tender_id, created_at, active}], can_edit}` |
| PATCH / DELETE | `/client/bid-agent/learnings/{id}` | PATCH `{active?, text?}`; both return the list. 404 unknown id. |
| GET | `/client/bid-agent/references` | `{items: [{file_id, name, label, created_at, size, type}]}` |
| POST | `/client/bid-agent/references` | **multipart** `file` (optional query `label`) → the list. 413 too large, 400 empty. |
| DELETE | `/client/bid-agent/references/{file_id}` | → the list. 404 unknown. |

`message` = `{id, role: "user"|"assistant", text, at, cards?, error?}`; `cards`:
- `{type: "table", title, columns, rows}` — e.g. the prequalification, eligibility check;
- `{type: "files", title, folder, files: [{file_id, name, kind}], attached: [{row, file}]}` — files just saved;
- `{type: "checklist", title, folder: "Ready Docs", rows: [{id, name, added, file}]}` — rows added / already there, with the attached file name.
After an answer with a `files` or `checklist` card, **pull `/client/sync`** so Ready Docs shows the new rows and files.

Older one-shot routes (still served): `POST/GET /client/tenders/{id}/bid-pack`, `PUT .../bid-pack/documents` (correct a file's sections), `GET .../bid-pack/files/{name}`, `GET /client/bid-agent/analyses`.

### Operator routes (`x-admin-key`)
| Method | Path | Notes |
|---|---|---|
| GET / PUT | `/admin/bid-agent/config` | PUT `{provider?, api_key?, model?, chat_model?}` → `{provider, providers, provider_labels, keys: {anthropic\|gemini\|openai: {set, hint, source: "settings"\|"env"\|""}}, api_key_set, api_key_hint, api_key_source, model, default_model, chat_model, default_chat_model}`. `providers` = the ones this server can run. The `api_key_*`, `model` and `chat_model` fields describe the **active** provider. PUT: `api_key` / `model` / `chat_model` apply to `provider` (else the active one); `""` removes the key / restores that provider's default model. A PUT with `provider` **makes it active**, except one that only removes a key (`{provider, api_key: ""}`). 400 `{reason: "unknown_provider"}`. Defaults: Claude `claude-opus-5-5` / `claude-sonnet-5-5`, Gemini `gemini-2.5-pro` / `gemini-2.5-flash`, ChatGPT `gpt-5` / `gpt-5-mini`. Env keys: `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` (or `GOOGLE_API_KEY`), `OPENAI_API_KEY`. Keys are never returned |
| POST | `/admin/bid-agent/models` | `{provider, api_key?}` → `{models: [{id, label}], source: "live"}`, listed live from the provider with the given key (else the saved / env key): Claude all models, Gemini the `generateContent` models (no embedding / image / TTS), ChatGPT chat models (no audio / realtime / image / embedding). No key → `{models: [], source: "none", error}`; provider error → `{models: [], source: "error", error}` (always 200, never echoes the key) |
| GET / PUT | `/admin/bid-agent/instructions` | global instructions `{text}` for every chat |
| GET | `/admin/bid-agent/learnings?owner=` | learned notes of one owner (`org:N` / `user:N`) or of everyone (`owner` field per item) |
| GET / POST / DELETE | `/admin/bid-agent/tenders/{id}/chat` | console chat (owner `admin`), same shapes as the client chat; read and answer only (saving is refused: "done from the apps"); "remember …" here adds to the global instructions |
| GET | `/admin/bid-agent/employers` | learned employers: `{org_key, org_name, aliases {role: [terms]}, form_codes, tender_count}` |
| DELETE | `/admin/bid-agent/employers/{org_key}` | forget an employer (aliases + its form templates) |
| GET | `/admin/bid-agent/forms?org_key=` | form template library |

---

### One AI model list (READY 2026-12-04, not deployed yet)
The Bid Agent no longer has its own model setting: it runs on the **Tender Screener provider list**
(`GET/PUT /admin/bid-agent/screener` → `providers`), the same rows the screener uses, tried in order.
- Candidates are the enabled rows that have a key (native rows also take the container env key; `http://`
  rows such as Ollama need none). Rows named `anthropic` / `gemini` / `openai` run on the native paths
  (PDF pages, tool chat, Claude Files API grounding); any other row (`groq`, `openrouter`, `ollama`,
  `custom-<slug>` …) runs OpenAI-compatible: text pages only (PDF parts skip it), tool chat at
  `<base_url>/chat/completions`.
- The row's `model` is used for everything (chat and documents). Optional per-row `doc_model` (ProviderIn,
  default `""`) is used for document reading instead.
- Fallback: document reads and chat turns move to the next row on any error; the row that answered is tried
  first for the rest of that run. All rows failing gives "No AI model in the list answered: <row>: <error>; …".
- New default rows: `anthropic` ("Claude (Anthropic)", `https://api.anthropic.com/v1`, `claude-sonnet-5-5`) and
  `openai` ("ChatGPT (OpenAI)", `https://api.openai.com/v1`, `gpt-5-mini`), before groq / gemini / openrouter / ollama
  (saved rows keep their saved order first).
- One-time migration at server start (setting `ai_list_migrated`): `bid_agent_api_key` → `anthropic`,
  `bid_agent_gemini_api_key` → `gemini`, `bid_agent_openai_api_key` → `openai` (only into rows without a key),
  then the row of the agent's current `bid_agent_provider` is switched on if it has a key.
- `GET /admin/bid-agent/config` adds `ai_source: "list"` and `ai_first: {name, label, model} | null` (the first
  row the agent would use). Hide the old "Agent model" card when `ai_source == "list"`. The old fields and
  `POST /models` stay for older consoles; a key saved through the old `PUT /config` is also written into that
  provider's row and switches the row on.
- `GET /client/bid-agent/status`: `provider` / `model` now name `ai_first` (`""` when no row is usable);
  `ai_enabled` = any row usable.
- `POST /admin/bid-agent/screener/test-provider` tests `anthropic` / `gemini` / `openai` rows on the native path
  the agent uses (the row's key, or the env key); other rows as before.

## 6. Tender document downloads: CAPTCHA and file checks (READY since 2026-11-24)

No route or response shape changes. What changes is when a download job fails:
- **Unsolved CAPTCHA:** if the portal's document CAPTCHA isn't solved (AI tries and manual tries used up, or the manual request timed out), the Tender Notice and Zip file are no longer fetched. Pre-bid and corrigendum files, which have no CAPTCHA, are still checked. The job then **fails** instead of "completed", and `GET /client/tenders/{id}/download-status` returns `status: "failed"` with an `error` such as "Download failed for <tender_id>: the portal CAPTCHA was not solved, so the Tender Notice and Zip file could not be downloaded. Retry limit (3) reached." If both files are already stored, an unsolved CAPTCHA doesn't fail the job.
- **Retries first:** a failed job is retried up to the `retry_attempts` setting (3 by default), so the client sees `queued`/`running` again before the final `failed`. Each retry asks for the CAPTCHA again.
- **Not-real files:** every saved file is checked before it is stored. A `.zip`/`.xlsx`/`.docx` must start with `PK`, a `.rar` with `Rar!`, a `.pdf` must contain `%PDF` in its first 1 KB, and none of them may be an HTML page. Empty files of any type are refused. `.xls`/`.doc` only get the empty check, because portals serve real HTML-table versions. A refused file isn't stored on Drive or logged complete, and the tender's job fails with "the portal sent a page instead of the real file for <name>".
- On failure, the tender row gets `download_status='failed'` and `last_download_error` set to the reason.
- `mode: "redownload"` is unchanged: it re-fetches every file, and now refuses a portal page in place of the real file.

---

## 7. Tender list: numeric value/EMD sort and value range (READY since 2026-11-24)

`GET /client/tenders` and `GET /client/search`:
- **`sort_by=tender_value`** now sorts by the amount, not the text. Before, "9,98,980" sorted above "34,57,94,756".
- **`sort_by=emd`** is new; before, it was rejected with 422. It sorts by the EMD amount.
- **No figure:** a tender with no figure ("NA", "N/A", empty) always comes after every number, `0.00` included, in both `asc` and `desc`.
- **New `min_value_cr` / `max_value_cr`** (numbers ≥ 0, in crores; either one or both): keep tenders whose value is in the range, inclusive. A tender with no figure counts as 0, as the apps' `parseCrores` treats it. `total` / `pages` count the rows after the range.
- **Scope:** the sort and the range cover every tender that matches the other filters (search, portal, organisation, archived, category, location, section permissions), not just one page. Other sorts and their filters behave as before.
- **How it runs:** the server sorts and filters in a temporary in-memory database built for each request. The main database is only read, never changed.
- Values are stored as text such as "34,57,94,756". Units "Cr" and "Lakh" are understood when present.

---

## 8. Organisations in portal order (READY since 2026-11-24)

`GET /client/organizations`:
- **New field:** each item has **`site_order`** (int or `null`): the organisation's position in the portal's own organisation list. On NIC portals it's the S.No column of the organisation page; on nProcure, the 1-based place in the client list.
- **New order:** items come back in portal order: by `website_id`, then `site_order`. Organisations without a `site_order` follow, A–Z by name. Before, the list was A–Z by name across all portals. Paging and `total` are unchanged.
- **When it fills in:** `site_order` is stored on each portal's next organisation-list fetch (the daily list update), and is renumbered on every fetch. Until then it is `null`, and those organisations keep the A–Z order.
- Bidwise, BM Pro and Client UI can show organisations in the portal's order. Bidwise already reads `site_order` (sorted: available first, then by portal, then `site_order`). The operator `/v1` organisation list is unchanged.

---

## 9. Pre-bid meeting reminder pushes (LIVE since 2026-12-04)

The server pushes a reminder before a tender's pre-bid meeting, from the 30 s push pass, so it works with the app closed. Asked for by the Bidwise session.

**Sync blob keys** (through `/client/sync`):
- **`prebidReminderIds`** (shared): portal tender ids (the same values as `bookmarkTenderIds`, **not** row ids) whose reminder is switched on.
- **`prebidReminderOffIds`** (shared): portal tender ids switched off explicitly. This only matters with auto mode.
- Both are in `SECTION_KEYS["bookmarks"]`. So they're shared across an organisation (one member's switch applies to everyone) and hidden without the bookmarks section.
- They merge like `bookmarkTenderIds`: union, plus `removed` deltas. Values are stored upper-cased with whitespace collapsed.
- **`notificationPrefs.prebidLeads`** (personal): minutes before the meeting, any of `1440, 240, 120, 60`. Absent means `[1440, 120]`; `[]` means no pre-bid pushes. The prefs `updatedAt` rule applies as usual.
- **`notificationPrefs.prebidAutoBookmarked`** (personal, default false): every bookmarked tender counts as switched on, unless it's in `prebidReminderOffIds`.

**Push rules:**
- **Who gets reminded:** every device of the user, whichever app. For an org member, the switches come from the org's shared data.
- **Which tenders:** `prebidReminderIds`, plus (with auto mode) bookmarks minus `prebidReminderOffIds`. Archived tenders are skipped.
- **Which dates count:** `pre_bid_meeting_date` is read as IST with the closing-date formats. "NA", "N/A", or a date with no time of day gets no reminder. About 90% of active tenders have no pre-bid date.
- **Nearest lead only:** once the meeting is within a lead, ONE push goes out, for the nearest (smallest) lead crossed. That lead and every larger one are marked sent. So switching on 30 min before a meeting sends one "in 30 minutes" push, not one per lead. A later, smaller lead still fires at its own time.
- **No daytime window:** unlike closing reminders, these fire at any hour.
- **Once each:** each reminder goes out once per device, tender, lead and meeting time (table `prebid_push_sent`; rows go a week after the meeting). A moved meeting reminds again.
- **Text:** title `Pre-bid meeting`, body `“<title>” pre-bid meeting in 2 hours (15:00).` The time part reads `in N minutes` / `in N hours` / `in 1 day (tomorrow 11:30)` / `in 3 days (27 Nov 11:30)`. It counts the actual time left, not the lead.
- **Payload:** `thread_id: "tender"`, `tenderId: <db id>` (the same as tender-change pushes, so a tap opens the tender). The badge goes up by 1.

---

## 10. Tender Screener — "Tenders for you" (LIVE since 2026-12-04; switched off until the operator turns it on)

### Concepts
- **What it is:** a separate service (folder `Tender Screener/`, compose service `screener` next to
  the backend) that picks, for each user, the scraped tenders worth looking at, **without reading
  tender documents**.
- **Per tender:**
  - Tender value (₹ Cr) from the listing text.
  - Work type (building, road, bridge, metro, water_supply, drainage, electrical, mechanical,
    marine, railway, other): keyword list first, then free AI providers (OpenAI-compatible: Groq,
    Gemini, OpenRouter, Ollama) in the console's order; "guessed" when all fail.
  - The approved **rule** for its department and work type: the organisation's own override
    first, then the shared rulebook.
  - The **verdict** against the organisation's **Our limits**.
- **Verdicts:**
  - `eligible`, or `borderline` (within the margin, default 10%).
  - `not_eligible`.
  - `check_rules`: no approved rule. `check_limits`: limits missing. `value_unknown`.
- **Per user:**
  - Interests: filters (value range, work types, locations, departments include/exclude) plus
    free text checked by AI.
  - `interest` is `yes` / `no` / `""`. Not checked keeps the tender visible.
- **Rulebook:** learned from training tenders the operator chooses: downloaded scraped tenders, or
  uploaded documents.
  - The backend reads their criteria with the Bid Agent reader, using the "reader model" set in the
    console.
  - The service turns them into % of value, combines samples, and proposes rules.
  - Rules apply **only after approval** in the console.
- **Rule shape:**

  ```json
  {"similar": {"tiers": [{"count": 1, "pct": 60}, {"count": 2, "pct": 40}, {"count": 3, "pct": 30}]},
   "turnover": {"basis": "avg|total|fixed", "pct": 30, "years": 5, "amount_cr": 0}}
  ```
- **Limits shape** (₹ Cr):

  ```json
  {"turnover": {"avg_5y_cr", "avg_3y_cr", "total_5y_cr", "total_3y_cr"},
   "works": {"<work_type>": [largest, 2nd, 3rd]},
   "criteria": ["Class AA registration with PWD", "ISO 9001"]}
  ```
- **`criteria`** (added 2026-12-12): free-text qualification lines per organisation.
  - At most 30 lines of 300 characters; blanks and duplicates are dropped.
  - The screener asks the AI whether each `eligible` / `borderline` listing clearly needs something the organisation lacks. If it does, the verdict becomes `not_eligible` with the reason "Criteria: …"; "can't tell" keeps the verdict.
  - The Bid Agent gets the whole of Our limits (numbers + criteria) in its prompt for that organisation's chats.
  - The console edits them in Tender AI → Tenders for you → Qualification criteria (`PUT /admin/bid-agent/screener/orgs/{owner_key}/limits`, with `owner_key` `org:<id>` or `user:<id>`; `GET .../screener/orgs` also returns `owners: [{owner_key, label, kind}]`).
  - **Apps to-do:** the "Our limits" screen can show and edit `criteria` (a list of lines) through the existing `PUT /client/screener/limits`; keep the other keys when saving.
- **When it's off:** the console's ON/OFF switch stops screening; the apps then get
  `enabled: false` and hide "Tenders for you".

### Client routes (`x-client-key`; 403 `section_forbidden` without `active`)
| Method | Path | Notes |
|---|---|---|
| GET | `/client/screener/status` | `{enabled, last_run, can_edit, work_types}` |
| GET | `/client/screener/results?verdict=eligible,borderline&since=&include_dismissed=&interested_only=true` | `{enabled, items: [{id, tender_db_id, tender_id, title, organization, location, closing_date, tender_value, verdict, interest, value_cr, max_value_cr, work_type, work_type_source, reasons[], dismissed, evaluated_at}], now}`. Only tenders in the user's sections. Use `since` = previous `now` for alerts. |
| POST | `/client/screener/results/{tender_db_id}/dismiss?undo=` | Hide / show again for this user. |
| GET / PUT | `/client/screener/prefs` | `{filters, instructions}`, per user. |
| GET / PUT | `/client/screener/limits` | `{limits, can_edit, work_types}`; PUT returns 403 `org_admin_only` for members. |
| GET | `/client/screener/rules` | `{rules (approved, shared), overrides (the organisation's own), can_edit}` |
| POST / DELETE | `/client/screener/rules[/id]` | The organisation's own override (org admins). |

### Service routes (`x-screener-key`; only the screener service)
`GET /client/screener-service/config` (on/off, providers with keys, options, keywords, builder, flags, approved
rules, limits, prefs), `GET .../feed?mode=new|open&after_id=&limit=`, `POST .../results {facts, results}`,
`POST .../heartbeat`, `GET .../training?status=`, `POST .../read-criteria {training_id}` (runs the criteria reader,
counts toward the monthly cap; 409 no reader, 429 cap), `POST .../proposals {evidence, rules}`.

### Operator routes (`x-admin-key`, under `/admin/bid-agent/screener`)
| Method | Path | Notes |
|---|---|---|
| GET / PUT | `` | `{enabled?, providers?: [{name, label, base_url, model, enabled, api_key?}], options?}`. Keys are write-only: `api_key` absent keeps the stored key, `""` removes it. |
| POST | `/test-provider` | `{name, title?}` → `{ok, answer|error, ms}` |
| POST | `/run-now`, `/rescreen` | Flags the service picks up within a minute. |
| POST | `/key` | Creates or rotates the screener key (shown once). Put it in `deploy/oci/.env` as `SCREENER_KEY`. |
| GET / PUT | `/keywords` | Work-type keyword lists. |
| GET / POST | `/rules?status=` / `/rules` | `status`: proposed, changed, varies, approved, rejected. POST adds a rule by hand (proposed). |
| PUT / DELETE | `/rules/{id}` | Edit / delete. |
| POST | `/rules/{id}/approve|reject|relearn` | Approving retires the previous approved rule for that department and work type. |
| GET | `/rules/{id}/evidence` | Sample tenders, values, tiers, criteria rows and pages, notes. |
| GET / PUT | `/builder` | `{enabled, reader ('' | 'claude' | provider name), monthly_cap}`, plus `reads_this_month` and `readers`. |
| POST | `/builder/train` | Read queued training items now. |
| GET / POST | `/training`, `/training/candidates?q=`, `/training` `{tender_db_id, dept_name?, work_type?, value_cr?, notes?}` | |
| POST | `/training/upload` | multipart `files[]`, `dept_name`, `work_type`, `value_cr`, `notes`. Stored under `project-files/Bid Agent Library/Rulebook training/`. |
| PATCH / DELETE / POST | `/training/{id}`, `/training/{id}/reread` | |
| GET | `/orgs`, `/stats`, `/recent` | |

### Deployment
- `deploy/oci/compose.yaml` has the new `screener` service. `deploy-backend.sh` copies
  `Tender Screener/` and starts the service once the VM's compose has it (first time: run it with
  `--with-compose`).
- Set `SCREENER_KEY` in `.env`.
- The service runs on the Python standard library only.

### One AI model list (READY 2026-12-04, not deployed yet)
- The provider list here is now **the** AI list for the Bid Agent as well (see section 5, "One AI model list").
  `/client/screener-service/config` still sends the enabled rows unchanged; the screener service needs no change.
- Rows accept an optional `doc_model` (Bid Agent document reading only).
- Rulebook reader: `builder.reader` defaults to `"list"` (the AI list, in order, with fallback). `""` and the
  old `"claude"` mean the same; a row name still pins that one row. `GET /builder` → `readers` starts with
  `{name: "list", label: "AI model list (in order)"}`. Training items read via the list record
  `source_model` as `<row>:<model>` of the row that answered.

## 11. Job archive and whole-website saved jobs (READY 2026-12-05, not deployed yet)

- **Archive:** `POST /admin/jobs/purge` ("Clear finished") now copies finished jobs (`completed`/`failed`/`cancelled`)
  into a new table `background_jobs_archive` before deleting them. Jobs that age out of the live queue
  (`BIDMANAGER_JOB_HISTORY_DAYS`, default 7) are archived the same way. The archive keeps 30 days and no logs.
- `GET /admin/jobs/archive?days=30` (`x-admin-key`, 1–30) → `{days, jobs: [...]}`. Rows use the `/admin/jobs` shape,
  plus `finishedAt`, `archivedAt` (ms) and `archived: true`. Newest first, at most 2000.
- `POST /admin/jobs/{id}/retry` also accepts an archived failed/cancelled job id.
- **Whole-website saved jobs** need no server change: `all_organizations: true` with a non-empty `org_ids` makes
  each run refresh the org list and then scrape every org (one `fetch_tenders_selected` over all orgs). The
  console now sends exactly that for its "Scrape entire website" job type. `all_organizations: true` with
  empty `org_ids` still only refreshes the org list.
- Apps: the Server Mobile App can show the archive the same way (optional).

### §5 addition: tender lookup by tender ID (READY 2026-12-05, not deployed yet)
- `GET /admin/bid-agent/tender-lookup?tender_id=<portal tender ID>` (`x-admin-key`) → `{items: [{id, tender_id, title,
  org_chain, closing_date, website}]}`, exact match ignoring case and outer spaces, newest row first, max 20. 400 when
  empty. The console's "Try the agent" uses it to open `/admin/bid-agent/tenders/{id}/chat` from a tender ID.

## 12. Department library for any AI model + uploads without department/value (READY 2026-12-06, not deployed yet)
- **Upload:** `POST /admin/bid-agent/screener/training/upload` takes only `files` and `work_type`. `dept_name` and `value_cr` are optional; a bad value gives 400. Left blank, the read fills them in. The department comes from the employer the reader finds in the documents. The value comes from the first ~15 pages ("estimated cost / tender value / amount put to tender …"). Items still without a department are skipped by the rule builder.
- **Library:** new table `screener_library`, one entry per department (`dept_key`). Each entry has a layout **profile** (text) and a **gold** example (JSON: the criteria read from a checked tender), with status `draft` or `approved`. There is one approved entry per department (approving retires the old one) and at most one draft.
- **How entries are made:** every successful training read saves its department's **draft**. The gold is the criteria that were read. The profile is one short AI call that describes the layout; if that call fails, it is the plain outline of the sections.
- **Use:** only **approved** entries are used. `LibraryLLM` (`openai_compat.py`) adds the profile to every model call and the gold to the criteria call. This applies to the training reader and to the Bid Agent's own document read (department = `org_key_for(employer_from_org_chain(org_chain))`). It is plain prompt text, so it works for every model in the AI list (Ollama included), and switching models needs no retraining. A training read's result has `library_used`.
- **Routes** (`x-admin-key`, under `/admin/bid-agent/screener`):
  - `GET /library` returns `{items:[{id,dept_key,dept_name,profile,gold,status,source,source_training_id,model,approved_by,updated_at}], departments:[{dept_key,dept_name}]}` (`departments` = names known from training and rules, used to rename).
  - `PUT /library/{id}` takes `{dept_name?, profile?, gold?}`; a new `dept_name` recomputes `dept_key`.
  - `POST /library/{id}/approve`.
  - `DELETE /library/{id}`.
  - `POST /library/import` takes a form with `dept_name`, `profile`, `gold` (JSON text) and `source`, and saves a draft.
- **Mac import:** `deploy/oci/import_screener_library.py` (run with BACKEND_URL and ADMIN_API_KEY) posts each `Tenders/library/<DEPT>/` as a draft. Rename the drafts to the portal's department name before approving.

## 13. Eprocure on its new site: `nggepnic` portal type (READY 2026-12-08, not deployed yet)
- **Why:** eprocure.gov.in moved to a Vue single-page app (`/nggepnic/`) with a JSON API; the old `/eprocure/app?page=FrontEndTendersByOrganisation` HTML page is gone, so Fetch Organisations failed with "Could not find Organisation Name header". Other NIC portals (MahaTenders, ETenders, Rajasthan, …) are unchanged and stay on the `nic` scraper.
- **New portal type value:** `portal_type = "nggepnic"` (alongside `nic`, `nprocure`). `POST /admin/websites` auto-detects it when the URL contains `/nggepnic` (and still detects `nprocure` for `*.nprocure.com`). A one-time migration (setting `nggepnic_eprocure_v1`) switches the existing Eprocure row (host `eprocure.gov.in`, path `/eprocure/app`) to `nggepnic` and URL `https://eprocure.gov.in/nggepnic/#/TendersByOrganisation`. etenders.gov.in is untouched.
- **Scope so far = organisations only.** Fetch Organisations works (`scrapers/nggepnic.py`): one captcha per run (CAPTCHA AI up to 3 tries, then manual via the existing `/v1/captcha/pending` and `/admin/captchas/pending` entry points), then the list is paged at 70 per page with no further captcha. `organizations` rows get `tender_count` and `site_order` (the portal S.No) as on other portals; the opaque `actualOrgId` token is kept in a new `nggepnic_orgs` table for step 2.
- **Step 2, tenders (READY 2026-12-09, not deployed yet):** Fetch Tenders now works for `nggepnic` websites (`fetch_tenders`, same job/endpoint as other portals). Per selected organisation: one captcha (AI then manual, same entry points; the manual prompt's context names the organisation), then `POST /rightmenu/tender-list-by-organisation` paged 10 then 70, no further captcha. Rows land in `tenders` like NIC: `tender_id` is the portal tender ID (so existing Eprocure rows match), `org_chain` = organisation name, dates from the listing in the NIC format (`08-Dec-2026 06:00 PM`), `tender_ref_no` filled, value/EMD/location/category/pre-bid/work description/corrigendum count from `POST /home/tender-info-details` (no captcha), read only for new or changed tenders (budget setting `nggepnic_detail_max_per_run`, default 400). `tender_url` is the portal's shareable link `https://eprocure.gov.in/nggepnic/#/FrontEndTenderDetailsExternal?tnid=<work item id>`. New table `nggepnic_tenders` (work item id + listing signature). A complete listing auto-archives tenders that vanished, as on NIC; if a captcha cannot be solved the run stops and the remaining organisations are left for the next run. **Refresh Details** works too (stored work item ids, no captcha). Response field names come from the site's own JavaScript; the live end-to-end check needs a person to type the captchas and is still pending.
- **Step 3, documents (READY 2026-12-09, not deployed yet):** Download (bulk `download_tenders_logic` and single `download_single_tender_logic`, same jobs/endpoints as other portals) now works for `nggepnic`. The tender's detail reply lists its files. Each file is unlocked with `POST /download/document/validate` `{downloadId: tenderDetails.id, docCode, fileName, packetType:"", captcha}` and then fetched with `GET /download/document` on the same session. **Every file needs its own captcha** (AI, then manual). NIT and pre-bid documents are fetched one by one. The work item documents come as one section zip (`/download/downloadZipDocuments/validate`, then `GET /download/document/ZipDocuments`), stored as `<tender id>.zip` like NIC and fetched again when the portal's document set changes. Corrigendum documents (`POST /home/corrigendum-details`) are best effort and stored as `file_type="corrigendum"`. Storage, de-duplication and the tenders download columns work as on nProcure. If a captcha can't be solved, the tender is marked `partial` and the run stops, leaving the remaining tenders for later. If the portal refuses one file, that tender is `partial` and the run continues. Not yet checked live, because that needs a person to type the captchas.
- **Step 4, status, results and portal search (READY 2026-12-09, not deployed yet):** Check Status (`check_tender_status_logic`, active or archived), single Fetch Status (`fetch_tender_status_single_logic`), Download Results (`download_tender_results_logic`) and **portal search** (`portal_search_tender_logic`) now work for `nggepnic`, with the same targets, return values and saved fields as NIC.
  - Each lookup is `POST /rightmenu/tender-status-list`, searched by tender ID, with **one captcha per search**. It uses the same captcha contexts as NIC (`Status <id>`, `Result Check <id>`, `Portal search <id>`), so the app's existing captcha flow applies unchanged.
  - `tenderStage` goes into `tenders.status`.
  - At Financial Bid Opening, Financial Evaluation, AOC or Concluded, `POST /home/get-tender-summary-list {workItemId}` (no captcha) lists the opening and evaluation summaries, BOQ/QCBS comparative charts and the AOC document. Each is downloaded like a tender document (one captcha each) into the tender's `Results` folder as `file_type="result"`.
  - A portal-search hit that isn't stored yet is added through the NIC rules (`_apply_portal_search_result`), with the shareable tender link and its portal id remembered, so Download works on it straight away.
  - A one-time migration (`nggepnic_status_url_v1`) points Eprocure's `status_url` at `https://eprocure.gov.in/nggepnic/#/TenderStatus`; the old status page is gone.
  - If a captcha can't be solved, a batch stops and the remaining tenders wait for the next run.
  - Not yet checked live, because the captchas need a person.
- **Everything on Eprocure is now ported.** Nothing falls back to the old HTML scraper.
- **Apps:** no app change needed. Organisation and `site_order` behaviour is the same as other portals.

## 14. Queued jobs are no longer dropped unstarted; starved schedules retry (READY 2026-12-08, not deployed yet)
- **Why:** nProcure Gujarat's daily schedule had not run on its own since 2026-12-05. The scheduler holds everything during downtime (`scheduler_downtime_from`/`_to`, default here 21:30→10:00, plus `scheduler_downtime_days=sun`), so at 10:00 all five websites came due in one pass (~10 jobs). With `max_concurrent_sessions=1` only one could run, and `job_ttl_minutes` was measured from `started_at` **or** `created_at` — so everything still waiting was cancelled at 45 minutes with "exceeded its configured 45-minute lifetime" without ever starting. Because `next_run_at` advances when a job is *created*, the starved run counted as that day's run and the console showed a healthy daily schedule that scraped nothing.
- **New setting `job_queue_ttl_minutes` (default `720`).** `job_ttl_minutes` now caps **running** time only (measured from `started_at`); time spent **queued** is capped separately by `job_queue_ttl_minutes`. A job given up on while queued ends `cancelled` with an error containing **"never started"** (distinct from the running-timeout text), so the two causes are no longer indistinguishable. Both keys are in `ADMIN_CONFIG_KEYS`, i.e. readable and writable through the usual admin config endpoints.
- **Starved schedules retry the same day.** A scheduled (`schedule_mode='interval'`) job cancelled before it ever started no longer consumes its interval: `next_run_at` is pulled back to roughly 15 minutes out (through `_schedule_slot`, so the downtime window and `run_days` still apply, rolling to the next allowed day if nothing is left today), and `last_run_at` is left untouched because nothing ran. An operator cancel is unaffected and still honoured.
- **Fairness.** The consolidated pass now enqueues websites oldest-`last_run_at` first. It previously iterated a `set` of website ids, which put the lowest id first every time, so the highest-numbered portal could be starved indefinitely.
- **Console:** the Job queue group gains "Give up on a queued job after"; the existing field is relabelled "Abandon a running job after" with a hint that it counts from the start, not from queueing.
- **Apps:** no app change needed. A job that waited too long now reports "never started" instead of a 45-minute lifetime message, which is worth surfacing verbatim if an app shows job errors.

## 15. Stall watchdog: stuck jobs step aside, retry after the queue, then abort (READY 2026-12-08, not deployed yet)
- **Behaviour:** a running job that shows no sign of life — no log line and no cancellation check from its own thread — for `job_stall_minutes` (default `5`) is stopped where it is and its slot goes to the next queued job. It goes back on the queue but is held until nothing else is queued or running, then retried. If that retry goes `job_stall_retry_minutes` (default `10`) without a sign of life, it ends `cancelled` with an error containing **"aborted"**. A normal failure on the retry still follows the usual `retry_attempts` rules.
- **What counts as alive:** download loops check for cancellation on every chunk and the manual-captcha wait checks on every poll, so a slow large file or a person typing a captcha is not treated as stuck. A hung browser/driver call is: the watchdog closes the job's browsers so the call fails out. If the thread still doesn't return within 60 s, the watchdog frees its slot and settles the job itself; whatever that thread does afterwards is ignored.
- **Job states seen by apps:** a stalled job briefly shows `queued` with the error "No activity for N min, so it was stopped and moved to the back of the queue…" (it keeps its id and dedupe key, so the scheduler won't queue a duplicate), then `running` again for the retry, then `completed` / `cancelled` ("Stalled again on its retry … aborted"). No new statuses.
- **Settings:** `job_stall_minutes`, `job_stall_retry_minutes` in `ADMIN_CONFIG_KEYS` (console: Settings › Job queue).
- **Limits:** the "held until the queue is clear" state lives in the server process; if the server restarts in between, the job is re-queued normally and gets the 5-minute threshold again. A thread that never returns keeps one worker thread busy until restart (the slot itself is freed).
- **Apps:** no change needed.

## 16. CAPTCHA pushes for every manual captcha — *superseded 2026-12-11 by §19 for server-side jobs* (READY 2026-12-09, not deployed yet)
- Before this, only a job **started from an app** sent the "CAPTCHA needed" push, to the user who started it. Jobs the scheduler or the console started had no owner, so their captchas sent nothing.
- Now a captcha from an ownerless job is pushed to the **captcha admins**. By default these are the active **org admins**. The optional setting `captcha_push_user_ids` (comma-separated client user ids) overrides that list. The push body names the context, e.g. `"Eprocure download <tender id>: <file>: solve the CAPTCHA to continue."`, with `thread_id="captcha"` and `captchaId`.
- `GET /client/captcha/pending` returns the user's own captchas first. For a captcha admin it then also returns ownerless captchas that haven't expired. `POST /client/captcha/{id}/answer` accepts those from a captcha admin. Other users still see only their own. The admin console's `/admin/captchas/*` is unchanged, and whichever side answers first wins.
- **Apps:** no change needed. Bidwise already opens its Captcha screen on a `thread="captcha"` push and reads `/client/captcha/pending`.

## 17. MahaTenders, ETenders and Rajasthan moved to the new NIC app too (READY 2026-12-10, not deployed yet)
- These sites now serve the same single-page app as Eprocure, at the site root (`https://<host>/#/...`). The old `/nicgep/app` and `/eprocure/app` pages no longer list tenders. Since about 28 Nov (MahaTenders) and 5 Nov (ETenders), the NIC scraper had been "completing" with "No tender table found" and saving nothing.
- A one-time migration (`nggepnic_nic_sites_v1`) switches those three website rows to `portal_type = "nggepnic"`, with `url = https://<host>/#/TendersByOrganisation` and `status_url = https://<host>/#/TenderStatus`.
  - Tenders, files and bookmarks are kept. They are matched by tender ID or organisation name.
  - Every action now uses the §13 flow: organisations, tenders, details, downloads, status, results and portal search.
- The API is identical on every host (`https://<host>/nggepnic_home_service`). Only the app's location differs, and it is read from the website URL (`spa_base`). Tender links are `https://<host>/#/FrontEndTenderDetailsExternal?tnid=<id>`.
- Adding a website whose URL contains `/#/` or `/nggepnic` now picks `nggepnic` automatically. `portal_type = "nic"` remains for any portal still on the old pages.
- **Captcha load:** the new sites need one captcha per organisation listing (plus one per document or status lookup). The old NIC organisation pages needed none. Scheduled fetches therefore rely on the CAPTCHA AI, and every captcha the AI can't solve is pushed to the captcha admins (§16).

## 18. On-server captcha OCR (READY 2026-12-11)
- New `captcha_ocr.py` reads the new NIC sites' 6-character captchas on the server with **ddddocr**, an offline ONNX model: no API key, no quota, about 20 ms each. The image (transparent background, black letters, coloured noise) is flattened to black on white with a margin before reading.
- The new-site solver (`scrapers/nggepnic.py`) tries **OCR first**, then the configured AI provider, then a person (with the §16 push).
  - The first `captcha_ocr_attempts` tries (default 3) use OCR, with a fresh image each time. Then come 3 AI tries if a provider other than `manual` is set.
  - `captcha_ocr_enabled` (default `true`) switches OCR off.
  - Logs say `CAPTCHA read by on-server OCR (try N)` and `<site> captcha solved (OCR)`.
- On two real portal captchas it read every character, but in one it missed the capitals. Whether the portals check case is unknown. A wrong guess is simply rejected and retried with a new image. Check the job logs for the real hit rate.
- **Letters and digits by construction (2026-12-11):** OCR answers are decoded from the model's per-position scores so that only `0-9a-zA-Z` can come out. Where a symbol, space or non-Latin character would win a position, the best letter or digit takes its place; ddddocr's own range option would simply delete it and shorten the answer. On 7 real captchas answered by the operator (`test_fixtures/captcha/nic_<answer>.png`), it got 1 exact and 5 of 7 right ignoring capitals (unconstrained: 3 of 7, with 2 readings refused). Capital letters remain the weak point, and whether the portals check them is still unknown.
- **Capitals by glyph height, setting `captcha_ocr_case_fix` (default OFF, 2026-12-11):** the portals check capitals, and the OCR often gets them wrong. With the setting on, each letter whose small form has no ascender (a c e g i j m n o p q r s u v w x y z) is re-cased from where its shape starts: about row 6 means capital, about row 10 means small; anything unclear keeps the OCR's case. Steps: noise squares (solid 4×4 blocks) are stripped, the OCR's character positions are aligned to the letter shapes with one shift per image, and each character is snapped to its shape. b d f h k l t are left alone. On the 26 labelled captchas it went from 4 to 7 exact (14 letters fixed, 1 broken), but it was tuned on those same images. Holdout (16 fresh captchas labelled by the operator): 2 → 3 exact, 11 letters fixed, 1 broken; all 42 labelled: 6 → 10 exact. Still off by default; turn it on with the setting.
- The old NIC Selenium flow is unchanged and does not use OCR.
- Docker image: `libgl1` and `libglib2.0-0` (needed by OpenCV) plus `ddddocr==1.6.1`. The model is loaded once at build time as a check, and on first use at run time.
- **Letters and digits only (2026-12-11):** before submitting, the new-site solver checks every captcha answer (OCR, AI or typed by a person; surrounding spaces are trimmed). An answer containing anything else (an inner space, punctuation, a symbol or a non-Latin character) is never sent to the portal. It counts as a failed try, and the next try uses a fresh image, or asks the person again. OCR readings with such characters are rejected outright, not trimmed.

## 19. Server-side captcha pushes go to BM Server only (READY 2026-12-11, not deployed: waits for the BM Server app build)
- CAPTCHAs of **server-side jobs** (scheduled runs, console actions; no `requested_by_user_id`) are pushed **only to BM Server phones**, never to Bidwise or BM Pro. This replaces §16's captcha-admin push to Bidwise.
  - No BM Server device registered means no push. The captcha still waits on the console / BM Server Captchas screen.
- Jobs an app user started (download, portal search from Bidwise/BM Pro) still push to that user's own devices, as before.
- `GET /client/captcha/pending` and `POST /client/captcha/{id}/answer` serve **only the user's own captchas** again. The ownerless-row access added in §16 was removed, so a Bidwise portal search can't pop up a scheduled job's captcha.
- New admin routes (`x-admin-key`), storing tokens in table `admin_push_tokens` (token, apns_env, device_name, badge_count):
  - `POST /admin/push/register` `{token (hex), apns_env: "production"|"development", device_name?}` → `{ok, devices}`. Calling it again refreshes the token and resets its badge.
  - `POST /admin/push/unregister` `{token}`.
- APNs: new app `"bmserver"`, topic `APNS_TOPIC_BMSERVER` (default `com.raku.s0995.bidmanager-server`). Push: `thread_id="captcha"`, `captchaId`, a body naming the context, and a per-device badge. Dead tokens are dropped.
- **BM Server app to-do:** register for push after connecting (send the token to `/admin/push/register`), unregister on disconnect, and open the Captchas screen when a `thread="captcha"` push is tapped. The Push Notifications capability must be enabled for `com.raku.s0995.bidmanager-server`.

## 20. Local vision-LLM captcha step: Gemma 4 on the operator's Mac (READY 2026-12-11)
- New `captcha_llm.py`. The new-site solver now tries the **local LLM first**, then the on-server OCR (§18), then the AI provider, then a person.
- Model: Ollama on the Mac, reached over Tailscale. Tested with `gemma4:12b` on the 42 operator-confirmed captchas: 24 exact, against 10 for OCR with the capitals fix. Each answer takes about 0.5 s once the model is loaded.
- Settings:

| Setting | Meaning |
|---|---|
| `captcha_llm_endpoint` | Ollama base URL, e.g. `http://100.89.202.113:11434`. Empty means the step is off (the default). |
| `captcha_llm_model` | Default `gemma4:12b`. |
| `captcha_llm_attempts` | Default 3. |
| `captcha_llm_timeout_s` | Default 30. |
| `captcha_answer_length` | Default 6; 0 allows 4–8. |

- Request: `POST /api/generate` with `think:false`, temperature 0 and `keep_alive` 15m. The image is flattened onto white and enlarged 4× (LANCZOS), with the fixed prompt in `captcha_llm.PROMPT`. Don't change any of these without re-measuring.
- The answer is reduced to letters and digits, since Gemma separates characters with spaces, dots or colons, and must be the expected length, which catches a stray word.
- If the Mac can't be reached, the step is skipped for 5 minutes, so captchas go straight to OCR instead of waiting.
- Log lines: `CAPTCHA read by the local LLM (try N)`, `Local LLM could not read this CAPTCHA: <why>`, `<site> captcha solved (LLM)` / `(LLM) was rejected`.


### Gemma case correction (2026-12-12; tested, not deployed)
- Investigation reproduced baseline exact accuracy of 24/42 labelled NIC captchas. A six-character prompt (17/42), 8x enlargement (19/42), blue-noise removal (20/42), and nearest-neighbour denoising (14/42) did not improve it. Original 4x LANCZOS preparation and prompt are retained.
- Added guarded case correction using the existing captcha_ocr glyph-height logic. Only six-character answers with six matched shapes on native 30px-high, 100-160px-wide images are eligible. Different sizes, ambiguous segmentation, missing dependencies and processing errors preserve Gemma's answer. It never invents missing characters or changes digits.
- Replaying the baseline readings through the implemented correction: 29/42 exact (69.0%, formerly 57.1%); no previously correct fixture regressed. This is a measured result on the existing dataset, not an independent accuracy guarantee.
- Fresh live validation from an isolated OCI backend process: MahaTenders accepted 2/5, rejected 3/5. One accepted answer changed from V4DcpF to v4DcpF. Inference took 0.44-0.63 seconds. No OCR/manual fallback was used, and no tender records were changed.
- Validation: 69 CAPTCHA/portal tests and 5 subtests passed. Existing OCR/AI/manual fallback remains necessary. Source is updated on the Mac; the running server still needs the normal full-rebuild deployment.


### Invalid CAPTCHA responses and fallback diagnostics (2026-12-12; not deployed)
- Live logs confirmed Gemma -> OCR (three attempts) -> configured cloud AI -> manual already ran. OCR is installed, available and enabled. The blank manual image and BytesIO/Pillow errors came from treating HTTP 403 HTML as CAPTCHA bytes.
- Reproduced Eprocure HTTP 403 with the same 199-byte HTML body from both OCI and Mac: homepage, /nggepnic/, token, home content, search criteria and CAPTCHA (with/without timestamp). No session cookie was established. This is not evidence of an OCI-only block; the portal does not expose the exact reason.
- Client.captcha_image now rejects non-200 responses and verifies/decodes image bytes before any solver/manual prompt; malformed HTTP 200 bodies also fail clearly. Existing job failure/retry handling applies. This prevents blank manual prompts but does not remove Eprocure's upstream refusal.
- Explicit log announces transition to OCR. Regression tests verify Gemma rejection -> OCR success without manual, and manual only after Gemma and OCR fail (cloud provider set to manual in those tests).
- Validation: 75 tests plus 9 subtests passed across test_captcha_pipeline, test_captcha_llm, test_captcha_ocr and test_nggepnic. No production code deployment or settings change.

## 21. Tender Screener: work types added from the console (LIVE since 2026-12-12)
- The work-type list is no longer fixed. Built-ins stay, and the operator can add types (e.g. "Tunnels") in Tender AI → Tenders for you → Qualification criteria → "Add work type".
- `POST /admin/bid-agent/screener/work-types {label}` stores `{key, label}` (key = slug, e.g. `tunnels`). It returns 409 for a duplicate, including plural/singular forms of an existing type. The type's name and its singular form become its keywords, matched before the built-in words. The AI work-type prompt in the screener service lists it, and open tenders are re-screened.
- `DELETE /admin/bid-agent/screener/work-types/{key}` removes an added type and its keywords. Built-ins can't be removed (400).
- Every response that carries `work_types` now lists the added keys before `"other"`, and adds `work_type_labels: {key: label}` for them. This covers the admin config, `/keywords`, `/client/screener/status`, `/client/screener/limits`, `/client/screener/prefs` and the service config.
- **Apps (Bidwise, Client UI):** show `work_type_labels[key]` for keys you don't have a label for, instead of the raw key.
