# Changelog

## 0.1.1

- `set_header_footer`: default and first-page header/footer text on an existing Doc. Optional `page_number` right-aligns the default segment. A live page-number field is kept when the Doc already has one; the Docs API cannot insert a new AutoText `PAGE_NUMBER`.
- `batch_update_doc` allows `createHeader` and `createFooter`, including `insertText` and `updateParagraphStyle` on a header or footer segment.
- `get_doc` outline stays body-only and omits headers and footers.

## 0.1.0

- Create and edit Google Docs in place via Docs API `documents.batchUpdate`.
- Tools: `create_doc`, `get_doc`, `replace_body`, `batch_update_doc` (H1–H3, bullets, numbered lists, tables, full body replace, follow-up edit on the same documentId).
- OAuth via the Ruvos Authorization Server (DCR). Same pattern as Ruvos Google Chat. No Google client secret in Cursor.
- Scopes: `documents` plus `openid` and `userinfo.email`. No Drive, Gmail, or Calendar scopes. Add `drive.file` only if a parent folder is required later.
- Explicit ban: the deliverable is the Google Doc. Not Word/.docx, not HTML, not a raw markdown upload.
