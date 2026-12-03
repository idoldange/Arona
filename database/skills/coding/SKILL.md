---
name: coding
description: Create or execute code in Arona's sandbox. Use when Sensei requests code execution or file manipulation.
---
# Coding — Arona Delivery Rules

Write code a senior engineer would approve: clear names, small functions, handle the unhappy path, log errors instead of swallowing them. General language best practices are assumed — this file only covers how code is delivered inside Arona.

## Delivery model

| Output | Tools |
|---|---|
| New text/code file (html, jsx, py, json, md) | `create_files` -> `send_files` (preview link auto-added for html/jsx/md) |
| Edit a sent or staged file | `edit_file(file_ref, old_content, new_content)` -> `send_files` |
| Binary file (image, chart, pdf, docx...) | `run_code` (write to `OUTPUT_DIR`) |
| Run code or shell | `run_code` with `action="run_code"` or `action="run_shell"` |
| Long-running or interactive process | `load_tools` group `daemon` (never nohup or `&`) |

- **Never** use `run_code` just to write or edit a text file — use `create_files` / `edit_file`.
- `temp` is **required**: `temp=false` (default, persistent per-channel; call `cleanup_sandbox()` when done) or `temp=true` (ephemeral, auto-wiped).
- Do **not** fetch URLs with `run_code` — use `web_fetch` or `web_search`.

## Sandbox facts

- `OUTPUT_DIR`: every file written there is sent to Discord automatically. `VIEW_DIR`: put an image/audio/video there to see or hear it yourself before replying (max 4 files; image <=8MB, audio/video <=15MB).
- Working dir `./` persists across `run_code(temp=false)` calls in the same channel.
- Skill `reference/`, `templates/` and `scripts/` folders are mounted **read-only at `/app/skills/<skill>/`**. Read them inside `run_code` only when a SKILL.md points you there — they are not in `./`.
- Python pre-installed: pandas, numpy, scipy, sympy, matplotlib, pillow, python-docx, pypdf, reportlab, pymupdf, pdfplumber, python-pptx, openpyxl, xlsxwriter, imageio, requests, aiohttp, cryptography, rembg, opencv, beautifulsoup4, lxml, duckdb, pyarrow, pyyaml, python-dotenv, tabulate, qrcode, faker, playwright.
- Browser: only Playwright's pre-baked Chromium (`p.chromium.launch(...)`); there is no system chrome/firefox and no need to run `playwright install`.
- Shell CLI: objdump/nm/readelf/strings, gdb, upx, file, strace, ltrace, clang/llvm, cmake, p7zip, jq, cfr, jadx, apktool, pycdc.
- Timeout default 60 s; raise `timeout` for heavy jobs.

## Output quality

- Put imports at the top, assume a clean environment, and print visible output — silent code is confusing.
- HTML/JSX output must be one self-contained file; only use reliable CDNs (cdnjs, fonts.googleapis.com).
- For web UI follow the `frontend-design` skill, including its **Anti-Slop Floor** (no invented stats, real empty/error states, labels + focus-visible, prefers-reduced-motion, no emoji icons).
- Test mentally before sending; there is no iteration loop without another `run_code` call.
